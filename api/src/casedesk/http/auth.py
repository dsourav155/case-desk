"""Who is asking. The web app signs a short-lived token; this checks it with the public key."""

import asyncio
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Annotated, Any

import httpx2
import jwt
from fastapi import Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, Field, StrictBool, StringConstraints, ValidationError

from casedesk.core.errors import AppError
from casedesk.http.limits import RateLimit

AUDIENCE = "case-desk-api"
MAX_TOKEN = 4096
CLOCK_DIFFERENCE = 10  # seconds the web app's clock may be off
KEYS_LAST = 3600  # seconds until a removed key stops working, if nobody asks for a new one
PAUSE = 60  # between fetches, so made-up key ids can't cause a flood of them
PAUSE_AFTER_FAILURE = 5


@dataclass(frozen=True)
class User:
    id: str
    is_visitor: bool


class _Claims(BaseModel):
    sub: Annotated[str, StringConstraints(strict=True, max_length=200, pattern=r"\S")]
    anon: StrictBool


class _KeyPage(BaseModel):
    keys: Annotated[list[Any], Field(min_length=1)]


def _read_keys(page: _KeyPage) -> dict[str, jwt.PyJWK]:
    """Keys of the one kind we use, by id. Others are skipped."""
    keys = {}
    for key in page.keys:
        match key:
            case {"kty": "OKP", "crv": "Ed25519", "kid": str(kid)}:
                try:
                    keys[kid] = jwt.PyJWK(key, "EdDSA")
                except jwt.PyJWTError:
                    continue
    return keys


class TokenChecker:
    def __init__(
        self,
        client: httpx2.AsyncClient,
        keys_url: str,
        issuer: str,
        *,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._client = client
        self._keys_url = keys_url
        self._issuer = issuer
        self._clock = clock
        self._lock = asyncio.Lock()
        self._keys: dict[str, jwt.PyJWK] = {}
        self._good_until = 0.0
        self._next_fetch = 0.0
        self._failed = False

    async def check(self, token: str) -> User:
        if len(token) > MAX_TOKEN:
            raise AppError("UNAUTHENTICATED")
        try:
            kid = jwt.get_unverified_header(token).get("kid", "")
            claims = jwt.decode(
                token,
                await self._key(kid),
                algorithms=["EdDSA"],  # never the one the token asks for
                issuer=self._issuer,
                audience=AUDIENCE,
                leeway=CLOCK_DIFFERENCE,
                # Without "require", a token that leaves out its times would pass.
                options={"require": ["exp", "iat"], "strict_aud": True},
            )
            user = _Claims.model_validate(claims)
        except (jwt.PyJWTError, ValidationError):
            raise AppError("UNAUTHENTICATED") from None
        return User(user.sub, user.anon)

    async def _key(self, kid: str) -> jwt.PyJWK:
        if not self._has(kid):
            async with self._lock:
                # Checked after the wait, because another request may just have fetched them.
                if self._clock() >= self._next_fetch:
                    await self._fetch()
        if kid in self._keys:  # perhaps old ones, if the web app is down
            return self._keys[kid]
        raise AppError("UNAVAILABLE" if self._failed else "UNAUTHENTICATED")

    def _has(self, kid: str) -> bool:
        return kid in self._keys and self._clock() < self._good_until

    async def _fetch(self) -> None:
        keys: dict[str, jwt.PyJWK] = {}
        try:
            reply = await self._client.get(self._keys_url)
            if reply.status_code == 200:
                keys = _read_keys(_KeyPage.model_validate_json(reply.content))
        except (httpx2.HTTPError, ValidationError):
            pass
        self._failed = not keys
        now = self._clock()
        self._next_fetch = now + (PAUSE_AFTER_FAILURE if self._failed else PAUSE)
        if keys:
            self._keys = keys
            self._good_until = now + KEYS_LAST


_bearer = HTTPBearer(auto_error=False)


async def _current_user(
    request: Request, header: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)]
) -> User:
    if header is None:
        raise AppError("UNAUTHENTICATED")
    checker: TokenChecker = request.app.state.tokens
    user = await checker.check(header.credentials)
    request.state.user_id = user.id  # for the log
    # Before anything reads the database, so refusals are limited too.
    requests: RateLimit = request.app.state.requests
    if wait := requests.take(user.id):
        raise AppError("RATE_LIMITED", retry_after=wait)
    return user


type CurrentUser = Annotated[User, Depends(_current_user)]
