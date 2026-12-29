"""The one shape of every JSON response: {ok, data, error, request_id}."""

from pydantic import BaseModel

from casedesk.core.errors import AppError, Code, Detail


class ErrorBody(BaseModel):
    code: Code
    message: str
    details: list[Detail] | None = None


class Envelope[T](BaseModel):
    ok: bool
    data: T | None
    error: ErrorBody | None
    request_id: str


def success[T](data: T, request_id: str) -> Envelope[T]:
    return Envelope(ok=True, data=data, error=None, request_id=request_id)


def failure(error: AppError, request_id: str) -> Envelope[None]:
    body = ErrorBody(code=error.code, message=error.message, details=error.details)
    return Envelope(ok=False, data=None, error=body, request_id=request_id)
