from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

import structlog
from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from claim_validator.api import problems
from claim_validator.api.routes import router
from claim_validator.config import Settings
from claim_validator.persistence.db import Database
from claim_validator.reasoning.llm_client import LiteLLMClient, LLMClient
from claim_validator.services.ingestion_service import IngestionService
from claim_validator.services.validation_service import ValidationService

log = structlog.get_logger()

WEB_DIR = Path(__file__).parent / "web"


def create_app(
    settings: Settings | None = None,
    llm: LLMClient | None = None,
    db: Database | None = None,
) -> FastAPI:
    settings = settings or Settings()
    llm = llm or LiteLLMClient(fallbacks=settings.fallback_models)
    database = db or Database(settings.database_url)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        log.info("startup", model=settings.llm_model, challenger_mode=settings.challenger_mode)
        yield
        await database.dispose()

    app = FastAPI(
        title="Claim Coverage Validator",
        version="1.0.0",
        description="Decides whether a claim is covered by a policy and returns a cited, "
        "structured decision. UNCERTAIN is a valid outcome, not an error.",
        lifespan=lifespan,
    )
    app.state.settings = settings
    app.state.db = database
    app.state.ingestion = IngestionService(database, llm, settings)
    app.state.validation = ValidationService(database, llm, settings)
    problems.install(app)
    app.include_router(router)
    app.mount("/", StaticFiles(directory=WEB_DIR, html=True), name="web")
    return app


def app() -> FastAPI:
    """Factory for `uvicorn --factory claim_validator.main:app`."""
    return create_app()
