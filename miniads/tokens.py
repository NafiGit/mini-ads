"""Signed tokens for click and view URLs.

A click URL carries the impression id. If anyone could edit it, they could
charge a rival's campaign or claim clicks that never happened. So the payload
is signed with HMAC SHA256 and any change breaks the signature.
"""

import base64
import hashlib
import hmac
import json
import os

DEV_SECRET = "dev-only-insecure-secret-change-me"


def secret():
    """HMAC key from MINIADS_SECRET. The fallback is for local dev only."""
    return os.environ.get("MINIADS_SECRET", DEV_SECRET).encode()


def _b64(data):
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def _unb64(text):
    pad = "=" * (-len(text) % 4)
    return base64.urlsafe_b64decode(text + pad)


def sign(payload, key=None):
    body = _b64(json.dumps(payload, separators=(",", ":"), sort_keys=True).encode())
    sig = hmac.new(key or secret(), body.encode(), hashlib.sha256).digest()
    return body + "." + _b64(sig)


def verify(token, key=None):
    """Return the payload if the signature is valid, else None."""
    try:
        body, sig = token.split(".", 1)
        want = _b64(hmac.new(key or secret(), body.encode(), hashlib.sha256).digest())
        if not hmac.compare_digest(sig, want):
            return None
        return json.loads(_unb64(body))
    except (ValueError, AttributeError):
        return None
