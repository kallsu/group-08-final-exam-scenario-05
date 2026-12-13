"""Authentication helpers for S05 broker commands."""

import hashlib
import hmac
import json
import os


def sign_s05_command(payload: dict, secret: str | None = None) -> dict:
    """Return a command with an HMAC produced from a server-side secret."""
    key = secret if secret is not None else os.getenv("S05_COMMAND_SECRET", "")
    if not isinstance(key, str) or not key:
        raise ValueError("S05_COMMAND_SECRET is required for charger commands")
    unsigned = {name: value for name, value in payload.items() if name != "signature"}
    canonical = json.dumps(unsigned, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    signature = hmac.new(key.encode("utf-8"), canonical.encode("utf-8"), hashlib.sha256).hexdigest()
    return {**unsigned, "signature": signature}


def verify_s05_command(payload: object, *, run_id: str) -> bool:
    """Fail closed unless an exact command envelope has a valid signature."""
    if not isinstance(payload, dict) or type(payload.get("signature")) is not str:
        return False
    secret = os.getenv("S05_COMMAND_SECRET", "")
    if not secret:
        return False
    try:
        signed = sign_s05_command(payload)
    except (TypeError, ValueError):
        return False
    required = {
        "event_id", "command_id", "run_id", "device_id", "command", "value", "signature"
    }
    optional = {"trigger_metric", "trigger_value", "source_event_id"}
    if (not required <= payload.keys() or payload.keys() - required - optional
            or payload.get("run_id") != run_id):
        return False
    return hmac.compare_digest(signed["signature"], payload["signature"])
