# Claim Coverage Validator

A REST API that decides whether an insurance claim is covered by a policy. The response includes the decision, the coverage and exclusion articles involved, the deductible, verified quotes from both documents, a confidence score and notes for the adjuster.

## Key features

- `POST /policies`, `POST /claims` and `POST /validate`, plus GET lookups and a web interface at `/`.
- Policies and claims as PDF, markdown or text, uploaded as a file or sent as JSON.
- `UNCERTAIN` as a first-class outcome, with both readings of ambiguous wording or the fact that is missing.
- The LLM interprets and code decides: three-valued logic, gates G1-G4 and decision table R1-R8.
- Evidence quotes cut from the stored documents by span and verified, never taken from model text.
- A blind challenger model that can make a decision more cautious.
- Human-review routing, with the rule trace and model, prompt and engine versions stored for every validation.

## Tech stack

- Python 3.13, FastAPI, Pydantic v2, pydantic-settings, Uvicorn
- LiteLLM behind an `LLMClient` protocol, so any provider works in `provider/model` form
- SQLAlchemy 2 (async) and Alembic; SQLite locally, PostgreSQL 17 in Docker
- pypdf for PDF text, rapidfuzz for quote matching, structlog for logging
- uv, pytest with Hypothesis, ruff, mypy, pip-audit

## Installation and running

### Prerequisites

