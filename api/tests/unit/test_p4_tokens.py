import asyncio
import base64
import hashlib
import hmac
import json
import time
from collections.abc import Callable
from typing import Any

import httpx2
import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric.ed448 import Ed448PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

from casedesk.core.errors import AppError
from casedesk.http.auth import TokenChecker, User
from tests.key_server import ORIGIN, Signer

SIGNER = Signer()


class Web:
    """The web app's key page, and a clock that tests can move."""

    def __init__(self, *signers: Signer) -> None:
        self.page: Any = {"keys": [signer.public() for signer in signers]}
        self.status = 200
        self.down = False
        self.fetched = 0
        self.now = 1000.0

    async def answer(self, request: httpx2.Request) -> httpx2.Response:
        self.fetched += 1
        await asyncio.sleep(0)
        if self.down:
            raise httpx2.ConnectError("no answer")
        return httpx2.Response(self.status, json=self.page)

    def checker(self) -> TokenChecker:
        client = httpx2.AsyncClient(transport=httpx2.MockTransport(self.answer))
        return TokenChecker(client, "http://web/jwks", ORIGIN, clock=lambda: self.now)


async def refused(checker: TokenChecker, token: str) -> str:
    with pytest.raises(AppError) as caught:
        await checker.check(token)
    return caught.value.code


async def test_a_good_token_names_the_user() -> None:
    checker = Web(SIGNER).checker()
    assert await checker.check(SIGNER.token("ann")) == User("ann", is_visitor=False)
    assert await checker.check(SIGNER.token("v1", visitor=True)) == User("v1", is_visitor=True)


async def test_the_user_id_is_never_changed() -> None:
    assert (await Web(SIGNER).checker().check(SIGNER.token(" ann "))).id == " ann "


def part(value: object) -> str:
    return base64.urlsafe_b64encode(json.dumps(value).encode()).rstrip(b"=").decode()


def claims() -> dict[str, Any]:
    decoded: dict[str, Any] = jwt.decode(SIGNER.token(), options={"verify_signature": False})
    return decoded


def signed_with_the_public_key(secret: bytes) -> str:
    text = f"{part({'alg': 'HS256', 'typ': 'JWT', 'kid': SIGNER.kid})}.{part(claims())}"
    mac = hmac.new(secret, text.encode(), hashlib.sha256).digest()
    return f"{text}.{base64.urlsafe_b64encode(mac).rstrip(b'=').decode()}"


def changed_after_signing() -> str:
    head, _, signature = SIGNER.token("ann").split(".")
    return f"{head}.{part(claims() | {'sub': 'bob'})}.{signature}"


def from_now(seconds: int) -> int:
    """Worked out when the test runs. The whole run may take minutes."""
    return int(time.time()) + seconds


PUBLIC = SIGNER.private.public_key()
FORGED: dict[str, Callable[[], str]] = {
    "empty": lambda: "",
    "not a token": lambda: "abc",
    "not ascii": lambda: "é.é.é",
    "header is a list": lambda: f"{part([1])}.{part(claims())}.AAAA",
    "header is deeply nested": lambda: (
        base64.urlsafe_b64encode(b"[" * 3000).decode().rstrip("=") + ".e30.AAAA"
    ),
    "far too long": lambda: SIGNER.token(extra="x" * 5000),
    "expiry is a word": lambda: SIGNER.token(exp="tomorrow"),
    "expiry is a list": lambda: SIGNER.token(exp=[1]),
    "key id is a number": lambda: f"{part({'alg': 'EdDSA', 'kid': 1})}.{part(claims())}.AAAA",
    "expired": lambda: SIGNER.token(iat=from_now(-400), exp=from_now(-100)),
    "from the future": lambda: SIGNER.token(iat=from_now(200), exp=from_now(500)),
    "no expiry": lambda: SIGNER.token(exp=None),
    "no issue time": lambda: SIGNER.token(iat=None),
    "wrong issuer": lambda: SIGNER.token(iss="http://localhost:3001"),
    "no issuer": lambda: SIGNER.token(iss=None),
    "wrong audience": lambda: SIGNER.token(aud="another-api"),
    "one of many audiences": lambda: SIGNER.token(aud=["another-api", "case-desk-api"]),
    "no audience": lambda: SIGNER.token(aud=None),
    "no user": lambda: SIGNER.token(sub=None),
    "blank user": lambda: SIGNER.token(" "),
    "very long user": lambda: SIGNER.token("u" * 201),
    "user is a number": lambda: SIGNER.token(sub=7),
    "doesn't say whether it's a visitor": lambda: SIGNER.token(anon=None),
    "visitor flag is a word": lambda: SIGNER.token(anon="false"),
    "another key under the same id": lambda: Signer().token(),
    "changed after signing": changed_after_signing,
    "signature removed": lambda: SIGNER.token().rpartition(".")[0] + ".",
    "algorithm none": lambda: jwt.encode(
        claims(), "", algorithm="none", headers={"kid": SIGNER.kid}
    ),
    "HMAC with the public key": lambda: signed_with_the_public_key(
        PUBLIC.public_bytes(Encoding.Raw, PublicFormat.Raw)
    ),
    "HMAC with the public key as text": lambda: signed_with_the_public_key(
        PUBLIC.public_bytes(Encoding.PEM, PublicFormat.SubjectPublicKeyInfo)
    ),
    "no key id": lambda: jwt.encode(claims(), SIGNER.private, algorithm="EdDSA"),
}


