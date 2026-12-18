from collections.abc import Sequence
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request, Response, status
from pydantic import ValidationError
from sqlalchemy import text
from starlette.datastructures import UploadFile

from claim_validator.api.problems import (
    InvalidBodyError,
    PayloadTooLargeError,
    UnsupportedMediaTypeError,
)
from claim_validator.api.schemas import (
    ClaimDetailOut,
    ClaimOut,
    ClaimRef,
    ClaimSummary,
    DocumentIn,
    MoneyOut,
    PolicyDetailOut,
    PolicyOut,
    PolicyRef,
    PolicySummary,
    Problem,
    ValidateIn,
    ValidationMetadataOut,
    ValidationOut,
    ValidationRef,
)
from claim_validator.config import Settings
from claim_validator.domain.models import ClaimFacts, ClauseKind, Decision, StructuredPolicy
from claim_validator.ids import ClaimId, PolicyId, ValidationId
from claim_validator.persistence.db import Database
from claim_validator.persistence.orm import ClaimRow, PolicyRow, ValidationRow
from claim_validator.persistence.repositories import (
    ClaimRepository,
    PolicyRepository,
    ValidationRepository,
)
from claim_validator.services.errors import NotFoundError
from claim_validator.services.ingestion_service import IngestionService, Upload
from claim_validator.services.validation_service import ValidationService

router = APIRouter()

_DOCUMENT_BODY = {
    "requestBody": {
        "required": True,
        "content": {
            "multipart/form-data": {
                "schema": {
                    "type": "object",
                    "properties": {"file": {"type": "string", "format": "binary"}},
                    "required": ["file"],
                }
            },
            "application/json": {"schema": DocumentIn.model_json_schema()},
        },
    }
}
_ERRORS: dict[int | str, dict[str, Any]] = {
    code: {"model": Problem, "content": {"application/problem+json": {}}}
    for code in (404, 409, 413, 415, 422, 503)
}


def _settings(request: Request) -> Settings:
    settings: Settings = request.app.state.settings
    return settings


def _db(request: Request) -> Database:
    db: Database = request.app.state.db
    return db


def _ingestion(request: Request) -> IngestionService:
    service: IngestionService = request.app.state.ingestion
    return service


def _validation(request: Request) -> ValidationService:
    service: ValidationService = request.app.state.validation
    return service


async def read_upload(request: Request, settings: Settings) -> Upload:
    limit = int(settings.max_upload_mb * 1024 * 1024)
    declared = request.headers.get("content-length")
    if declared and declared.isdigit() and int(declared) > limit + 64 * 1024:
        raise PayloadTooLargeError(f"The upload is larger than {settings.max_upload_mb} MB.")

    media = request.headers.get("content-type", "").split(";")[0].strip().lower()
    if media == "multipart/form-data":
        form = await request.form(max_files=1, max_fields=5)
        upload = form.get("file")
        if not isinstance(upload, UploadFile):
            raise UnsupportedMediaTypeError("Send the document as a form field named 'file'.")
        data = await upload.read(limit + 1)
        filename, content_type = upload.filename, upload.content_type
    elif media == "application/json":
        try:
            body = DocumentIn.model_validate_json(await request.body())
        except ValidationError as exc:
            raise InvalidBodyError(
                "The JSON body must be {content, content_type}: " + str(exc.errors()[0]["msg"])
            ) from exc
        data, filename, content_type = body.content.encode("utf-8"), None, body.content_type
    else:
        raise UnsupportedMediaTypeError(
            "Send multipart/form-data with a 'file' field, or application/json."
        )
    if len(data) > limit:
        raise PayloadTooLargeError(f"The upload is larger than {settings.max_upload_mb} MB.")
    return Upload(data=data, filename=filename, content_type=content_type)


def _policy_out(row: PolicyRow) -> PolicyOut:
    policy = StructuredPolicy.model_validate(row.structured)
    schedule = policy.schedule
    return PolicyOut(
        id=row.id,
        policy_number=row.policy_number,
        content_hash=row.content_hash,
        summary=PolicySummary(
            coverage_articles=[c.article for c in policy.of_kind(ClauseKind.COVERAGE) if c.article],
            exclusion_articles=[
                c.article for c in policy.of_kind(ClauseKind.EXCLUSION) if c.article
            ],
            deductible=MoneyOut(**schedule.deductible.model_dump())
            if schedule.deductible
            else None,
            period={"start": schedule.period_start, "end": schedule.period_end},
        ),
        warnings=list(row.warnings),
        created_at=row.created_at,
    )


def _claim_out(row: ClaimRow, policies: Sequence[PolicyRow]) -> ClaimOut:
    facts = ClaimFacts.model_validate(row.facts)
    return ClaimOut(
        id=row.id,
        claim_number=row.claim_number,
        policy_number=row.policy_number,
        matching_policies=[
            PolicyRef(id=p.id, policy_number=p.policy_number, created_at=p.created_at)
            for p in policies
        ],
        content_hash=row.content_hash,
        summary=ClaimSummary(fact_count=len(facts.facts), damage_items=len(facts.damage_items)),
        warnings=list(row.warnings),
        created_at=row.created_at,
    )


