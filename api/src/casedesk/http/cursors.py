"""Marks the place in a list, newest first, where the next part starts."""

from datetime import datetime

from casedesk.core.errors import AppError, Detail
from casedesk.core.ids import is_id


def make_cursor(time: datetime, id: str) -> str:
    return f"{time.isoformat()}_{id}"


def read_cursor(cursor: str) -> tuple[datetime, str]:
    time, _, id = cursor.partition("_")
    try:
        when = datetime.fromisoformat(time)
    except ValueError:
        when = None
    if when is None or when.tzinfo is None or not is_id(id):
        message = "must be a next_cursor from an earlier reply"
        raise AppError("VALIDATION_ERROR", details=[Detail(field="query.cursor", message=message)])
    return when, id
