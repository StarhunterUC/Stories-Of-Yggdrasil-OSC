"""Read-only follow-up for authenticated contact requests; never retry mutation POSTs."""
from dataclasses import dataclass

PAIR_ROUTES = {
    "pvp_attack_attempt": "/pvp/attempt",
    "pvp_hit_receipt": "/pvp/receipt",
    "helpful_item_attempt": "/helpful-item/attempt",
    "helpful_item_receipt": "/helpful-item/receipt",
}
SELF_ROUTE = "helpful_item_self"
MAX_PENDING = 64
LOOKUP_LIMIT = 45.0
LOOKUP_INTERVAL = 1.0


@dataclass
class PendingContact:
    event_id: str
    command: str
    started: float
    due: float
    context: tuple
    last_reason: str = ""


def result_data(result, event_id):
    """The request ID is authoritative for client correlation, including aliases."""
    return {**result, "event_id": event_id}


def uncertain(event_id, message):
    return {"ok": True, "pending": False, "applied": None,
            "resolution_uncertain": True, "reason_code": "resolution_uncertain",
            "event_id": event_id, "message": message}


def is_terminal(result):
    return (result.get("resolution_uncertain") is True or
            result.get("pending") is False and
            (type(result.get("applied")) is bool or
             result.get("reason_code") == "expired"))


def definite_rejection(error):
    # The current VPS rejects malformed/unauthorized/out-of-scope requests before
    # registration. Other failures may be post-commit; do not infer no effect.
    return any(str(error).startswith(f"Sam.py HTTP {code}:") for code in (400, 401, 403, 409, 422))