def _validation_ref(row: ValidationRow) -> ValidationRef:
    return ValidationRef(
        id=row.id,
        claim_id=row.claim_id,
        policy_id=row.policy_id,
        decision=row.decision,
        requires_human_review=row.requires_review,
        created_at=row.created_at,
    )


async def _matching_policies(db: Database, policy_number: str | None) -> Sequence[PolicyRow]:
    if not policy_number:
        return []
    async with db.session() as session:
        return await PolicyRepository(session).by_number(policy_number)


@router.post(
    "/policies",
    status_code=status.HTTP_201_CREATED,
    response_model=PolicyOut,
    responses={200: {"model": PolicyOut, "description": "Already stored"}, **_ERRORS},
    openapi_extra=_DOCUMENT_BODY,
    tags=["policies"],
)
async def ingest_policy(
    request: Request,
    response: Response,
    settings: Annotated[Settings, Depends(_settings)],
    service: Annotated[IngestionService, Depends(_ingestion)],
) -> PolicyOut:
    row, created = await service.ingest_policy(await read_upload(request, settings))
    if not created:
        response.status_code = status.HTTP_200_OK
    return _policy_out(row)


@router.get("/policies/{policy_id}", response_model=PolicyDetailOut, tags=["policies"])
async def get_policy(policy_id: PolicyId, db: Annotated[Database, Depends(_db)]) -> PolicyDetailOut:
    async with db.session() as session:
        row = await PolicyRepository(session).get(policy_id)
        if row is None:
            raise NotFoundError("policy", policy_id)
        claims = (
            await ClaimRepository(session).by_policy_number(row.policy_number)
            if row.policy_number
            else []
        )
        validations = await ValidationRepository(session).for_policy(policy_id)
    return PolicyDetailOut(
        **dict(_policy_out(row)),
        claims=[
            ClaimRef(id=c.id, claim_number=c.claim_number, created_at=c.created_at) for c in claims
        ],
        validations=[_validation_ref(v) for v in validations],
        structured=row.structured,
    )


@router.post(
    "/claims",
    status_code=status.HTTP_201_CREATED,
    response_model=ClaimOut,
    responses={200: {"model": ClaimOut, "description": "Already stored"}, **_ERRORS},
    openapi_extra=_DOCUMENT_BODY,
    tags=["claims"],
)
async def ingest_claim(
    request: Request,
    response: Response,
    settings: Annotated[Settings, Depends(_settings)],
    service: Annotated[IngestionService, Depends(_ingestion)],
    db: Annotated[Database, Depends(_db)],
) -> ClaimOut:
    row, created = await service.ingest_claim(await read_upload(request, settings))
    if not created:
        response.status_code = status.HTTP_200_OK
    return _claim_out(row, await _matching_policies(db, row.policy_number))


@router.get("/claims/{claim_id}", response_model=ClaimDetailOut, tags=["claims"])
async def get_claim(claim_id: ClaimId, db: Annotated[Database, Depends(_db)]) -> ClaimDetailOut:
    async with db.session() as session:
        row = await ClaimRepository(session).get(claim_id)
        if row is None:
            raise NotFoundError("claim", claim_id)
        validations = await ValidationRepository(session).for_claim(claim_id)
    policies = await _matching_policies(db, row.policy_number)
    return ClaimDetailOut(
        **dict(_claim_out(row, policies)),
        validations=[_validation_ref(v) for v in validations],
        facts=row.facts,
    )


@router.post("/validate", response_model=ValidationOut, responses=_ERRORS, tags=["validation"])
async def validate(
    body: ValidateIn, service: Annotated[ValidationService, Depends(_validation)]
) -> ValidationOut:
    outcome = await service.validate(body.claim_id, body.policy_id)
    decision = outcome.decision.model_dump(exclude={"rule_trace"})
    return ValidationOut(
        **decision,
        metadata=ValidationMetadataOut(**outcome.metadata.__dict__),
    )


@router.get(
    "/validations/{validation_id}",
    response_model=ValidationOut,
    responses=_ERRORS,
    tags=["validation"],
)
async def get_validation(
    validation_id: ValidationId, db: Annotated[Database, Depends(_db)]
) -> ValidationOut:
    async with db.session() as session:
        row = await ValidationRepository(session).get(validation_id)
    if row is None:
        raise NotFoundError("validation", validation_id)
    decision = Decision.model_validate(row.response).model_dump(exclude={"rule_trace"})
    return ValidationOut(
        **decision,
        metadata=ValidationMetadataOut(
            validation_id=row.id,
            claim_id=row.claim_id,
            policy_id=row.policy_id,
            model=row.model,
            challenger_model=row.challenger_model,
            prompt_version=row.prompt_version,
            engine_version=row.engine_version,
            rule_trace=list(row.rule_trace),
            latency_ms=row.latency_ms,
            created_at=row.created_at,
        ),
    )


@router.get("/health", tags=["operations"])
async def health() -> dict[str, str]:
    return {"status": "ok"}


@router.get("/ready", tags=["operations"])
async def ready(db: Annotated[Database, Depends(_db)]) -> dict[str, str]:
    async with db.session() as session:
        await session.execute(text("SELECT 1"))
    return {"status": "ready"}
