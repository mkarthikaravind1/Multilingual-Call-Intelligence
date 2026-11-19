"""How the bridge service (telephony-bridge/) signs its requests:

    hex(HMAC-SHA256(secret, "<unix seconds>.<url path>.<sorted, url-encoded form>"))

The same formula is in telephony-bridge/bridge/backend.py. The timestamp keeps
a captured request from being replayed later.
"""

import hashlib
import hmac
import time
from collections.abc import Callable, Mapping
from urllib.parse import urlencode, urlsplit

SIGNATURE_HEADER = "X-Bridge-Signature"
TIMESTAMP_HEADER = "X-Bridge-Timestamp"
MAX_AGE_SECONDS = 300


def signed_message(timestamp: str, path: str, params: Mapping[str, str]) -> str:
    return f"{timestamp}.{path}.{urlencode(sorted(params.items()))}"


def compute_signature(
    secret: str, timestamp: str, path: str, params: Mapping[str, str]
) -> str:
    message = signed_message(timestamp, path, params)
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
    if not signature or not timestamp:
        return False
    try:
        sent_at = int(timestamp)
    except ValueError:
        return False
    if abs(clock() - sent_at) > MAX_AGE_SECONDS:
        return False
    expected = compute_signature(secret, timestamp, urlsplit(url).path, params)
    return hmac.compare_digest(expected.encode(), signature.encode())
