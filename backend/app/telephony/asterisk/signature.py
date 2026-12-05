"""How the bridge service (telephony-bridge/) and this backend sign what
they send each other.

The bridge's requests to the backend (validate_signature):

    hex(HMAC-SHA256(secret, "<unix seconds>.<nonce>.<url path>.<sorted, url-encoded form>"))

with the nonce, new on every request, in NONCE_HEADER. The timestamp limits
how long a captured request is accepted; the nonce, remembered by the
backend for that long (see AsteriskTelephonyProvider.replay_key), stops it
being sent again within that time.

The backend's commands to the bridge (compute_signature) leave the nonce
out: the bridge remembers their signatures instead.

The same formulas are in telephony-bridge/bridge/backend.py.
"""

import hashlib
import hmac
import time
from collections.abc import Callable, Mapping
from urllib.parse import urlencode, urlsplit

SIGNATURE_HEADER = "X-Bridge-Signature"
TIMESTAMP_HEADER = "X-Bridge-Timestamp"
NONCE_HEADER = "X-Bridge-Nonce"
MAX_AGE_SECONDS = 300
_MAX_NONCE_LENGTH = 128


def signed_message(timestamp: str, path: str, params: Mapping[str, str]) -> str:
    return f"{timestamp}.{path}.{urlencode(sorted(params.items()))}"


def compute_signature(
    secret: str, timestamp: str, path: str, params: Mapping[str, str]
) -> str:
    message = signed_message(timestamp, path, params)
    return hmac.new(secret.encode(), message.encode(), hashlib.sha256).hexdigest()


def compute_request_signature(
    secret: str, timestamp: str, nonce: str, path: str, params: Mapping[str, str]
) -> str:
    message = f"{timestamp}.{nonce}.{path}.{urlencode(sorted(params.items()))}"
    return hmac.new(secret.encode(), message.encode(), hashlib.sha256).hexdigest()


def validate_signature(
    secret: str,
    headers: Mapping[str, str],
    url: str,
    params: Mapping[str, str],
    clock: Callable[[], float] = time.time,
) -> bool:
    signature = headers.get(SIGNATURE_HEADER)
    timestamp = headers.get(TIMESTAMP_HEADER)
    nonce = headers.get(NONCE_HEADER)
    if not signature or not timestamp or not nonce or len(nonce) > _MAX_NONCE_LENGTH:
        return False
    try:
        sent_at = int(timestamp)
    except ValueError:
        return False
    if abs(clock() - sent_at) > MAX_AGE_SECONDS:
        return False
    expected = compute_request_signature(
        secret, timestamp, nonce, urlsplit(url).path, params
    )
    return hmac.compare_digest(expected.encode(), signature.encode())
