"""JSON logs that can only contain the fields listed here.

Log with a fixed event name and `extra`: log.info("request", extra={"status": 200}).
Free text, other fields and exception messages may hold private content, so they are left out.
"""

import json
import logging
import re
from datetime import UTC, datetime
from pathlib import PurePath
from typing import TextIO

FIELDS = (
    "request_id",
    "method",
    "route",
    "status",
    "code",
    "user_id",
    "workspace_id",
    "duration_ms",
    "result",
    "step",
    "tool",
    "result_bytes",
    "sentences",
    "repeated",
    "rejected",
    "cached",
    "embed_ms",
    "search_ms",
    "first_sentence_ms",
    "total_ms",
)
_EVENT = re.compile(r"[a-z][a-z_]{0,39}")


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        line: dict[str, object] = {
            "time": datetime.fromtimestamp(record.created, UTC).isoformat().replace("+00:00", "Z"),
            "level": record.levelname.lower(),
            "logger": record.name,
        }
        # Only our own code follows the event-name rule, so a library's message is never shown.
        ours = record.name.split(".")[0] == "casedesk"
        if ours and isinstance(record.msg, str) and _EVENT.fullmatch(record.msg):
            line["event"] = record.msg
        else:
            line["event"] = "unnamed"
            line["at"] = f"{record.filename}:{record.lineno}"
        for field in FIELDS:
            value = getattr(record, field, None)
            if isinstance(value, str | int | float):
                line[field] = value
        if record.exc_info and record.exc_info[0]:
            line["error"] = record.exc_info[0].__name__
            trace = record.exc_info[2]
            while trace and trace.tb_next:
                trace = trace.tb_next
            if trace:
                file = PurePath(trace.tb_frame.f_code.co_filename).name
                line["error_at"] = f"{file}:{trace.tb_lineno}"
        return json.dumps(line)


def setup_logging(level: str, stream: TextIO) -> None:
    handler = logging.StreamHandler(stream)
    handler.setFormatter(JsonFormatter())
    logging.basicConfig(level=level.upper(), handlers=[handler], force=True)
