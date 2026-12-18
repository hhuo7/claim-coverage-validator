"""Loading the golden set and scoring results. Used by the live evaluation."""

import statistics
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from claim_validator.ingestion.normalize import normalize

ROOT = Path(__file__).resolve().parents[2]
CASES_FILE = Path(__file__).with_name("cases.yaml")
DECISIVE = {"COVERED", "NOT_COVERED"}


@dataclass(frozen=True)
class Case:
    id: str
    claim: str
    replace: dict[str, str] = field(default_factory=dict)
    append: str = ""
    expected_status: int = 200
    expected_decision: str | None = None
    allowed: tuple[str, ...] = ()
    expected_coverage: tuple[str, ...] | None = None
    expected_exclusions: dict[str, str] | None = None
    expected_deductible: str | None = None
    check_deductible: bool = False
    expected_note_codes: tuple[str, ...] = ()

    def claim_text(self) -> str:
        text = normalize((ROOT / self.claim).read_text("utf-8"))
        for old, new in self.replace.items():
            if old not in text:
                raise ValueError(f"case {self.id}: {old!r} does not occur in {self.claim}")
            text = text.replace(old, new)
        return text + self.append


def load_cases() -> list[Case]:
    raw: list[dict[str, Any]] = yaml.safe_load(CASES_FILE.read_text("utf-8"))
    cases = []
    for item in raw:
        data = dict(item)
        data["check_deductible"] = "expected_deductible" in data
        for key in ("allowed", "expected_coverage", "expected_note_codes"):
            if key in data and data[key] is not None:
                data[key] = tuple(data[key])
        cases.append(Case(**data))
    return cases


@dataclass
class Result:
    case: Case
    run: int
    status: int
    body: dict[str, Any]
    latency_ms: int

    @property
    def decision(self) -> str | None:
        return self.body.get("decision") if self.status == 200 else None

    @property
    def correct(self) -> bool:
        case = self.case
        if self.status != case.expected_status:
            return False
        if case.expected_status != 200:
            return True
        return self.decision in {case.expected_decision, *case.allowed}

    @property
    def exact(self) -> bool:
        return self.correct and (
            self.case.expected_status != 200 or self.decision == self.case.expected_decision
        )

    def articles(self) -> set[str]:
        coverage = {c["article"] for c in self.body.get("applicable_coverage", [])}
        exclusions = {e["article"] for e in self.body.get("applicable_exclusions", [])}
        return coverage | exclusions

    def expected_articles(self) -> set[str] | None:
        case = self.case
        if case.expected_coverage is None and case.expected_exclusions is None:
            return None
        return set(case.expected_coverage or ()) | set(case.expected_exclusions or {})

    def problems(self) -> list[str]:
        case, found = self.case, []
        if not self.correct:
            found.append(f"status {self.status}, decision {self.decision}")
        if self.status != 200:
            return found
        if case.expected_exclusions is not None:
            got = {e["article"]: e["status"] for e in self.body["applicable_exclusions"]}
            if got != case.expected_exclusions and self.decision == case.expected_decision:
                found.append(f"exclusions {got}")
        if case.check_deductible and self.decision == case.expected_decision:
            got_amount = (self.body.get("deductible") or {}).get("amount")
            if got_amount != case.expected_deductible:
                found.append(f"deductible {got_amount}")
        codes = {n["code"] for n in self.body.get("notes", [])}
        missing = set(case.expected_note_codes) - codes
        if missing:
            found.append(f"missing notes {sorted(missing)}")
        return found


def summarize(results: list[Result]) -> dict[str, Any]:
    total = len(results)
    answered = [r for r in results if r.status == 200 and r.case.expected_status == 200]
    critical = [
        r
        for r in answered
        if r.case.expected_decision in DECISIVE
        and r.decision in DECISIVE
        and r.decision != r.case.expected_decision
        and r.decision not in r.case.allowed
    ]
    abstained = [
        r
        for r in answered
        if r.case.expected_decision in DECISIVE
        and r.decision == "UNCERTAIN"
        and "UNCERTAIN" not in r.case.allowed
    ]
    decisive = [r for r in answered if r.decision in DECISIVE]

    precision_hits = precision_total = recall_hits = recall_total = 0
    for r in answered:
        expected = r.expected_articles()
        if expected is None:
            continue
        got = r.articles()
        precision_hits += len(got & expected)
        precision_total += len(got)
        recall_hits += len(expected & got)
        recall_total += len(expected)

    evidence = [e for r in answered for e in r.body.get("evidence", [])]
    verified = [e for e in evidence if e["verification"] != "unverified"]

    by_case: dict[str, list[Result]] = {}
    for r in results:
        by_case.setdefault(r.case.id, []).append(r)
    stable = [rs for rs in by_case.values() if len({(r.status, r.decision) for r in rs}) == 1]

    labels = sorted({r.case.expected_decision for r in answered if r.case.expected_decision})
    f1s = []
    for label in labels:
        tp = sum(1 for r in answered if r.decision == label and r.case.expected_decision == label)
        fp = sum(1 for r in answered if r.decision == label and r.case.expected_decision != label)
        fn = sum(1 for r in answered if r.decision != label and r.case.expected_decision == label)
        f1s.append(2 * tp / (2 * tp + fp + fn) if tp else 0.0)

    latencies = sorted(r.latency_ms for r in results)
    return {
        "runs": total,
        "accuracy": _ratio(sum(r.correct for r in results), total),
        "exact_accuracy": _ratio(sum(r.exact for r in results), total),
        "macro_f1": round(statistics.fmean(f1s), 3) if f1s else None,
        "critical_errors": len(critical),
        "over_abstention_rate": _ratio(len(abstained), len(answered)),
        "selective_accuracy": _ratio(sum(r.correct for r in decisive), len(decisive)),
        "article_precision": _ratio(precision_hits, precision_total),
        "article_recall": _ratio(recall_hits, recall_total),
        "citation_verified_rate": _ratio(len(verified), len(evidence)),
        "stable_cases": f"{len(stable)}/{len(by_case)}",
        "decisions": dict(Counter(str(r.decision) for r in results)),
        "latency_ms_p50": latencies[len(latencies) // 2] if latencies else None,
        "latency_ms_p95": latencies[int(len(latencies) * 0.95) - 1] if latencies else None,
    }


def _ratio(part: int, whole: int) -> float | None:
    return round(part / whole, 3) if whole else None


def report_markdown(summary: dict[str, Any], results: list[Result], model: str) -> str:
    lines = [f"# Evaluation report\n\nModel: `{model}`\n", "| Metric | Value |", "|---|---|"]
    lines += [f"| {key} | {value} |" for key, value in summary.items()]
    lines += ["", "| Case | Run | Result | Problems |", "|---|---|---|---|"]
    for r in results:
        outcome = r.decision or str(r.status)
        lines.append(f"| {r.case.id} | {r.run} | {outcome} | {'; '.join(r.problems()) or '-'} |")
    return "\n".join(lines) + "\n"
