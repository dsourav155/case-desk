"""The one shape of every JSON response: {ok, data, error, request_id}."""

from typing import Literal

from pydantic import BaseModel

from casedesk.core.errors import AppError, Code, Detail


class ErrorBody(BaseModel):
    code: Code
    message: str
    details: list[Detail] | None = None


class Envelope[T](BaseModel):
    ok: Literal[True]
    data: T
    error: None
    request_id: str


class Failure(BaseModel):
    ok: Literal[False]
    data: None
    error: ErrorBody
    request_id: str


def success[T](data: T, request_id: str) -> Envelope[T]:
    return Envelope(ok=True, data=data, error=None, request_id=request_id)


def failure(error: AppError, request_id: str) -> Failure:
    body = ErrorBody(code=error.code, message=error.message, details=error.details)
    return Failure(ok=False, data=None, error=body, request_id=request_id)
