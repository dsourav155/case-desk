"""Every error a caller can get: its code, its HTTP status and what it says."""

from typing import Literal

from pydantic import BaseModel

type Code = Literal[
    "VALIDATION_ERROR",
    "UNAUTHENTICATED",
    "FORBIDDEN",
    "NOT_FOUND",
    "CONFLICT",
    "PAYLOAD_TOO_LARGE",
    "UNSUPPORTED_FILE",
    "ENCRYPTED_FILE",
    "DAMAGED_FILE",
    "NO_TEXT",
    "TOO_MANY_PAGES",
    "RATE_LIMITED",
    "BUDGET_EXCEEDED",
    "MODEL_ERROR",
    "MODEL_BUSY",
    "UNAVAILABLE",
    "INTERNAL_ERROR",
]

STATUS: dict[Code, int] = {
    "VALIDATION_ERROR": 422,
    "UNAUTHENTICATED": 401,
    "FORBIDDEN": 403,
    "NOT_FOUND": 404,
    "CONFLICT": 409,
    "PAYLOAD_TOO_LARGE": 413,
    "UNSUPPORTED_FILE": 415,
    "ENCRYPTED_FILE": 422,
    "DAMAGED_FILE": 422,
    "NO_TEXT": 422,
    "TOO_MANY_PAGES": 422,
    "RATE_LIMITED": 429,
    "BUDGET_EXCEEDED": 429,
    "MODEL_ERROR": 502,
    "MODEL_BUSY": 503,
    "UNAVAILABLE": 503,
    "INTERNAL_ERROR": 500,
}

MESSAGES: dict[Code, str] = {
    "VALIDATION_ERROR": "The request is not valid.",
    "UNAUTHENTICATED": "Sign in to continue.",
    "FORBIDDEN": "You are not allowed to do this.",
    "NOT_FOUND": "There is nothing here, or you can't see it.",
    "CONFLICT": "This can't be done in the current state.",
    "PAYLOAD_TOO_LARGE": "This is too large.",
    "UNSUPPORTED_FILE": "This kind of file is not supported.",
    "ENCRYPTED_FILE": "This file is protected by a password.",
    "DAMAGED_FILE": "This file is damaged and can't be read.",
    "NO_TEXT": "This file has no text that can be read. It may be a scan.",
    "TOO_MANY_PAGES": "This file has too many pages.",
    "RATE_LIMITED": "Too many requests. Try again later.",
    "BUDGET_EXCEEDED": "Today's free allowance is used up. Try again tomorrow.",
    "MODEL_ERROR": "The AI model failed. Try again.",
    "MODEL_BUSY": "The AI model is busy. Try again later.",
    "UNAVAILABLE": "The service is not available right now. Try again shortly.",
    "INTERNAL_ERROR": "Something went wrong on our side.",
}


class Detail(BaseModel):
    field: str
    message: str


class AppError(Exception):
    """Ends a request with this error. The message is shown to the caller, so no private text."""

    def __init__(
        self,
        code: Code,
        message: str | None = None,
        *,
        details: list[Detail] | None = None,
        retry_after: int | None = None,
    ) -> None:
        super().__init__(code)
        self.code = code
        self.message = message or MESSAGES[code]
        self.details = details
        self.retry_after = retry_after
