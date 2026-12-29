"""What handlers can ask for about the request itself."""

from typing import Annotated

from fastapi import Depends, Request


def _request_id(request: Request) -> str:
    id: str = request.state.request_id
    return id


type RequestId = Annotated[str, Depends(_request_id)]
