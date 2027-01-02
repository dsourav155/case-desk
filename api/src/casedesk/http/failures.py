"""Turns any exception into an error that a caller may see."""

import psycopg
from fastapi.exceptions import RequestValidationError
from starlette.exceptions import HTTPException
from starlette.requests import ClientDisconnect

from casedesk.core.errors import AppError, Detail
from casedesk.intake.extract import FileRefused
from casedesk.llm.client import BudgetExceeded, ModelBusy, ModelError

MAX_DETAILS = 10


def _details(error: RequestValidationError) -> list[Detail]:
    """Where the mistakes are. The values sent are left out."""
    return [
        Detail(field=".".join(map(str, mistake["loc"]))[:100], message=mistake["msg"])
        for mistake in error.errors()[:MAX_DETAILS]
    ]


def as_app_error(error: Exception) -> AppError:
    match error:
        case AppError():
            return error
        case FileRefused():
            return AppError(error.code, error.message)
        case BudgetExceeded():
            return AppError("BUDGET_EXCEEDED", retry_after=error.seconds)
        case ModelBusy():
            return AppError("MODEL_BUSY")
        case ModelError():
            return AppError("MODEL_ERROR")
        case psycopg.OperationalError():  # includes waiting too long for a connection
            return AppError("UNAVAILABLE")
        case RequestValidationError():
            return AppError("VALIDATION_ERROR", details=_details(error))
        case ClientDisconnect():  # nobody is left to read this, but it isn't our failure
            return AppError("VALIDATION_ERROR")
        case HTTPException(status_code=413):
            return AppError("PAYLOAD_TOO_LARGE")
        case HTTPException(status_code=404 | 405):
            return AppError("NOT_FOUND")
        case HTTPException() if error.status_code < 500:
            return AppError("VALIDATION_ERROR")
    return AppError("INTERNAL_ERROR")
