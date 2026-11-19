"""Between the backend's addresses (+919800000001, sip:1002@pbx.example.com)
and what Asterisk calls the same parties."""

import logging
import re
from collections.abc import Mapping
from typing import Any

from bridge.config import Config

logger = logging.getLogger(__name__)

_SIP_PREFIX = "sip:"
# Enough digits to be a phone number rather than a softphone's extension.
_PHONE_NUMBER = re.compile(r"^\+?\d{8,15}$")
_CHANNEL_ENDPOINT = re.compile(r"^PJSIP/(.+)-[0-9a-fA-F]+$")


def dial_string(target: str, config: Config) -> str | None:
    """How Asterisk rings this target; None when it cannot be reached here."""
    target = target.strip()
    if target.lower().startswith(_SIP_PREFIX):
        name, _, host = target[len(_SIP_PREFIX) :].partition("@")
        if name and host.lower() == config.sip_domain:
            return f"PJSIP/{name}"
        logger.warning("Cannot ring %r: it is not on %s", target, config.sip_domain)
        return None
    endpoint = config.phone_map.get(target)
    if endpoint:
        return f"PJSIP/{endpoint}"
    if config.trunk_endpoint:
        return f"PJSIP/{target}@{config.trunk_endpoint}"
    logger.warning("Cannot ring %r: no SIP trunk is configured", target)
    return None


def caller_address(channel: Mapping[str, Any], config: Config) -> str:
    """Who is calling, in the form the backend knows them by: their phone
    number, or the SIP address of a softphone with only an extension."""
    number = str((channel.get("caller") or {}).get("number") or "").strip()
    if _PHONE_NUMBER.match(number):
        return number
    match = _CHANNEL_ENDPOINT.match(str(channel.get("name") or ""))
    # A withheld number on the trunk stays unknown: the trunk is not the caller.
    if match and match.group(1) != config.trunk_endpoint:
        return f"{_SIP_PREFIX}{match.group(1)}@{config.sip_domain}"
    return number
