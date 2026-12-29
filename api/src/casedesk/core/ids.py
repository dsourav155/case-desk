import re
import secrets
import time

ALPHABET = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"  # no I, L, O or U, which are easily misread


def new_id(milliseconds: int | None = None) -> str:
    """A ULID: the time, then 80 random bits. Ids made later sort later."""
    if milliseconds is None:
        milliseconds = time.time_ns() // 1_000_000
    number = milliseconds << 80 | secrets.randbits(80)
    return "".join(ALPHABET[number >> shift & 31] for shift in range(125, -1, -5))


def is_id(text: str) -> bool:
    return re.fullmatch(f"[{ALPHABET}]{{26}}", text) is not None
