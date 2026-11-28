"""Server-advertised P21 revision 11 features; no guessed identity or effects."""
from dataclasses import dataclass
import re
from typing import Any

from .npc_runtime import confirmed_npc


@dataclass(frozen=True)
class SessionAuthority:
    revision: int = 0
    mixed: bool = False
    paired: bool = False
    runtime_id: str = ""
    allowed: frozenset[str] = frozenset()
    guards: frozenset[int] = frozenset()
    helpful: frozenset[int] = frozenset()

    @classmethod
    def from_state(cls, state: Any) -> "SessionAuthority":
        state = state if isinstance(state, dict) else {}
        release = state.get("osc_release")
        release = release if isinstance(release, dict) else {}
        revision = release.get("handshake_revision")
        revision = revision if type(revision) is int and revision >= 0 else 0
        if release.get("protocol") != 21:
            revision = 0
        abilities = state.get("paired_abilities")
        paired = isinstance(abilities, dict)
        abilities = abilities if paired else {}
        raw = state.get("combat_runtime_id")
        runtime = raw if isinstance(raw, str) and re.fullmatch(r"[0-9a-f]{32}", raw) else ""
        allowed = abilities.get("allowed")
        allowed = allowed if isinstance(allowed, dict) else {}
        keys = frozenset(k for k, v in allowed.items()
                         if isinstance(k, str) and re.fullmatch(r"(spell|technick):[1-9][0-9]{0,2}", k)
                         and int(k.split(":")[1]) <= 255 and isinstance(v, str) and v)
        def ids(field):
            value = abilities.get(field)
            return frozenset(i for i in value if type(i) is int and 1 <= i <= 255) if isinstance(value, list) else frozenset()
        # Explicit session state is a hold even if advertised revision is missing.
        return cls(revision, state.get("mixed_npc_session") is True, paired,
                   runtime, keys, ids("local_guard_ids"), ids("helpful_item_ids"))

    @property
    def mixed_transport_ready(self) -> bool:
        return self.revision >= 11 and self.mixed and bool(self.runtime_id)

    def runtime_for(self, state: dict, *, client_session: str, avatar_id: str,
                    npc_cfg: dict) -> str:
        """Only the server-acknowledged generation for this local avatar/profile."""
        if not self.mixed_transport_ready or not client_session or not avatar_id:
            return ""
        if avatar_id in {"—", "Build & Test / local"}:
            return ""
        if state.get("combat_runtime_session") != client_session or state.get("combat_runtime_avatar_id") != avatar_id:
            return ""
        if state.get("combat_enabled") is not True:
            return ""
        if npc_cfg.get("enabled") is True:
            if not confirmed_npc(state, npc_cfg):
                return ""
        elif state.get("profile_mode") != "player":
            return ""
        return self.runtime_id

    def legacy_hold(self, field: str, action_id: Any) -> bool:
        if not self.paired:
            return False
        if field == "technick_use_type" and type(action_id) is int and action_id in self.guards:
            return False
        return field in {"spell_type", "spell_cast_type", "technick_type",
                         "technick_use_type", "item_type", "item_use_type", "status_event"}

    def filter_legacy(self, payload: dict) -> tuple[dict, tuple[str, ...]]:
        """Return a clean copy, never retain a held pulse for a later session."""
        clean = dict(payload)
        held = []
        for field in ("spell_type", "spell_cast_type", "technick_type", "technick_use_type",
                      "item_type", "item_use_type", "status_event"):
            value = clean.get(field)
            if value not in (None, "", 0, "0") and self.legacy_hold(field, value):
                clean.pop(field, None)
                held.append(field)
        if self.paired:
            clean.pop("statuses", None)
        if self.mixed and str(clean.get("hit_event") or "").lower() in {"weak", "average", "strong", "critical"}:
            clean.pop("hit_event", None)
            held.append("hit_event")
        if held and not any(clean.get(f) for f in ("hit_event", "status_event", "spell_type", "technick_type", "item_type",
                                                   "spell_cast_type", "technick_use_type", "item_use_type")):
            clean.pop("source_enemy", None)
            clean.pop("external_damage_source", None)
        return clean, tuple(held)
