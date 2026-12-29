"""Stands in for the web app's sign-in: signs tokens and publishes the public key.

For tests, and for trying the API by hand. It signs in anyone as anyone, so it only
listens on this computer. Run `make tokens`, then: curl 'localhost:3000/token?user=ann'
"""

import json
import sys
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import parse_qs, urlsplit

import jwt
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from jwt.algorithms import OKPAlgorithm

ORIGIN = "http://localhost:3000"
AUDIENCE = "case-desk-api"


class Signer:
    def __init__(self, kid: str = "key-1") -> None:
        self.kid = kid
        self.private = Ed25519PrivateKey.generate()

    def public(self) -> dict[str, Any]:
        """As the web app publishes it: without "alg" or "use"."""
        key = OKPAlgorithm.to_jwk(self.private.public_key(), as_dict=True)
        return {"kty": key["kty"], "crv": key["crv"], "x": key["x"], "kid": self.kid}

    def token(
        self, user: str = "ann", *, visitor: bool = False, kid: str | None = None, **changes: object
    ) -> str:
        """Changes replace claims; None leaves one out."""
        now = int(time.time())
        claims = {
            "sub": user,
            "anon": visitor,
            "iss": ORIGIN,
            "aud": AUDIENCE,
            "iat": now,
            "exp": now + 300,
        } | changes
        return jwt.encode(
            {name: value for name, value in claims.items() if value is not None},
            self.private,
            algorithm="EdDSA",
            headers={"kid": kid or self.kid},
        )


def serve(signer: Signer, port: int) -> ThreadingHTTPServer:
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            url = urlsplit(self.path)
            if url.path == "/api/auth/jwks":
                body = json.dumps({"keys": [signer.public()]})
            elif url.path == "/token":
                query = parse_qs(url.query)
                body = signer.token(query.get("user", ["ann"])[0], visitor="visitor" in query)
            else:
                self.send_error(404)
                return
            self.send_response(200)
            self.end_headers()
            self.wfile.write(body.encode())

        def log_message(self, format: str, *args: object) -> None:
            pass

    return ThreadingHTTPServer(("127.0.0.1", port), Handler)


if __name__ == "__main__":
    print(__doc__, file=sys.stderr)
    serve(Signer(), 3000).serve_forever()
