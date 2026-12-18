"""RFC 9457 problem+json responses for every error the API returns."""

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from claim_validator.domain.prechecks import PolicyMismatchError
from claim_validator.ingestion.errors import (
    DocumentTooLargeError,
    SegmentationError,
    WrongDocumentTypeError,
)
from claim_validator.ingestion.parsers import UnreadableDocumentError, UnsupportedDocumentError
from claim_validator.reasoning.llm_client import LLMError
from claim_validator.services.errors import NotFoundError

PROBLEM_JSON = "application/problem+json"


class PayloadTooLargeError(Exception):
    pass


class UnsupportedMediaTypeError(Exception):
    pass


class InvalidBodyError(Exception):
    pass


def problem(
    request: Request,
    status: int,
    title: str,
    detail: str,
    headers: dict[str, str] | None = None,
) -> JSONResponse:
    slug = title.lower().replace(" ", "-")
    return JSONResponse(
        status_code=status,
        media_type=PROBLEM_JSON,
        headers=headers,
        content={
            "type": f"https://claim-validator/problems/{slug}",
            "title": title,
            "status": status,
            "detail": detail,
            "instance": request.url.path,
        },
    )


_MAPPING: list[tuple[type[Exception], int, str]] = [
    (NotFoundError, 404, "Not found"),
    (PolicyMismatchError, 409, "Policy mismatch"),
    (PayloadTooLargeError, 413, "Payload too large"),
    (DocumentTooLargeError, 413, "Document too large"),
    (UnsupportedMediaTypeError, 415, "Unsupported media type"),
    (UnsupportedDocumentError, 415, "Unsupported document type"),
    (InvalidBodyError, 422, "Invalid request"),
    (UnreadableDocumentError, 422, "Unreadable document"),
    (WrongDocumentTypeError, 422, "Wrong document type"),
    (SegmentationError, 422, "No clauses found"),
]


def install(app: FastAPI) -> None:
    for exc_type, status, title in _MAPPING:

        async def handler(
            request: Request, exc: Exception, status: int = status, title: str = title
        ) -> JSONResponse:
            return problem(request, status, title, str(exc))

        app.add_exception_handler(exc_type, handler)

    async def llm_unavailable(request: Request, exc: Exception) -> JSONResponse:
        return problem(
            request,
            503,
            "LLM unavailable",
            f"The decision could not be produced: {exc}. No decision was stored.",
            headers={"Retry-After": "30"},
        )

    async def invalid_request(request: Request, exc: Exception) -> JSONResponse:
        errors = exc.errors() if isinstance(exc, RequestValidationError) else []
        detail = "; ".join(
            f"{'.'.join(str(p) for p in e.get('loc', ()))}: {e.get('msg')}" for e in errors
        )
        return problem(request, 422, "Invalid request", detail or str(exc))

    app.add_exception_handler(LLMError, llm_unavailable)
    app.add_exception_handler(RequestValidationError, invalid_request)
