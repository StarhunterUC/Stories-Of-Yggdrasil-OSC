"""OSC-only physical recast; call on the private coordinated transaction draft."""
import math
import time

RECAST_KEY = "osc_standalone_recast_until"
PHYSICAL_SECONDS = 5.0

def reserve_physical(actor, *, now=None):
    now = time.time() if now is None else now
    if type(now) not in (int, float) or not math.isfinite(now) or now < 0:
        raise ValueError("Invalid OSC clock")
    bucket = actor.get(RECAST_KEY, {})
    if not isinstance(bucket, dict):
        raise ValueError("Invalid OSC recast registry")
    end = bucket.get("physical", 0)
    if type(end) not in (int, float) or not math.isfinite(end) or end < 0:
        raise ValueError("Invalid OSC physical recast timer")
    if end > now:
        raise ValueError(f"Physical attack recast: {math.ceil(end-now)}s remaining.")
    actor[RECAST_KEY] = {**bucket, "physical": now + PHYSICAL_SECONDS}
