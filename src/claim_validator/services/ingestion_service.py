from dataclasses import dataclass

from claim_validator.config import Settings
from claim_validator.ingestion.claim_extractor import EXTRACT_PROMPT, extract_claim
from claim_validator.ingestion.errors import DocumentTooLargeError
from claim_validator.ingestion.normalize import content_hash, normalize
from claim_validator.ingestion.parsers import UnreadableDocumentError, extract_text
from claim_validator.ingestion.policy_structurer import STRUCTURER_VERSION, structure_policy
from claim_validator.ingestion.pseudonymize import pseudonymize
from claim_validator.persistence.db import Database
from claim_validator.persistence.orm import ClaimRow, PolicyRow
from claim_validator.persistence.repositories import (
    ClaimRepository,
    LLMCallRepository,
    PolicyRepository,
)
from claim_validator.reasoning.llm_client import LLMClient


@dataclass(frozen=True)
class Upload:
    data: bytes
    filename: str | None
    content_type: str | None


@dataclass(frozen=True)
class Prepared:
    text: str
    content_hash: str
    source_type: str


class IngestionService:
    def __init__(self, db: Database, llm: LLMClient, settings: Settings) -> None:
        self.db = db
        self.llm = llm
        self.settings = settings

    def _prepare(self, upload: Upload) -> Prepared:
        raw, source_type = extract_text(upload.data, upload.filename, upload.content_type)
        text = normalize(raw)
        if not text:
            raise UnreadableDocumentError("The document is empty.")
        if len(text) > self.settings.max_document_chars:
            raise DocumentTooLargeError(
                f"The document has {len(text)} characters; the limit is "
                f"{self.settings.max_document_chars}."
            )
        return Prepared(text, content_hash(text), source_type)

    async def ingest_policy(self, upload: Upload) -> tuple[PolicyRow, bool]:
        doc = self._prepare(upload)
        async with self.db.session() as session:
            existing = await PolicyRepository(session).by_hash(doc.content_hash, STRUCTURER_VERSION)
            if existing is not None:
                return existing, False

        result = await structure_policy(
            self.llm,
            self.settings.llm_model,
            doc.text,
            pseudonymize(doc.text),
            self.settings.llm_timeout_s,
        )
        async with self.db.session() as session:
            repo = PolicyRepository(session)
            existing = await repo.by_hash(doc.content_hash, STRUCTURER_VERSION)
            if existing is not None:
                return existing, False
            row = await repo.add(
                PolicyRow(
                    policy_number=result.policy.schedule.policy_number,
                    content_hash=doc.content_hash,
                    normalized_text=doc.text,
                    structured=result.policy.model_dump(mode="json"),
                    warnings=result.warnings,
                    source_type=doc.source_type,
                    extraction_model=result.calls[-1].model,
                    prompt_version=STRUCTURER_VERSION,
                )
            )
            await LLMCallRepository(session).record("policy", row.id, result.calls)
            return row, True

    async def ingest_claim(self, upload: Upload) -> tuple[ClaimRow, bool]:
        doc = self._prepare(upload)
        async with self.db.session() as session:
            existing = await ClaimRepository(session).by_hash(doc.content_hash)
            if existing is not None:
                return existing, False

        result = await extract_claim(
            self.llm,
            self.settings.llm_model,
            doc.text,
            pseudonymize(doc.text),
            self.settings.llm_timeout_s,
        )
        claim_number = result.facts.first_value("claim.number")
        policy_number = result.facts.first_value("claim.policy_number")
        async with self.db.session() as session:
            repo = ClaimRepository(session)
            existing = await repo.by_hash(doc.content_hash)
            if existing is not None:
                return existing, False
            row = await repo.add(
                ClaimRow(
                    claim_number=str(claim_number) if claim_number is not None else None,
                    policy_number=str(policy_number) if policy_number is not None else None,
                    content_hash=doc.content_hash,
                    normalized_text=doc.text,
                    facts=result.facts.model_dump(mode="json"),
                    warnings=result.warnings,
                    source_type=doc.source_type,
                    extraction_model=result.calls[-1].model,
                    prompt_version=EXTRACT_PROMPT,
                )
            )
            await LLMCallRepository(session).record("claim", row.id, result.calls)
            return row, True
