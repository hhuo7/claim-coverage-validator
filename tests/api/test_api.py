import json
import uuid
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import func, select

from claim_validator.config import Settings
from claim_validator.ids import format_id
from claim_validator.main import create_app
from claim_validator.persistence.db import Database
from claim_validator.persistence.orm import LLMCallRow, ValidationRow
from claim_validator.reasoning.llm_client import LLMError
from claim_validator.services import ingestion_service
from tests.fakes import CLAIM_NUMBERS, FakeLLMClient, llm_fixture, sample
from tests.pdf import empty_pdf, text_pdf
from tests.unit.test_policy_structurer import with_live_art_5_2

PROBLEM = "application/problem+json"


def random_id(resource: str) -> str:
    return format_id(resource, uuid.uuid4())


async def upload(client: httpx.AsyncClient, path: str, name: str) -> httpx.Response:
    files = {"file": (f"{name}.md", sample(name).encode("utf-8"), "text/markdown")}
    return await client.post(path, files=files)


async def ingest_all(client: httpx.AsyncClient) -> tuple[str, dict[str, str]]:
    policy = await upload(client, "/policies", "policy")
    assert policy.status_code == 201, policy.text
    claims = {}
    for key in "abc":
        response = await upload(client, "/claims", f"claim_{key}")
        assert response.status_code == 201, response.text
        claims[key] = response.json()["id"]
    return policy.json()["id"], claims


async def validate(client: httpx.AsyncClient, claim_id: str, policy_id: str) -> httpx.Response:
    return await client.post("/validate", json={"claim_id": claim_id, "policy_id": policy_id})


async def count(db: Database, table: type[Any]) -> int:
    async with db.session() as session:
        return int((await session.execute(select(func.count()).select_from(table))).scalar_one())


def assert_problem(response: httpx.Response, status: int) -> dict[str, Any]:
    assert response.status_code == status, response.text
    assert response.headers["content-type"].startswith(PROBLEM)
    body: dict[str, Any] = response.json()
    assert body["status"] == status
    assert body["title"] and body["detail"]
    return body


# --- POST /policies ---------------------------------------------------------------


async def test_policy_upload_returns_a_summary(client: httpx.AsyncClient) -> None:
    response = await upload(client, "/policies", "policy")
    assert response.status_code == 201
    body = response.json()
    assert body["id"].startswith("pol_")
    assert len(body["id"]) == 30
    assert body["policy_number"] == "POL-2024-CAR-00142"
    assert body["content_hash"].startswith("sha256:")
    assert body["summary"]["coverage_articles"] == ["3.1", "3.2", "3.3", "3.4"]
    assert body["summary"]["exclusion_articles"] == ["5.1", "5.2", "5.3", "5.4"]
    assert body["summary"]["deductible"] == {"amount": "250.00", "currency": "EUR"}
    assert body["summary"]["period"] == {"start": "2024-01-01", "end": "2024-12-31"}
    assert body["warnings"] == []


async def test_policy_as_json_body(client: httpx.AsyncClient) -> None:
    response = await client.post(
        "/policies", json={"content": sample("policy"), "content_type": "text/markdown"}
    )
    assert response.status_code == 201
    assert response.json()["policy_number"] == "POL-2024-CAR-00142"


async def test_policy_as_pdf(client: httpx.AsyncClient) -> None:
    pdf = text_pdf(sample("policy").replace("**", ""))
    response = await client.post(
        "/policies", files={"file": ("policy.pdf", pdf, "application/pdf")}
    )
    assert response.status_code == 201, response.text
    assert response.json()["summary"]["exclusion_articles"] == ["5.1", "5.2", "5.3", "5.4"]


async def test_the_same_policy_twice_is_stored_once(
    client: httpx.AsyncClient, llm: FakeLLMClient
) -> None:
    first = await upload(client, "/policies", "policy")
    again = await client.post("/policies", json={"content": sample("policy") + "\n\n"})
    assert again.status_code == 200
    assert again.json()["id"] == first.json()["id"]
    assert len(llm.calls_for("structure_policy")) == 1