@pytest.mark.parametrize("name", FORGED)
async def test_forged_tokens_are_refused(name: str) -> None:
    assert await refused(Web(SIGNER).checker(), FORGED[name]()) == "UNAUTHENTICATED"


async def test_clocks_may_differ_a_little() -> None:
    checker = Web(SIGNER).checker()
    now = int(time.time())
    await checker.check(SIGNER.token(iat=now + 5, exp=now + 305))
    await checker.check(SIGNER.token(iat=now - 305, exp=now - 5))


async def test_the_key_is_fetched_once_even_by_many_at_once() -> None:
    web = Web(SIGNER)
    checker = web.checker()
    await asyncio.gather(*(checker.check(SIGNER.token()) for _ in range(20)))
    assert web.fetched == 1


async def test_unknown_key_ids_cause_one_fetch_a_minute() -> None:
    web = Web(SIGNER)
    checker = web.checker()
    await checker.check(SIGNER.token())
    for n in range(20):
        assert await refused(checker, SIGNER.token(kid=f"x{n}")) == "UNAUTHENTICATED"
    assert web.fetched == 1
    web.now += 61
    for n in range(20):
        assert await refused(checker, SIGNER.token(kid=f"x{n}")) == "UNAUTHENTICATED"
    assert web.fetched == 2


async def test_a_new_key_is_picked_up_and_a_removed_one_stops_working() -> None:
    web, new = Web(SIGNER), Signer("key-2")
    checker = web.checker()
    await checker.check(SIGNER.token())
    web.page = {"keys": [new.public()]}
    web.now += 61
    await checker.check(SIGNER.token())  # still known; nobody asked for another key
    assert (await checker.check(new.token())).id == "ann"
    assert await refused(checker, SIGNER.token()) == "UNAUTHENTICATED"


async def test_keys_are_refreshed_every_hour() -> None:
    web = Web(SIGNER)
    checker = web.checker()
    await checker.check(SIGNER.token())
    web.page = {"keys": [Signer("key-2").public()]}
    web.now += 3601
    assert await refused(checker, SIGNER.token()) == "UNAUTHENTICATED"


async def test_known_keys_keep_working_while_the_web_app_is_down() -> None:
    web = Web(SIGNER)
    checker = web.checker()
    await checker.check(SIGNER.token())
    web.down = True
    web.now += 3601
    assert (await checker.check(SIGNER.token())).id == "ann"
    # It may be a new key that can't be seen yet, so the person isn't told to sign in again.
    assert await refused(checker, SIGNER.token(kid="key-2")) == "UNAVAILABLE"


@pytest.mark.parametrize(
    ("status", "page"),
    [
        (500, {"keys": [SIGNER.public()]}),
        (302, {"keys": [SIGNER.public()]}),
        (200, {}),
        (200, []),
        (200, {"keys": []}),
        (200, {"keys": "abc"}),
        (200, {"keys": [None, {"kid": "key-1"}]}),
        (200, {"keys": [SIGNER.public() | {"x": "AAAA"}]}),
    ],
)
async def test_no_usable_keys_means_not_available_and_soon_tried_again(
    status: int, page: object
) -> None:
    web = Web(SIGNER)
    good, web.status, web.page = web.page, status, page
    checker = web.checker()
    for _ in range(5):
        assert await refused(checker, SIGNER.token()) == "UNAVAILABLE"
    assert web.fetched == 1
    web.status, web.page = 200, good
    web.now += 6
    assert (await checker.check(SIGNER.token())).id == "ann"


async def test_only_the_expected_kind_of_key_is_used() -> None:
    x448 = Ed448PrivateKey.generate()
    raw = x448.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw)
    x = base64.urlsafe_b64encode(raw).rstrip(b"=").decode()
    secret = {"kty": "oct", "kid": "shared", "k": "c2VjcmV0" * 8, "alg": "HS256"}
    web = Web(SIGNER)
    web.page["keys"] += [{"kty": "OKP", "crv": "Ed448", "x": x, "kid": "448"}, secret]
    checker = web.checker()
    assert (await checker.check(SIGNER.token())).id == "ann"  # the others don't get in its way
    other = jwt.encode(claims(), x448, algorithm="EdDSA", headers={"kid": "448"})
    assert await refused(checker, other) == "UNAUTHENTICATED"
    shared = jwt.encode(claims(), "secret" * 8, algorithm="HS256", headers={"kid": "shared"})
    assert await refused(checker, shared) == "UNAUTHENTICATED"
