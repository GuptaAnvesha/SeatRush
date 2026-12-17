"""HMAC-signed admission tokens.

A token is `<payload>.<signature>`, both base64url. The payload is JSON with
the user id, the event id and an expiry. The signature is HMAC-SHA256 over the
payload bytes with a secret only the servers know.

Verification needs no lookup, so any replica can check a token issued by any
other. Without the secret a client cannot produce a valid signature, and
changing any byte of the payload invalidates the one it has.
"""

import base64
import hashlib
import hmac
import json
import time

from app.config import settings


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def _unb64(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def _sign(payload: bytes) -> bytes:
    return hmac.new(settings.admission_secret.encode(), payload, hashlib.sha256).digest()


def issue_token(user_id: str, event_id: int, ttl_seconds: int | None = None) -> str:
    ttl = settings.admission_token_ttl_seconds if ttl_seconds is None else ttl_seconds
    payload = json.dumps(
        {"u": user_id, "e": event_id, "exp": int(time.time()) + ttl}, separators=(",", ":")
    ).encode()
    return f"{_b64(payload)}.{_b64(_sign(payload))}"


def verify_token(token: str | None, user_id: str, event_id: int) -> bool:
    if not token or token.count(".") != 1:
        return False
    try:
        payload_part, signature_part = token.split(".")
        payload = _unb64(payload_part)
        signature = _unb64(signature_part)
        # compare_digest takes the same time wherever the first difference is,
        # so response timing does not leak how much of a forgery was right.
        if not hmac.compare_digest(signature, _sign(payload)):
            return False
        claims = json.loads(payload)
    except (ValueError, TypeError):
        return False
    return (
        claims.get("u") == user_id
        and claims.get("e") == event_id
        and isinstance(claims.get("exp"), int)
        and claims["exp"] > time.time()
    )