async def test_get_policy_returns_the_structure(client: httpx.AsyncClient) -> None:
    created = (await upload(client, "/policies", "policy")).json()
    response = await client.get(f"/policies/{created['id']}")
    assert response.status_code == 200
    clauses = response.json()["structured"]["clauses"]
    assert [c["clause_id"] for c in clauses][-1] == "pol:condition-1"


async def test_unknown_policy_is_404(client: httpx.AsyncClient) -> None:
    assert_problem(await client.get(f"/policies/{random_id('policy')}"), 404)


async def test_a_claim_uploaded_as_a_policy_is_422(
    client: httpx.AsyncClient, llm: FakeLLMClient
) -> None:
    llm.on("segment_policy", {"document_type": "claim", "clauses": []})
    body = assert_problem(await upload(client, "/policies", "claim_a"), 422)
    assert body["title"] == "Wrong document type"


# --- POST /claims -------------------------------------------------------------------


async def test_claim_upload_returns_a_summary(client: httpx.AsyncClient) -> None:
    response = await upload(client, "/claims", "claim_b")
    assert response.status_code == 201
    body = response.json()
    assert body["id"].startswith("clm_")
    assert body["claim_number"] == "CLM-2024-00412"
    assert body["policy_number"] == "POL-2024-CAR-00142"
    assert body["matching_policies"] == []
    summary = body["summary"]
    assert summary["damage_items"] == 1
    assert summary["fact_count"] == 13


async def test_claim_as_json_body_and_detail(client: httpx.AsyncClient) -> None:
    created = await client.post("/claims", json={"content": sample("claim_c")})
    assert created.status_code == 201
    detail = await client.get(f"/claims/{created.json()['id']}")
    assert detail.status_code == 200
    facts = {f["name"]: f for f in detail.json()["facts"]["facts"]}
    assert facts["activity.competitive"]["provenance"] == "policyholder_statement"
    assert facts["incident.date"]["value"] == "2024-11-22"


async def test_unknown_claim_is_404(client: httpx.AsyncClient) -> None:
    assert_problem(await client.get(f"/claims/{random_id('claim')}"), 404)


# --- POST /validate: the three samples ------------------------------------------------


async def test_validate_claim_a_covered(client: httpx.AsyncClient) -> None:
    policy_id, claims = await ingest_all(client)
    response = await validate(client, claims["a"], policy_id)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["decision"] == "COVERED"
    assert [c["article"] for c in body["applicable_coverage"]] == ["3.2"]
    assert body["applicable_exclusions"] == []
    assert body["deductible"] == {
        "amount": "0.00",
        "currency": "EUR",
        "waived": True,
        "basis": body["deductible"]["basis"],
    }
    assert body["confidence"]["level"] == "HIGH"
    assert body["requires_human_review"] is False
    assert all(e["verification"] != "unverified" for e in body["evidence"])
    meta = body["metadata"]
    assert meta["model"] == "fake/assessor"
    assert meta["challenger_model"] == "fake/challenger"
    assert meta["prompt_version"] == "assess_v1+challenge_v1"
    assert meta["rule_trace"][-1] == "D2:agree"
    assert "rule_trace" not in body


async def test_validate_claim_b_not_covered(client: httpx.AsyncClient) -> None:
    policy_id, claims = await ingest_all(client)
    body = (await validate(client, claims["b"], policy_id)).json()
    assert body["decision"] == "NOT_COVERED"
    assert body["applicable_exclusions"][0]["article"] == "5.3"
    assert body["applicable_exclusions"][0]["status"] == "APPLIES"
    assert body["deductible"] is None
    assert body["confidence"] == {
        "score": 0.9,
        "level": "HIGH",
        "factors": body["confidence"]["factors"],
    }
    assert body["requires_human_review"] is True
    bac = next(e for e in body["evidence"] if e["reference"] == "driver.bac")
    assert "BAC of 0.9" in bac["quote"]


