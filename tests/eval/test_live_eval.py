"""Live evaluation against a real LLM: `pytest -m live`. Needs the provider's API key.

EVAL_RUNS sets the runs per case (default 5), EVAL_PARALLEL how many runs go at once
(default 5; lower it if the provider rate-limits), and EVAL_CASES a comma-separated list of
case ids to run instead of the whole set. The report is written to eval-results/.
Each run uses a fresh database, so extraction is repeated too and stability covers the
whole pipeline, not only the assessment.
"""

import asyncio
import json
import os
import time
from datetime import UTC, datetime
from pathlib import Path

import httpx
import litellm
import pytest

from claim_validator.config import Settings
from claim_validator.main import create_app
from claim_validator.persistence.db import Database
from claim_validator.persistence.orm import Base
from tests.eval.golden import ROOT, Case, Result, load_cases, report_markdown, summarize

pytestmark = pytest.mark.live

RUNS = int(os.environ.get("EVAL_RUNS", "5"))
PARALLEL = int(os.environ.get("EVAL_PARALLEL", "2"))
ONLY = {c.strip() for c in os.environ.get("EVAL_CASES", "").split(",") if c.strip()}


def _cases() -> list[Case]:
    cases = load_cases()
    if not ONLY:
        return cases
    unknown = ONLY - {c.id for c in cases}
    if unknown:
        raise ValueError(f"unknown EVAL_CASES: {sorted(unknown)}")
    return [c for c in cases if c.id in ONLY]


OUT = ROOT / "eval-results"


async def _run_once(run: int, tmp: Path) -> list[Result]:
    settings = Settings(database_url=f"sqlite+aiosqlite:///{tmp.as_posix()}/run{run}.db")
    db = Database(settings.database_url)
    async with db.engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    app = create_app(settings=settings, db=db)
    results = []
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://eval", timeout=300
    ) as client:
        policy = await client.post(
            "/policies", json={"content": (ROOT / "samples/policy.md").read_text("utf-8")}
        )
        policy.raise_for_status()
        for case in _cases():
            started = time.perf_counter()
            claim = await client.post("/claims", json={"content": case.claim_text()})
            claim.raise_for_status()
            response = await client.post(
                "/validate",
                json={"claim_id": claim.json()["id"], "policy_id": policy.json()["id"]},
            )
            results.append(
                Result(
                    case=case,
                    run=run,
                    status=response.status_code,
                    body=response.json(),
                    latency_ms=int((time.perf_counter() - started) * 1000),
                )
            )
    await db.dispose()
    return results


async def test_golden_set(tmp_path: Path) -> None:
    model = Settings().llm_model
    environment = litellm.validate_environment(model=model)
    if not environment.get("keys_in_environment"):
        pytest.skip(f"no API key for {model}: {environment.get('missing_keys')}")

    gate = asyncio.Semaphore(PARALLEL)

    async def limited(run: int) -> list[Result]:
        async with gate:
            return await _run_once(run, tmp_path)

    runs = await asyncio.gather(*(limited(run) for run in range(1, RUNS + 1)))
    results = [result for run in runs for result in run]

    summary = summarize(results)
    OUT.mkdir(exist_ok=True)
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    (OUT / f"eval-report-{stamp}.md").write_text(report_markdown(summary, results, model), "utf-8")
    (OUT / f"eval-report-{stamp}.json").write_text(
        json.dumps(
            {
                "model": model,
                "summary": summary,
                "results": [
                    {"case": r.case.id, "run": r.run, "status": r.status, "body": r.body}
                    for r in results
                ],
            },
            indent=2,
            default=str,
        ),
        "utf-8",
    )

    # Release gate.
    assert summary["critical_errors"] == 0, summary
    for key in sorted({"a", "b", "c"} & {r.case.id for r in results}):
        misses = [r.problems() for r in results if r.case.id == key and not r.exact]
        assert not misses, f"sample {key} failed: {misses}"
    assert summary["citation_verified_rate"] in (None, 1.0), summary
