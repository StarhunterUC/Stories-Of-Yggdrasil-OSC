"""Local overlap witness prototype for Protocol 21+ physical Contacts.

This is a conservative transport filter, NOT proof of player identity, persistent
weapon geometry, or Sam.py authorization. It is deliberately opt-in. A witness
must live outside the I-Frame animation and its matching sender must remain
active for the *entire physical overlap*, not just the attack window.
"""
from __future__ import annotations

from collections.abc import Iterable
import re


class ContactContinuityGate:
    """Admit at most one candidate per fully observed contact interval.

    A new interval requires every configured independent presence sensor to
    report False, remain clear for clearance_seconds, and then at least one
    sensor to report True. Unknown zones, initial overlap, short false glitches,
    and repeated hit pulses in the same interval fail closed.

    A sensor is not an identity assertion. Multi-attacker collisions can only
    be treated as one aggregate interval; Sam.py MUST still pair authenticated
    attempt/receipt and enforce per-source, cooldown and KO policies.
    """

    def __init__(
        self,
        sensors: Iterable[str],
        *,
        clearance_seconds: float = 0.12,
        cooldown_seconds: float = 1.0,
    ) -> None:
        if isinstance(sensors, (str, bytes)):
            raise ValueError("Witness list must be a sequence of parameter names.")
        names = tuple(str(s).strip() for s in sensors)
        if not names or any(not re.fullmatch(r"SoY_ContactPresence(?:[0-9]|[12][0-9]|3[01])", s) for s in names) or len(set(names)) != len(names):
            raise ValueError("Continuity requires unique, nonempty witness parameter names.")
        if not 0.0 < float(clearance_seconds) <= 1.0:
            raise ValueError("Clearance must be positive and no more than one second.")
        if not 0.0 <= float(cooldown_seconds) <= 120.0:
            raise ValueError("Cooldown must be between zero and 120 seconds.")
        self.sensors = names
        self.clearance_seconds = float(clearance_seconds)
        self.cooldown_seconds = float(cooldown_seconds)
        self.generation = 0
        self.reset()

    def reset(self) -> None:
        """An avatar switch/reconnect does NOT count as physical release."""
        self.generation += 1
        self.levels: dict[str, bool | None] = {name: None for name in self.sensors}
        self.clear_since: float | None = None
        self.clear_confirmed = False
        self.interval_armed = False
        self.interval_used = False
        self.last_claim_at: float | None = None
        self.interval_number = 0

    def observe(self, parameter: str, occupied: bool, *, now: float) -> bool:
        """Update an independent constant-presence parameter; unknown names are ignored."""
        if parameter not in self.levels:
            return False
        old = self.levels[parameter]
        level = bool(occupied)
        if old is level:
            return True
        self.levels[parameter] = level

        if level:
            # A hit pulse can never create a witness. Only a prior certified
            # ALL-clear interval can arm a newly entered occupied interval.
            if not any(v is True for name, v in self.levels.items() if name != parameter):
                if self.clear_confirmed:
                    self.interval_number += 1
                    self.interval_armed = True
                    self.interval_used = False
            self.clear_since = None
            self.clear_confirmed = False
        elif all(v is False for v in self.levels.values()):
            self.clear_since = float(now)
            self.interval_armed = False
            self.interval_used = False
        return True

    def advance(self, *, now: float) -> None:
        if (
            self.clear_since is not None
            and all(v is False for v in self.levels.values())
            and float(now) - self.clear_since >= self.clearance_seconds
        ):
            self.clear_confirmed = True

    def ticket(self) -> tuple[int, int] | None:
        if self.interval_armed and any(v is True for v in self.levels.values()):
            return self.generation, self.interval_number
        return None

    def disarm(self) -> None:
        """Require a genuine new clear/enter sequence after a lifecycle hold."""
        self.interval_armed = False
        self.clear_confirmed = False
        self.clear_since = None

    def claim(self, *, now: float) -> tuple[bool, str]:
        """Consume one interval on the FIRST candidate (including a cooldown denial).

        This deliberately does not allow an attack held through cooldown to
        become eligible later. Server permission is still required separately.
        """
        if not self.interval_armed or not any(v is True for v in self.levels.values()):
            return False, "no_verified_contact_reentry"
        if self.interval_used:
            return False, "contact_still_held"
        self.interval_used = True
        t = float(now)
        if self.last_claim_at is not None and t - self.last_claim_at < self.cooldown_seconds:
            return False, "local_cooldown"
        self.last_claim_at = t
        return True, "candidate_only"

    def status(self) -> dict[str, object]:
        return {
            "sensors": dict(self.levels),
            "clear_confirmed": self.clear_confirmed,
            "interval_armed": self.interval_armed,
            "interval_used": self.interval_used,
            "interval_number": self.interval_number,
        }