async def test_validate_claim_c_uncertain_is_a_normal_answer(client: httpx.AsyncClient) -> None:
    policy_id, claims = await ingest_all(client)
    response = await validate(client, claims["c"], policy_id)
    assert response.status_code == 200
    body = response.json()
    assert body["decision"] == "UNCERTAIN"
    assert body["applicable_exclusions"] == [
        {
            "article": "5.2",
            "text": "Damage occurring during racing, time trials, or competitive driving events "
            "on closed circuits",
            "status": "MAY_APPLY",
            "reasoning": body["applicable_exclusions"][0]["reasoning"],
        }
    ]
    assert body["confidence"]["score"] == 0.69
    assert body["confidence"]["level"] == "MEDIUM"
    assert body["deductible"]["amount"] == "250.00"
    assert body["requires_human_review"] is True
    assert "AMBIGUOUS_WORDING" in {n["code"] for n in body["notes"]}


async def test_validations_are_stored_append_only(client: httpx.AsyncClient, db: Database) -> None:
    policy_id, claims = await ingest_all(client)
    first = (await validate(client, claims["a"], policy_id)).json()
    second = (await validate(client, claims["a"], policy_id)).json()
    assert first["metadata"]["validation_id"] != second["metadata"]["validation_id"]
    assert await count(db, ValidationRow) == 2
    # 1 policy structuring + 3 extractions + 2 x (assessment + challenger)
    assert await count(db, LLMCallRow) == 8


# --- POST /validate: errors -----------------------------------------------------------


async def test_a_claim_on_another_policy_is_409_before_any_llm_call(
    client: httpx.AsyncClient, llm: FakeLLMClient
) -> None:
    policy_id = (await upload(client, "/policies", "policy")).json()["id"]

    def on_other_policy(text: str) -> str:
        return text.replace("CLM-2024-00334", "CLM-2024-00999").replace(
            "POL-2024-CAR-00142", "POL-2023-CAR-00001"
        )

    extraction = json.loads(on_other_policy(json.dumps(llm_fixture("extract_claim_a"))))
    llm.on("extract_claim", extraction, marker="CLM-2024-00999")
    created = await client.post("/claims", json={"content": on_other_policy(sample("claim_a"))})
    claim_id = created.json()["id"]

    body = assert_problem(await validate(client, claim_id, policy_id), 409)
    assert "POL-2023-CAR-00001" in body["detail"]
    assert llm.calls_for("assess") == []
    assert llm.calls_for("challenge") == []


async def test_validate_unknown_ids_is_404(client: httpx.AsyncClient) -> None:
    policy_id, claims = await ingest_all(client)
    assert_problem(await validate(client, random_id("claim"), policy_id), 404)
    assert_problem(await validate(client, claims["a"], random_id("policy")), 404)


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"claim_id": "not-an-id", "policy_id": random_id("policy")},
        {"claim_id": random_id("claim")},
        {"claim_id": str(uuid.uuid4()), "policy_id": random_id("policy")},
    ],
)
async def test_validate_with_an_invalid_body_is_422(
    client: httpx.AsyncClient, body: dict[str, str]
) -> None:
    assert_problem(await client.post("/validate", json=body), 422)


async def test_swapped_ids_say_which_kind_was_given(client: httpx.AsyncClient) -> None:
    policy_id, claims = await ingest_all(client)
    body = assert_problem(await validate(client, policy_id, claims["a"]), 422)
    assert "that is a policy id" in body["detail"]


# --- links between policies, claims and validations -----------------------------------


async def test_a_claim_lists_the_policies_with_its_number(client: httpx.AsyncClient) -> None:
    policy_id, claims = await ingest_all(client)
    detail = (await client.get(f"/claims/{claims['a']}")).json()
    assert [p["id"] for p in detail["matching_policies"]] == [policy_id]
    assert detail["matching_policies"][0]["policy_number"] == "POL-2024-CAR-00142"
    assert detail["validations"] == []


