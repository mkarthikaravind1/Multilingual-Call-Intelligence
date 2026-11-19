import os
from collections.abc import Mapping
from dataclasses import dataclass, field


class ConfigError(Exception):
    pass


@dataclass(frozen=True)
class Config:
    ari_url: str
    ari_username: str
    ari_password: str
    backend_url: str
    bridge_secret: str
    # The host in executives' SIP dial targets (sip:1002@<sip_domain>).
    sip_domain: str
    ari_app: str = "call-intelligence"
    # The PJSIP endpoint of the SIP trunk; empty: no real phone line yet.
    trunk_endpoint: str = ""
    # Phone numbers answered by a softphone on this server, for testing
    # without a trunk: {"+919800000001": "1001"}.
    phone_map: Mapping[str, str] = field(default_factory=dict)
    # Rung when the backend cannot say who to ring, so the customer still
    # reaches someone.
    fallback_targets: tuple[str, ...] = ()
    fallback_dial_timeout_seconds: int = 30
    rtp_bind_host: str = "127.0.0.1"
    rtp_port_start: int = 40000
    rtp_port_count: int = 200
    # Audio kept while the connection to the backend is down.
    media_buffer_seconds: float = 30.0
    health_host: str = "127.0.0.1"
    health_port: int = 8099


def _phone_map(raw: str) -> dict[str, str]:
    numbers: dict[str, str] = {}
    for entry in raw.split(","):
        if not entry.strip():
            continue
        number, separator, endpoint = entry.partition("=")
        if not separator or not number.strip() or not endpoint.strip():
            raise ConfigError(f"TEST_PHONE_MAP entry {entry.strip()!r} is not number=endpoint.")
        numbers[number.strip()] = endpoint.strip()
    return numbers


def _integer(env: Mapping[str, str], name: str, default: int) -> int:
    raw = env.get(name, "").strip()
    if not raw:
        return default
    try:
        return int(raw)
    except ValueError as exc:
        raise ConfigError(f"{name} must be a whole number.") from exc


def load_config(env: Mapping[str, str] = os.environ) -> Config:
    required = {
        name: env.get(name, "").strip()
        for name in (
            "ARI_URL",
            "ARI_USERNAME",
            "ARI_PASSWORD",
            "BACKEND_URL",
            "ASTERISK_BRIDGE_SECRET",
            "SIP_DOMAIN",
        )
    }
    missing = sorted(name for name, value in required.items() if not value)
    if missing:
        raise ConfigError("Missing settings: " + ", ".join(missing) + ".")
    return Config(
        ari_url=required["ARI_URL"].rstrip("/"),
        ari_username=required["ARI_USERNAME"],
        ari_password=required["ARI_PASSWORD"],
        backend_url=required["BACKEND_URL"].rstrip("/"),
        bridge_secret=required["ASTERISK_BRIDGE_SECRET"],
        sip_domain=required["SIP_DOMAIN"].lower(),
        ari_app=env.get("ARI_APP", "").strip() or "call-intelligence",
        trunk_endpoint=env.get("TRUNK_ENDPOINT", "").strip(),
        phone_map=_phone_map(env.get("TEST_PHONE_MAP", "")),
        fallback_targets=tuple(
            target.strip() for target in env.get("FALLBACK_TARGETS", "").split(",") if target.strip()
        ),
        fallback_dial_timeout_seconds=_integer(env, "FALLBACK_DIAL_TIMEOUT_SECONDS", 30),
        rtp_bind_host=env.get("RTP_BIND_HOST", "").strip() or "127.0.0.1",
        rtp_port_start=_integer(env, "RTP_PORT_START", 40000),
        rtp_port_count=_integer(env, "RTP_PORT_COUNT", 200),
        media_buffer_seconds=float(_integer(env, "MEDIA_BUFFER_SECONDS", 30)),
        health_host=env.get("HEALTH_HOST", "").strip() or "127.0.0.1",
        health_port=_integer(env, "HEALTH_PORT", 8099),
    )
