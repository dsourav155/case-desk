"""What handlers can ask for about the request itself."""

from ipaddress import IPv6Address, IPv6Network, ip_address
from typing import Annotated

from fastapi import Depends, Request


def _request_id(request: Request) -> str:
    id: str = request.state.request_id
    return id


type RequestId = Annotated[str, Depends(_request_id)]


def address_of(request: Request) -> str:
    """Where the request came from, to count questions. It is never saved or logged.

    Render's network sets this header and refuses requests that bring their own (tested there).
    `X-Forwarded-For` is no use: what the sender wrote comes first in it. Without a usable address
    everyone gets the same answer, so a limit becomes stricter and doesn't disappear.
    """
    try:
        address = ip_address(request.headers.get("cf-connecting-ip", ""))
    except ValueError:
        return "unknown"
    if isinstance(address, IPv6Address):  # one line has at least 2^64 of them
        return str(IPv6Network((address, 64), strict=False))
    return str(address)