async def test_policy_and_claim_link_to_their_validations(client: httpx.AsyncClient) -> None:
    policy_id, claims = await ingest_all(client)
    result = (await validate(client, claims["c"], policy_id)).json()
    validation_id = result["metadata"]["validation_id"]
    assert validation_id.startswith("val_")
    assert result["metadata"]["claim_id"] == claims["c"]
    assert result["metadata"]["policy_id"] == policy_id

    policy = (await client.get(f"/policies/{policy_id}")).json()
    assert {c["id"] for c in policy["claims"]} == set(claims.values())
    assert [v["id"] for v in policy["validations"]] == [validation_id]

    claim = (await client.get(f"/claims/{claims['c']}")).json()
    assert claim["validations"] == [policy["validations"][0]]
    assert claim["validations"][0]["decision"] == "UNCERTAIN"


async def test_get_validation_returns_the_stored_result(client: httpx.AsyncClient) -> None:
    policy_id, claims = await ingest_all(client)
    result = (await validate(client, claims["b"], policy_id)).json()
    stored = await client.get(f"/validations/{result['metadata']['validation_id']}")
    assert stored.status_code == 200
    assert stored.json() == result


async def test_unknown_validation_is_404(client: httpx.AsyncClient) -> None:
    assert_problem(await client.get(f"/validations/{random_id('validation')}"), 404)


async def test_llm_outage_is_503_and_nothing_is_stored(
    client: httpx.AsyncClient, llm: FakeLLMClient, db: Database
) -> None:
    policy_id, claims = await ingest_all(client)
    llm.on("assess", LLMError("assess: the LLM provider failed: timeout"))
    response = await validate(client, claims["a"], policy_id)
    assert_problem(response, 503)
    assert response.headers["retry-after"] == "30"
    assert await count(db, ValidationRow) == 0


# --- upload errors ----------------------------------------------------------------------


@pytest.fixture
def limited_client(settings: Settings, llm: FakeLLMClient, db: Database) -> httpx.AsyncClient:
    small = settings.model_copy(update={"max_upload_mb": 0.001, "max_document_chars": 500})
    app: FastAPI = create_app(settings=small, llm=llm, db=db)
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")


async def test_an_upload_over_the_size_limit_is_413(limited_client: httpx.AsyncClient) -> None:
    async with limited_client as client:
        big = b"x" * 5000
        body = assert_problem(
            await client.post("/policies", files={"file": ("big.txt", big, "text/plain")}), 413
        )
        assert body["title"] == "Payload too large"


async def test_a_document_over_the_text_limit_is_413(limited_client: httpx.AsyncClient) -> None:
    async with limited_client as client:
        text = "word " * 180  # under the byte limit, over 500 characters
        body = assert_problem(await client.post("/claims", json={"content": text}), 413)
        assert body["title"] == "Document too large"


async def test_an_image_upload_is_415(client: httpx.AsyncClient) -> None:
    png = b"\x89PNG\r\n\x1a\n" + b"\x00" * 20
    assert_problem(
        await client.post("/claims", files={"file": ("photo.png", png, "image/png")}), 415
    )


async def test_an_unsupported_content_type_is_415(client: httpx.AsyncClient) -> None:
    response = await client.post(
        "/claims", content=b"<p>hi</p>", headers={"content-type": "text/html"}
    )
    assert_problem(response, 415)


async def test_a_multipart_upload_without_a_file_is_415(client: httpx.AsyncClient) -> None:
    assert_problem(await client.post("/claims", data={"text": "hello"}), 415)


@pytest.mark.parametrize(
    "body", [b"{not json", b'{"content": ""}', b'{"content": "x", "content_type": "text/html"}']
)
async def test_an_invalid_json_document_is_422(client: httpx.AsyncClient, body: bytes) -> None:
    response = await client.post(
        "/claims", content=body, headers={"content-type": "application/json"}
    )
    assert_problem(response, 422)