- Python 3.13
- [uv](https://github.com/astral-sh/uv) package manager

### Setup

1. Clone the repository:

```bash
git clone https://github.com/hhuo7/claim-coverage-validator.git
cd claim-coverage-validator
```


2. Install, configure and start:

```bash
uv sync
cp .env.example .env          # then set LLM_MODEL and the provider API key
uv run alembic upgrade head   # creates the SQLite database
uv run uvicorn claim_validator.main:app --factory --reload
```

Open http://127.0.0.1:8000/ for the web interface, or http://127.0.0.1:8000/docs for the interactive API.

### Web interface

The page at `/` is plain HTML, CSS and JavaScript in [src/claim_validator/web/](src/claim_validator/web/), served by the same app with no build step. On it you can:

- upload or paste a policy and a claim, then see what was extracted, including each fact with its source quote
- pick the policy from the claim's matching policies, or open stored records by id
- validate, and read the decision: the coverage and exclusion clauses that apply, the deductible, notes ordered by severity, the evidence with its verification status, confidence factors and the rule trace

Each result's id is put in the URL (`/#val_...`), so a result can be reopened or shared. 

With Docker (API and PostgreSQL; the migrations run first):

```bash
cp .env.example .env          # set the API key
docker compose up --build
```

### Example

```bash
# Upload documents: multipart file (PDF, markdown or text) or JSON {"content": "..."}
curl -s -F "file=@samples/policy.md" http://127.0.0.1:8000/policies
#   -> {"id": "pol_01ma2e6ranf2ds6c9qe1m3akrt", "policy_number": "POL-2024-CAR-00142", ...}
curl -s -F "file=@samples/claim_c.md" http://127.0.0.1:8000/claims
#   -> {"id": "clm_01ma2e6rbfeext1a7jwrf52a4d", "policy_number": "POL-2024-CAR-00142",
#       "matching_policies": [{"id": "pol_01ma2e6ranf2ds6c9qe1m3akrt", ...}], ...}

# Validate
curl -s -X POST http://127.0.0.1:8000/validate \
  -H "Content-Type: application/json" \
  -d '{"claim_id": "clm_01ma2e6rbfeext1a7jwrf52a4d", "policy_id": "pol_01ma2e6ranf2ds6c9qe1m3akrt"}'
```

In Windows PowerShell, `curl` is an alias for `Invoke-WebRequest`; type `curl.exe` instead.

Ids carry their type: `pol_` policy, `clm_` claim, `val_` validation. Passing one kind where another belongs is a 422 that says which kind it was. A claim lists the stored policies with its policy number in `matching_policies`; `GET /policies/{id}` and `GET /claims/{id}` list the claims and validations linked to them.

Response for Claim C (shortened):

```json
{
  "decision": "UNCERTAIN",
  "applicable_coverage": [{"article": "3.2", "title": "Damage to own vehicle", "text": "Damage to own vehicle (collision, fire, theft)"}],
  "applicable_exclusions": [{
    "article": "5.2",
    "status": "MAY_APPLY",
    "text": "Damage occurring during racing, time trials, or competitive driving events on closed circuits",
    "reasoning": "The policy does not define 'competitive driving event'. ..."
  }],
  "deductible": {"amount": "250.00", "currency": "EUR", "waived": false,
                 "basis": "Policy deductible. The waiver conditions are not met. Applies if the claim is found covered."},
  "evidence": [
    {"source": "claim", "reference": "activity.timed", "quote": "There were no lap times recorded and no competitive element",
     "span": [486, 545], "verification": "verified", "supports": "exclusion"}
  ],
  "confidence": {"score": 0.69, "level": "MEDIUM",
                 "factors": {"element_support": 0.7, "citations_verified": 1.0, "fact_provenance": 0.53, "challenger_agreement": 0.0}},
  "notes": [
    {"severity": "warning", "code": "AMBIGUOUS_WORDING", "message": "Article 5.2 can be read more than one way. Reading 1: ... Reading 2: ..."},
    {"severity": "warning", "code": "SELF_REPORTED_FACTS", "message": "... (activity.competitive)."},
    {"severity": "info", "code": "CHALLENGER_VIEW", "message": "An independent reading of the documents concluded COVERED: ..."}
  ],
  "requires_human_review": true,
  "metadata": {
    "rule_trace": ["G1:pass", "G2:pass", "G3:skipped", "G4:pass", "R4:art-5.2", "D1:pass", "D2:engine_uncertain_kept"],
    "validation_id": "val_01ma2e6rcee3v90vew6hpbddhb",
    "claim_id": "clm_01ma2e6rbfeext1a7jwrf52a4d", "policy_id": "pol_01ma2e6ranf2ds6c9qe1m3akrt",
    "engine_version": "1.0.0", "prompt_version": "assess_v1+challenge_v1"
  }
}
```

### Results for the sample claims

| Claim | Decision | Why | Deductible | Confidence | Review |
|---|---|---|---|---|---|
| A: rear-end collision | `COVERED` | Art 3.2: collision damage to the insured vehicle | EUR 0, waived by the Special Conditions | 0.90 HIGH | no |
| B: drink-driving | `NOT_COVERED` | Art 5.3: police breathalyser recorded BAC 0.9, above 0.5 | none | 0.90 HIGH | yes: above the EUR 5,000 automatic limit |
| C: track day | `UNCERTAIN` | Art 5.2 "competitive driving events" is undefined; an untimed, non-competitive session fits one reading and not the other | EUR 250 if covered | 0.68 MEDIUM | yes |

`UNCERTAIN` is a normal answer. The API returns it when the wording can be read two ways, a needed fact is missing, or the documents contradict each other. It always says what would resolve the case.

### Endpoints

| Method and path | Purpose | Status codes |
|---|---|---|
| `POST /policies` | Ingest a policy (multipart `file` or JSON `{content, content_type}`) | 201 created, 200 already stored, 413, 415, 422, 503 |
| `GET /policies/{id}` | The stored structure, plus the claims naming this policy number and its validations | 200, 404, 422 |
| `POST /claims` | Ingest a claim; the response lists `matching_policies` | 201, 200, 413, 415, 422, 503 |
| `GET /claims/{id}` | The extracted facts, matching policies and the claim's validations | 200, 404, 422 |
| `POST /validate` | Validate `{claim_id, policy_id}` | 200 (including `UNCERTAIN`), 404, 409 claim is for another policy, 422, 503 |
| `GET /validations/{id}` | A stored validation, same shape as the `/validate` response | 200, 404, 422 |
| `GET /health`, `GET /ready` | Liveness; readiness including the database | 200 |

Errors use `application/problem+json` (RFC 9457).

## Configuration

All settings come from environment variables; [.env.example](.env.example) lists them with defaults. The main ones:

| Variable | Default | Purpose |
|---|---|---|
| `LLM_MODEL` | `anthropic/claude-sonnet-5` | Model for structuring, extraction and assessment, in LiteLLM `provider/model` form |
| `CHALLENGER_MODEL` | `groq/llama-3.3-70b-versatile` | A model from another family is recommended |
| `CHALLENGER_MODE` | `gate` | `off`, `shadow` (note only) or `gate` (can escalate) |
| `DATABASE_URL` | SQLite file | `postgresql+asyncpg://...` in production |
| `REVIEW_ADVERSE` | `true` | `NOT_COVERED` goes to review, except a grounded denial: an exclusion decided in code on official records only, with high confidence |
| `AUTO_LIMIT_EUR` | `5000` | Above this estimate, always review |

## Tests

```bash
uv run pytest                  # unit and API tests, no API key needed
uv run pytest --cov=claim_validator
uv run ruff check . && uv run ruff format --check . && uv run mypy src tests
```

The tests use `FakeLLMClient` ([tests/fakes.py](tests/fakes.py)), which runs the real output schemas over canned responses, so the services follow the production code path except for the network call. They cover:

- every gate, decision rule and downgrade rule
- three-valued logic and the confidence score, including Hypothesis property tests
- citation verification and the parsers, including generated PDFs
- every endpoint with both input formats and every error status
- claims A, B and C end to end
- the Alembic migration against the ORM

### Evaluation

```bash
uv run pytest -m live tests/eval
```

This runs the golden set in [tests/eval/cases.yaml](tests/eval/cases.yaml) against the configured real model: the three samples plus 13 variations that each change one thing (BAC 0.5 against 0.51, the day after the period, timed laps, a ride-hailing trip, prompt injection, and so on). It writes a report to `eval-results/` and enforces the release gate:
- no `COVERED`/`NOT_COVERED` swaps
- A, B and C right in every run
- every citation verified

It skips when no API key is set. Results are logged in [docs/eval-log.md](docs/eval-log.md).

## How it works

The LLM interprets; deterministic code decides.

```mermaid
flowchart TB
    client["API client"]

    subgraph api["API layer (FastAPI)"]
        r1["policies router"]
        r2["claims router"]
        r3["validate router"]
        ph["problem+json handlers"]
    end

    subgraph svc["Application services"]
        ing["IngestionService"]
        val["ValidationService"]
    end

    subgraph dom["Domain (pure Python, no I/O)"]
        pre["prechecks"]
        ev["computable evaluators"]
        eng["decision engine"]
        ded["deductible"]
        conf["confidence"]
        expl["explanation builder"]
    end

    subgraph adp["Adapters"]
        prs["parsers: text, markdown, PDF"]
        seg["segmenter"]
        llm["LLMClient (LiteLLM adapter)"]
        cit["citation verifier"]
        repo["repositories (SQLAlchemy)"]
    end

    db[("PostgreSQL")]
    prov["LLM providers"]
    client --> api
    r1 --> ing
    r2 --> ing
    r3 --> val
    ing --> prs --> seg
    ing --> llm
    ing --> repo
    val --> repo
    val --> llm
    val --> cit
    val --> pre
    val --> ev
    val --> eng
    eng --> ded
    eng --> conf
    eng --> expl
    repo --> db
    llm --> prov
```

1. **Ingest the policy.** The policy is split into clauses with a regex segmenter; when there are no article numbers, an LLM does the split instead. The LLM then turns each clause into elements. A *computable* element tests a typed fact (`driver.bac > 0.5`). An *interpretive* element needs judgement ("the activity was a competitive driving event"). Schedule values (policy number, period, deductible, plate) are cross-checked with regexes, and the document text wins.
2. **Ingest the claim.** The LLM extracts typed facts from a fixed catalogue. Each fact carries a provenance (official record, claim form, narrative, or the policyholder's own statement) and a quote. Every quote is located in the stored text, and form fields are cross-checked with regexes.
3. **Validate.** Two LLM calls run in parallel:
   - one judges only the interpretive elements, and may answer `AMBIGUOUS` with two readings
   - a blind challenger reads the raw documents without seeing the engine's work

   The engine then applies gates G1-G4 (policy number, period, vehicle, critical facts) and evaluates the elements with three-valued logic. A burden-of-proof rule means an exclusion needs a supporting fact to trigger. The decision table R1-R8 picks the outcome. D1 downgrades a decisive answer with weak evidence, and D2 compares the result with the challenger.
4. **Explain.** Evidence quotes are always cut from the stored documents by span. Every step is listed in `metadata.rule_trace`.

```mermaid
flowchart TD
    start(["decide()"]) --> g["Gate rules G1-G4"]
    g -->|"G1 policy mismatch"| err["409 error (not a decision)"]
    g -->|"G2 outside period"| nc1["NOT_COVERED"]
    g -->|"G3 or G4"| unc1["UNCERTAIN"]
    g -->|pass| res["Resolve elements: computable in code, interpretive by majority vote"]
    res --> bop["Burden of proof for exclusions"]
    bop --> cl["Evaluate clauses with Kleene logic"]
    cl --> tbl["Decision table R1-R8, first match wins"]
    tbl --> dd["Deductible"]
    dd --> cf["Confidence"]
    cf --> d1["D1: LOW confidence or unverified deciding citation"]
    d1 --> d2["D2: compare with challenger"]
    d2 --> rv["Review routing"]
    rv --> ex["Explanation builder"]
    ex --> out(["Decision + rule_trace"])
```
The challenger can make a decision more cautious, never less. A provider failure returns 503; it is never reported as `UNCERTAIN`. Names, date of birth and address are replaced by placeholders before any text goes to a model.

## Key decisions

- **The LLM interprets, code decides.** The model reads documents and judges wording; a deterministic engine produces the decision, so the same inputs give the same answer and every step can be audited.
- **Three-valued logic.** An unknown fact stays unknown instead of being read as false, which is how `UNCERTAIN` arises from the logic rather than from a fallback.
- **Burden of proof on exclusions, and its reverse.** An exclusion with nothing in the claim pointing to it does not apply; but when the rest of an exclusion is met, the claimant's own account cannot rule it out.
- **Judgement facts.** Facts that restate an undefined policy term, such as "competitive", can only be judged by the model with readings, never tested as a field, so an ambiguity cannot disappear during structuring.
- **The challenger can only escalate.** It reads the raw documents without the engine's work; disagreement makes the result more cautious or sends it to review.
- **Citations from stored spans.** Quotes are cut from the stored text by position, so a quote in the response cannot be invented.
- **Errors are not `UNCERTAIN`.** A provider failure or invalid model output returns 503, so outages never show up as ambiguous claims.
- **Review routing and grounded denials.** Uncertain results, low confidence, self-reported deciding facts, suspected injection and amounts above the limit go to a person. A denial decided in code on official records only is not reviewed by default.
- **One LLM import.** LiteLLM sits behind a protocol, so the provider can be swapped by configuration and tests run on fakes.

## Guardrails and security

Model guardrails:

- Documents are passed inside `<policy>` and `<claim>` tags, and every prompt states that their content is data.
- Instruction-like text in a document ("ignore previous instructions", "you must approve", role markers) adds an `INSTRUCTION_IN_DOCUMENT` warning and sends the case to review ([guards.py](src/claim_validator/reasoning/guards.py)). The model never produces the decision, so injected text can at most change one element's assessment.
- Model output is validated against strict Pydantic schemas. One repair attempt is made; a second failure is a 503, never a partial decision.
- Judgement rules are enforced in code: `SATISFIED` must cite facts, `AMBIGUOUS` needs two different readings, `UNKNOWN` must name the missing fact.
- Temperature 0 where the provider supports it.
- Policy schedule values and claim form fields are cross-checked with regexes; where the regex finds a value, the document wins.
- Every fact carries its provenance, and facts resting only on the policyholder's word are flagged for review.

Input and output:

- Upload size limit (413), file type allow-list (415) and a document length limit (`MAX_DOCUMENT_CHARS`). Scanned PDFs without text are rejected.
- Labelled name, date of birth and address fields are replaced by placeholders before any text goes to a model. Document text is not logged.
- Secrets come only from environment variables; `.env` is git-ignored.
- The web interface renders all data with `textContent`, never as HTML.
- No authentication in v1, as scoped by the case. In production the service sits behind the insurer's gateway with OAuth2, rate limiting and restricted CORS.
- The result goes through strict Pydantic validation.
- On a validation failure, one repair retry is made with the validation error included. If it fails again, the service returns 503. It never returns a partial or guessed decision.

## Assumptions

- Documents are in English and amounts in EUR. A policy insures one vehicle.
- When neither document states a unit for BAC, both are read in the same unit, and a note says so.
- An admission of fault on the claim form is accepted as provisional evidence for the deductible waiver. A note flags that it is not officially confirmed.
- The insurer carries the burden of proof for exclusions: an exclusion with no supporting fact in the claim does not apply.
- The reverse also holds: when the rest of an exclusion is met, the claimant's own description of the event cannot rule it out. The result is UNCERTAIN, with a request for an independent account.
- Ambiguous wording is not resolved in favour of either side automatically. It becomes `UNCERTAIN` with both readings.
- No authentication or multi-tenancy in v1. That includes the web interface.

## Known limitations

- The model fixtures are hand-written, not recorded from real runs.
- If policy structuring turns an undefined term into a computable test, an ambiguity like Claim C's can disappear. This happened on the first live run: Art. 5.2 became `activity.competitive == true`, and Claim C came out COVERED. Facts that only restate a policy concept are now marked as judgement facts, and code turns any computable test on them into an interpretive one, with a warning. Other undefined terms still rely on the prompt, so a person should review each structured wording once per product version.
- A stored policy is reused only if it was structured by the same structurer version (`STRUCTURER_VERSION`). After a structurer change, uploading the same text structures it again under a new id. Earlier validations keep pointing to the structure they used.
- Scanned PDFs without a text layer are rejected (no OCR). The original upload is not stored, only its normalized text.
- Validation is synchronous: one assessment call and one challenger call, in parallel.

## Project layout

```text
src/claim_validator/
  api/          routes, request and response schemas, problem+json handlers
  domain/       pure decision logic: facts, three-valued logic, gates, rules, deductible, confidence
  ingestion/    parsing, normalization, pseudonymization, segmentation, policy structuring, claim extraction
  reasoning/    LLM client, prompts, output schemas, assessor, challenger, citations, guards
  services/     ingestion and validation orchestration
  persistence/  SQLAlchemy models, repositories
  web/          the static web interface, mounted at /
migrations/     Alembic
tests/          unit/, api/, eval/, fixtures/
```

## Preview
<img width="1468" height="837" alt="image" src="https://github.com/user-attachments/assets/f7a309ca-c8d1-4e1a-8d63-d8c5256e0b52" />
<img width="1442" height="867" alt="image" src="https://github.com/user-attachments/assets/b2aed3ff-52ae-4859-94c1-c216b66f2339" />
<img width="1452" height="850" alt="image" src="https://github.com/user-attachments/assets/2b0c8a7a-f493-4ad5-9463-f4cb15da4eaa" />
<img width="1452" height="821" alt="image" src="https://github.com/user-attachments/assets/5ae69ccc-ce38-4f8b-b294-85bd391ca85a" />





 