async def test_a_pdf_without_text_is_422(client: httpx.AsyncClient) -> None:
    response = await client.post(
        "/claims", files={"file": ("scan.pdf", empty_pdf(), "application/pdf")}
    )
    body = assert_problem(response, 422)
    assert "OCR" in body["detail"]


# --- operations ---------------------------------------------------------------------


async def test_health_and_readiness(client: httpx.AsyncClient) -> None:
    assert (await client.get("/health")).json() == {"status": "ok"}
    assert (await client.get("/ready")).json() == {"status": "ready"}


async def test_openapi_documents_both_upload_formats(client: httpx.AsyncClient) -> None:
    spec = (await client.get("/openapi.json")).json()
    content = spec["paths"]["/policies"]["post"]["requestBody"]["content"]
    assert {"multipart/form-data", "application/json"} <= set(content)
    assert "/validate" in spec["paths"]


async def test_a_gate_decision_makes_no_llm_call(
    client: httpx.AsyncClient, llm: FakeLLMClient
) -> None:
    policy_id = (await upload(client, "/policies", "policy")).json()["id"]

    def after_the_period(text: str) -> str:
        return text.replace("14 October 2024", "2 January 2025").replace("2024-10-14", "2025-01-02")

    extraction = json.loads(after_the_period(json.dumps(llm_fixture("extract_claim_a"))))
    llm.on("extract_claim", extraction, marker="2 January 2025")
    created = await client.post("/claims", json={"content": after_the_period(sample("claim_a"))})
    claim_id = created.json()["id"]

    body = (await validate(client, claim_id, policy_id)).json()
    assert body["decision"] == "NOT_COVERED"
    assert body["metadata"]["rule_trace"][-1] == "G2:outside_period"
    assert body["metadata"]["challenger_model"] is None
    assert llm.calls_for("assess") == [] and llm.calls_for("challenge") == []


async def test_challenger_off_makes_one_call(
    settings: Settings, llm: FakeLLMClient, db: Database
) -> None:
    app = create_app(
        settings=settings.model_copy(update={"challenger_mode": "off"}), llm=llm, db=db
    )
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        policy_id, claims = await ingest_all(client)
        body = (await validate(client, claims["a"], policy_id)).json()
    assert body["decision"] == "COVERED"
    assert body["metadata"]["prompt_version"] == "assess_v1"
    assert body["metadata"]["challenger_model"] is None
    assert llm.calls_for("challenge") == []


# --- regressions from live runs ---------------------------------------------------------


async def test_claim_c_stays_uncertain_when_art_5_2_is_structured_as_field_tests(
    client: httpx.AsyncClient, llm: FakeLLMClient
) -> None:
    # The live structurer tested activity.competitive == true; the guard turns that leaf
    # into a judgement, so the claimant's own "no competitive element" cannot decide it.
    llm.on("structure_policy", with_live_art_5_2())
    assessment = json.loads(
        json.dumps(llm_fixture("assess_claim_c")).replace("pol:art-5.2/e1", "pol:art-5.2/e2")
    )
    llm.on("assess", assessment, marker=CLAIM_NUMBERS["c"])
    policy_id, claims = await ingest_all(client)

    body = (await validate(client, claims["c"], policy_id)).json()
    assert body["decision"] == "UNCERTAIN"
    assert [x["article"] for x in body["applicable_exclusions"]] == ["5.2"]
    assert "pol:art-5.2/e2" in llm.calls_for("assess")[-1].user


async def test_a_policy_is_structured_again_after_the_structurer_changes(
    client: httpx.AsyncClient, llm: FakeLLMClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    first = (await upload(client, "/policies", "policy")).json()
    monkeypatch.setattr(ingestion_service, "STRUCTURER_VERSION", "structure_v9.9")
    second = await upload(client, "/policies", "policy")
    assert second.status_code == 201
    assert second.json()["id"] != first["id"]
    assert len(llm.calls_for("structure_policy")) == 2
    # The earlier structure stays readable: validations made with it remain auditable.
    assert (await client.get(f"/policies/{first['id']}")).status_code == 200
