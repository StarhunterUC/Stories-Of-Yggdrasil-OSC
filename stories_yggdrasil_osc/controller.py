from __future__ import annotations

import heapq
import math
import time
from collections.abc import Callable
from typing import Any

from .combat import CombatState
from .contact_continuity import ContactContinuityGate
from .models import EventResult, PendingHit, PendingStatus


def _as_bool(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return value != 0
    return str(value).strip().lower() in {"1", "true", "yes", "on"}


class BridgeController:
    """Translate VRChat OSC parameters into local combat/status events.

    Two input contracts are supported:
      * SoY direct parameters, used by the lightweight receiver installer.
      * Existing avatar health/contact parameters, used by avatars that already
        own a compatible health controller.

    SoY_CombatEnabled is always authoritative for RP-combat opt-in, even when
    strict external input mode is selected. Healthbar is
    treated as presence/UI state only and never as combat opt-in.
    """

    REACTION_CODES = {
        "weak": 1,
        "average": 2,
        "strong": 3,
        "critical": 4,
        "blocked": 5,
        "burn": 6,
        "bleed": 7,
        "healing": 8,
    }

    def __init__(
        self,
        *,
        config: dict[str, Any],
        state: CombatState,
        send_parameter: Callable[[str, Any], None],
        pulse_parameter: Callable[[str, float], None],
        event_sink: Callable[[EventResult], None],
    ) -> None:
        self.config = config
        self.state = state
        self.send_parameter = send_parameter
        self.pulse_parameter = pulse_parameter
        self.event_sink = event_sink
        self.parameters: dict[str, str] = {}
        self._direct_input_by_name: dict[str, tuple[str, str | None]] = {}
        self._external_input_by_name: dict[str, tuple[str, str | None]] = {}
        self._last_bool_values: dict[str, bool] = {}
        self._contact_continuity: ContactContinuityGate | None = None
        self._continuity_invalid = False
        self._last_family_event_at: dict[str, float] = {}
        self._last_direct_action_value: dict[str, int] = {}
        self._pending_hits: list[tuple[float, int, PendingHit]] = []
        self._pending_statuses: list[tuple[float, int, PendingStatus]] = []
        self._pending_counter = 0
        self._pending_status_counter = 0
        self._damage_source_enemy_latched_until = 0.0
        self._external_damage_source_latched_until = 0.0
        self._authoritative_contact_iframe_until = 0.0
        self._spell_bus_active = False
        self._spell_bus_bits = [False] * 8
        self._spell_bus_pending_until = 0.0
        self._technick_bus_active = False
        self._technick_bus_bits = [False] * 8
        self._technick_bus_pending_until = 0.0
        self._item_bus_active = False
        self._item_bus_bits = [False] * 8
        self._item_bus_pending_until = 0.0
        self._help_item_bus_active = False
        self._help_item_bus_bits = [False] * 8
        self._help_item_bus_pending_until = 0.0
        self._action_bus_settle_seconds = 0.03
        self.current_avatar_id = ""
        self.last_input_at = 0.0
        self.external_detected = False
        self.last_external_parameter = ""
        # Only verified TB18.2 / Protocol 21 avatars separate canonical and
        # external receivers. App enables this after a complete marker.
        self.prefer_native_protocol21_hits = False
        self.telemetry: dict[str, Any] = {
            "enemy_mode": False,
            "avatar_npc_mode": False,
            # Direct Int parameters are local menu actions from this avatar.
            # Binary Contact buses are incoming effects received by this avatar.
            "spell_cast_type": 0,
            "technick_use_type": 0,
            "item_use_type": 0,
            "spell_type": 0,
            "technick_type": 0,
            "item_type": 0,
            "helpful_item_received_type": 0,
            "healing_source_enemy": False,
            "damage_source_enemy": False,
            "external_damage_source": False,
            "mist_charge": 0,
            "mist_max": 0,
            "diablos_applicable": False,
            "diablos_percent": 0,
            "hit_event": "",
            "status_event": "",
        }
        self.reconfigure(config)

    def reconfigure(self, config: dict[str, Any]) -> None:
        if self._contact_continuity is not None or self._continuity_invalid:
            self._pending_hits.clear()
        self.config = config
        self.parameters = config["parameters"]
        self._direct_input_by_name = {
            self.parameters["combat_enabled"]: ("combat_enabled", None),
            self.parameters.get("osc_probe", "SoY_OSCProbe"): ("osc_probe", None),
            self.parameters["hit_weak"]: ("hit", "weak"),
            self.parameters["hit_average"]: ("hit", "average"),
            self.parameters["hit_strong"]: ("hit", "strong"),
            self.parameters["hit_critical"]: ("hit", "critical"),
            self.parameters.get("avatar_npc_mode", "SoY_IsNPC"): ("telemetry_bool", "avatar_npc_mode"),
            self.parameters.get("npc_hit_weak", "SoY_NpcHitWeak"): ("hit_npc", "weak"),
            self.parameters.get("npc_hit_average", "SoY_NpcHitAverage"): ("hit_npc", "average"),
            self.parameters.get("npc_hit_strong", "SoY_NpcHitStrong"): ("hit_npc", "strong"),
            self.parameters.get("npc_hit_critical", "SoY_NpcHitCritical"): ("hit_npc", "critical"),
            self.parameters.get("external_hit_weak", "SoY_ExternalHitWeak"): ("hit_external", "weak"),
            self.parameters.get("external_hit_average", "SoY_ExternalHitAverage"): ("hit_external", "average"),
            self.parameters["hit_blocked"]: ("block", None),
            self.parameters["debuff_burn"]: ("status", "burn"),
            self.parameters["debuff_silence"]: ("status", "silence"),
            self.parameters["debuff_freeze"]: ("status", "freeze"),
            self.parameters["debuff_bind"]: ("status", "bind"),
            self.parameters["debuff_bleed"]: ("status", "bleed"),
            self.parameters.get("enemy_mode", "SoY_IsEnemy"): ("telemetry_bool", "enemy_mode"),
            self.parameters.get("spell_type", "SoY_SpellType"): ("telemetry_int", "spell_cast_type"),
            self.parameters.get("spell_active", "SoY_SpellActive"): ("spell_bus_active", None),
            self.parameters.get("spell_bit_0", "SoY_SpellBit0"): ("spell_bus_bit", "0"),
            self.parameters.get("spell_bit_1", "SoY_SpellBit1"): ("spell_bus_bit", "1"),
            self.parameters.get("spell_bit_2", "SoY_SpellBit2"): ("spell_bus_bit", "2"),
            self.parameters.get("spell_bit_3", "SoY_SpellBit3"): ("spell_bus_bit", "3"),
            self.parameters.get("spell_bit_4", "SoY_SpellBit4"): ("spell_bus_bit", "4"),
            self.parameters.get("spell_bit_5", "SoY_SpellBit5"): ("spell_bus_bit", "5"),
            self.parameters.get("spell_bit_6", "SoY_SpellBit6"): ("spell_bus_bit", "6"),
            self.parameters.get("spell_bit_7", "SoY_SpellBit7"): ("spell_bus_bit", "7"),
            self.parameters.get("technick_type", "SoY_TechnickType"): ("telemetry_int", "technick_use_type"),
            self.parameters.get("technick_active", "SoY_TechnickActive"): ("technick_bus_active", None),
            self.parameters.get("technick_bit_0", "SoY_TechnickBit0"): ("technick_bus_bit", "0"),
            self.parameters.get("technick_bit_1", "SoY_TechnickBit1"): ("technick_bus_bit", "1"),
            self.parameters.get("technick_bit_2", "SoY_TechnickBit2"): ("technick_bus_bit", "2"),
            self.parameters.get("technick_bit_3", "SoY_TechnickBit3"): ("technick_bus_bit", "3"),
            self.parameters.get("technick_bit_4", "SoY_TechnickBit4"): ("technick_bus_bit", "4"),
            self.parameters.get("technick_bit_5", "SoY_TechnickBit5"): ("technick_bus_bit", "5"),
            self.parameters.get("technick_bit_6", "SoY_TechnickBit6"): ("technick_bus_bit", "6"),
            self.parameters.get("technick_bit_7", "SoY_TechnickBit7"): ("technick_bus_bit", "7"),
            self.parameters.get("item_type", "SoY_ItemType"): ("telemetry_int", "item_use_type"),
            self.parameters.get("item_active", "SoY_ItemActive"): ("item_bus_active", None),
            self.parameters.get("item_bit_0", "SoY_ItemBit0"): ("item_bus_bit", "0"),
            self.parameters.get("item_bit_1", "SoY_ItemBit1"): ("item_bus_bit", "1"),
            self.parameters.get("item_bit_2", "SoY_ItemBit2"): ("item_bus_bit", "2"),
            self.parameters.get("item_bit_3", "SoY_ItemBit3"): ("item_bus_bit", "3"),
            self.parameters.get("item_bit_4", "SoY_ItemBit4"): ("item_bus_bit", "4"),
            self.parameters.get("item_bit_5", "SoY_ItemBit5"): ("item_bus_bit", "5"),
            self.parameters.get("item_bit_6", "SoY_ItemBit6"): ("item_bus_bit", "6"),
            self.parameters.get("item_bit_7", "SoY_ItemBit7"): ("item_bus_bit", "7"),
            self.parameters.get("helpful_item_self_touch", "SoY_HelpItemSelfTouch"): ("helpful_item_touch", "self"),
            self.parameters.get("helpful_item_other_touch", "SoY_HelpItemOtherTouch"): ("helpful_item_touch", "other"),
            self.parameters.get("helpful_item_active", "SoY_HelpItemActive"): ("help_item_bus_active", None),
            self.parameters.get("helpful_item_bit_0", "SoY_HelpItemBit0"): ("help_item_bus_bit", "0"),
            self.parameters.get("helpful_item_bit_1", "SoY_HelpItemBit1"): ("help_item_bus_bit", "1"),
            self.parameters.get("helpful_item_bit_2", "SoY_HelpItemBit2"): ("help_item_bus_bit", "2"),
            self.parameters.get("helpful_item_bit_3", "SoY_HelpItemBit3"): ("help_item_bus_bit", "3"),
            self.parameters.get("helpful_item_bit_4", "SoY_HelpItemBit4"): ("help_item_bus_bit", "4"),
            self.parameters.get("helpful_item_bit_5", "SoY_HelpItemBit5"): ("help_item_bus_bit", "5"),
            self.parameters.get("helpful_item_bit_6", "SoY_HelpItemBit6"): ("help_item_bus_bit", "6"),
            self.parameters.get("helpful_item_bit_7", "SoY_HelpItemBit7"): ("help_item_bus_bit", "7"),
            self.parameters.get("pvp_attempt_weak", "SoY_PvPAttemptWeak"): ("pvp_attack_attempt", "weak"),
            self.parameters.get("pvp_attempt_average", "SoY_PvPAttemptAverage"): ("pvp_attack_attempt", "average"),
            self.parameters.get("pvp_attempt_strong", "SoY_PvPAttemptStrong"): ("pvp_attack_attempt", "strong"),
            self.parameters.get("pvp_attempt_critical", "SoY_PvPAttemptCritical"): ("pvp_attack_attempt", "critical"),
            self.parameters.get("healing_source_enemy", "SoY_HealingSourceEnemy"): ("telemetry_bool", "healing_source_enemy"),
            self.parameters.get("damage_source_enemy", "SoY_DamageSourceEnemy"): ("telemetry_bool", "damage_source_enemy"),
            self.parameters.get("external_damage_source", "SoY_ExternalDamageSource"): ("telemetry_bool", "external_damage_source"),
            self.parameters.get("mist_charge", "SoY_MistCharge"): ("telemetry_int", "mist_charge"),
            self.parameters.get("mist_max", "SoY_MistMax"): ("telemetry_int", "mist_max"),
            self.parameters.get("diablos_applicable", "SoY_DiablosApplicable"): ("telemetry_bool", "diablos_applicable"),
            self.parameters.get("diablos_percent", "SoY_DiablosPercent"): ("telemetry_percent", "diablos_percent"),
        }

        compat = config.get("avatar_bridge", {})
        external: dict[str, tuple[str, str | None]] = {
            str(compat.get("health_parameter", "Health")): ("health", None),
            str(compat.get("block_parameter", "Hit Blocked")): ("block", None),
        }
        # Healthbar is display state only. It may identify a compatible controller,
        # but it must not enable or disable RP
        # combat in the desktop bridge.
        for presence_name in compat.get("presence_parameters", ["Healthbar"]) or []:
            if str(presence_name).strip():
                external[str(presence_name).strip()] = ("presence", None)
        for hit_type, names in (compat.get("hit_parameters", {}) or {}).items():
            for name in names or []:
                external[str(name)] = ("hit", str(hit_type).lower())
        for status, name in (compat.get("status_parameters", {}) or {}).items():
            external[str(name)] = ("external_status", str(status).lower())
        self._external_input_by_name = external
        # Explicit development opt-in; retain all existing Protocol 21 routes.
        options = config.get("combat_authority", {}).get("continuous_overlap", {})
        self._contact_continuity = None
        self._continuity_invalid = False
        if isinstance(options, dict) and options.get("enabled") is True:
            try:
                self._contact_continuity = ContactContinuityGate(
                    options.get("sensors", []),
                    clearance_seconds=float(options.get("clearance_seconds", 0.12)),
                    cooldown_seconds=float(options.get("local_cooldown_seconds", 1.0)),
                )
            except (TypeError, ValueError):
                self._continuity_invalid = True

    @property
    def authoritative_sam_actions(self) -> bool:
        sam = self.config.get("sam", {})
        return bool(
            sam.get("enabled", False)
            and str(sam.get("token") or "").strip()
            and sam.get("authoritative_vrc_damage", True)
        )

    def _current_damage_source_enemy(self, now: float) -> bool:
        return bool(
            self.telemetry.get("damage_source_enemy", False)
            or now < self._damage_source_enemy_latched_until
        )

    def _current_external_damage_source(self, now: float) -> bool:
        return bool(
            self.telemetry.get("external_damage_source", False)
            or now < self._external_damage_source_latched_until
        )

    @property
    def configured_input_mode(self) -> str:
        mode = str(self.config.get("avatar_bridge", {}).get("input_mode", "auto")).strip().lower()
        return mode if mode in {"auto", "external", "direct"} else "auto"

    @property
    def active_input_mode(self) -> str:
        mode = self.configured_input_mode
        if mode == "external" or (mode == "auto" and self.external_detected):
            return "external"
        return "direct"

    def reset_edges(self) -> None:
        if self._contact_continuity is not None:
            self._contact_continuity.reset()
        self._last_bool_values.clear()
        self.telemetry["avatar_npc_mode"] = False
        self._last_family_event_at.clear()
        self._pending_hits.clear()
        self._pending_statuses.clear()
        self._damage_source_enemy_latched_until = 0.0
        self._external_damage_source_latched_until = 0.0
        self._authoritative_contact_iframe_until = 0.0
        self._spell_bus_active = False
        self._spell_bus_bits = [False] * 8
        self._spell_bus_pending_until = 0.0

    def handle_osc(self, address: str, values: tuple[Any, ...], now: float | None = None) -> None:
        t = time.monotonic() if now is None else float(now)
        self.last_input_at = t
        if address == "/avatar/change":
            self.current_avatar_id = str(values[0]) if values else ""
            self.external_detected = False
            self.last_external_parameter = ""
            self.prefer_native_protocol21_hits = False
            self.reset_edges()
            self.sync_outputs()
            return

        prefix = "/avatar/parameters/"
        if not address.startswith(prefix) or not values:
            return
        name = address[len(prefix):]
        if self._contact_continuity is not None and name in self._contact_continuity.sensors:
            if isinstance(values[0], bool) or (isinstance(values[0], (int, float)) and values[0] in (0, 1)):
                self._contact_continuity.observe(name, bool(values[0]), now=t)
            else:
                self._contact_continuity.reset()
            return

        mode = self.configured_input_mode

        # Stories control parameters must work avatar -> desktop in every input
        # mode. External mode applies only to legacy health/hit/status inputs;
        # it must never suppress RP Combat, Enemy Mode, action Ints, or the
        # incoming Spell/Technick/Item binary buses.
        direct_entry = self._direct_input_by_name.get(name)
        always_direct_kinds = {
            "combat_enabled", "osc_probe",
            "telemetry_bool", "telemetry_int", "telemetry_percent",
            "spell_bus_active", "spell_bus_bit",
            "technick_bus_active", "technick_bus_bit",
            "item_bus_active", "item_bus_bit",
            "help_item_bus_active", "help_item_bus_bit", "helpful_item_touch",
            "pvp_attack_attempt", "hit_external", "hit_npc",
        }
        if direct_entry is not None and direct_entry[0] in always_direct_kinds:
            self._handle_input(name, direct_entry, values[0], t, source="direct")
            return

        # A verified TB18.2+ Stories receiver already isolates native hit tiers
        # from third-party Sword/Weapon/Hands aliases. In Auto mode, native hits
        # must not disappear just because a generic Health or status parameter
        # was seen earlier on the same avatar.
        if (mode == "auto" and self.prefer_native_protocol21_hits
                and direct_entry is not None and direct_entry[0] == "hit"):
            self._handle_input(name, direct_entry, values[0], t, source="direct")
            return

        external_entry = self._external_input_by_name.get(name)
        if external_entry is not None and mode in {"auto", "external"}:
            self._mark_external_detected(name)
            self._handle_input(name, external_entry, values[0], t, source="external")
            return

        if direct_entry is None or mode == "external":
            return
        # In auto mode, prefer existing avatar hit/status signals once detected.
        # SoY_CombatEnabled was handled above and is never filtered.
        if mode == "auto" and self.external_detected:
            return
        self._handle_input(name, direct_entry, values[0], t, source="direct")

    def _handle_input(
        self,
        name: str,
        entry: tuple[str, str | None],
        raw_value: Any,
        now: float,
        *,
        source: str,
    ) -> None:
        kind, detail = entry
        if kind == "health":
            if bool(self.config.get("avatar_bridge", {}).get("observe_health", True)):
                self._handle_observed_health(raw_value, source="external")
            return
        if kind == "presence":
            return

        if kind == "help_item_bus_bit" and detail is not None:
            try:
                bit = int(detail)
            except (TypeError, ValueError):
                return
            if 0 <= bit < len(self._help_item_bus_bits):
                self._help_item_bus_bits[bit] = _as_bool(raw_value)
                if self._help_item_bus_active:
                    self._help_item_bus_pending_until = now + self._action_bus_settle_seconds
            return

        if kind == "help_item_bus_active":
            self._help_item_bus_active = _as_bool(raw_value)
            if self._help_item_bus_active:
                self._help_item_bus_pending_until = now + self._action_bus_settle_seconds
            else:
                self._help_item_bus_pending_until = 0.0
                self.telemetry["helpful_item_received_type"] = 0
            return

        if kind in {"spell_bus_bit", "technick_bus_bit", "item_bus_bit"} and detail is not None:
            try:
                bit = int(detail)
            except (TypeError, ValueError):
                return
            bus_name = kind.replace("_bus_bit", "")
            bits = getattr(self, f"_{bus_name}_bus_bits")
            if 0 <= bit < len(bits):
                bits[bit] = _as_bool(raw_value)
                if bool(getattr(self, f"_{bus_name}_bus_active")):
                    setattr(self, f"_{bus_name}_bus_pending_until", now + self._action_bus_settle_seconds)
            return

        if kind in {"spell_bus_active", "technick_bus_active", "item_bus_active"}:
            bus_name = kind.replace("_bus_active", "")
            active = _as_bool(raw_value)
            setattr(self, f"_{bus_name}_bus_active", active)
            if active:
                # Contact parameters arrive as separate OSC packets. Give the bit
                # values a few milliseconds to settle before resolving the ID.
                setattr(self, f"_{bus_name}_bus_pending_until", now + self._action_bus_settle_seconds)
            else:
                setattr(self, f"_{bus_name}_bus_pending_until", 0.0)
                self.telemetry[f"{bus_name}_type"] = 0
            return

        if kind in {"telemetry_bool", "telemetry_int", "telemetry_percent"} and detail:
            if kind == "telemetry_bool":
                value = _as_bool(raw_value)
                if detail == "damage_source_enemy" and value:
                    # Canonical Stories Enemy alignment is latched briefly so packet
                    # order cannot turn an Enemy hit into a Friendly hit.
                    self._damage_source_enemy_latched_until = max(
                        self._damage_source_enemy_latched_until, now + 0.35
                    )
                elif detail == "external_damage_source" and value:
                    # Protocol 20: Sword / Weapon / Hands compatibility is tracked
                    # separately from canonical SoY Caster Enemy alignment.
                    self._external_damage_source_latched_until = max(
                        self._external_damage_source_latched_until, now + 0.35
                    )
            elif kind == "telemetry_percent":
                try:
                    raw = float(raw_value or 0.0)
                    if not math.isfinite(raw):
                        raw = 0.0
                except (TypeError, ValueError):
                    raw = 0.0
                # Avatar radial Floats are normalized. Accept old 0..100 senders too.
                value = int(round(max(0.0, min(100.0, raw if raw > 1.0 else raw * 100.0))))
            else:
                value = int(float(raw_value or 0))
            self._set_telemetry(detail, value, now=now, source="direct_parameter")
            return

        value = _as_bool(raw_value)
        edge_key = f"{source}:{name}"
        previous = self._last_bool_values.get(edge_key, False)
        self._last_bool_values[edge_key] = value

        if kind == "helpful_item_touch":
            if value and not previous:
                selected = int(self.telemetry.get("item_use_type", 0) or 0)
                snap = self.state.snapshot(now)
                self._emit(EventResult(
                    selected > 0,
                    "helpful_item_touch",
                    ("Helpful item touched " + ("self Head." if detail == "self" else "another player's Head.")) if selected > 0
                    else "Helpful-item Head contact ignored because no item is selected.",
                    hp_before=snap["current_hp"],
                    hp_after=snap["current_hp"],
                    maximum_hp=snap["maximum_hp"],
                    metadata={"scope": detail, "item_id": selected, "source": "helpful_item_head_contact"},
                ))
            return

        if kind == "pvp_attack_attempt":
            if self.telemetry.get("avatar_npc_mode", False):
                return
            if value and not previous:
                snap = self.state.snapshot(now)
                self._emit(EventResult(
                    True,
                    "pvp_attack_attempt",
                    f"{str(detail or 'average').title()} Player attack touched another avatar.",
                    hp_before=snap["current_hp"],
                    hp_after=snap["current_hp"],
                    maximum_hp=snap["maximum_hp"],
                    metadata={"tier": str(detail or "average"), "source": "local_attack_volume"},
                ))
            return

        if kind == "osc_probe":
            if previous != value:
                snap = self.state.snapshot(now)
                self._emit(EventResult(
                    True,
                    "osc_probe",
                    f"OSC probe parameter observed from VRChat: {value}.",
                    hp_before=snap["current_hp"],
                    hp_after=snap["current_hp"],
                    maximum_hp=snap["maximum_hp"],
                    metadata={"value": value, "source": source, "parameter": name},
                ))
            return

        if kind == "combat_enabled":
            if self.state.combat_enabled != value:
                if self._contact_continuity is not None:
                    self._contact_continuity.disarm()
                    self._pending_hits.clear()
                self._emit(self.state.set_combat_enabled(value))
            # Echo an acknowledgement so the avatar and desktop converge even
            # after avatar changes or a dropped outbound packet.
            self.send_parameter(self.parameters["combat_enabled"], value)
            self.sync_outputs()
            return

        if kind == "external_status" and detail:
            # Existing status outputs are persistent state parameters, not OnEnter
            # pulses. Mirror both edges without applying a second DOT copy.
            if previous != value:
                result = self.state.set_external_status(detail, value, now=now)
                self._emit(result)
                self.sync_outputs()
            return

        if not value or previous:
            return

        if kind == "block":
            rule = self.config["combat"]["block"]
            if rule.get("enabled", True):
                result = self.state.record_block(float(rule.get("window_seconds", 0.18)), now=now)
                self._emit(result)
                if result.accepted:
                    self._send_reaction(self.REACTION_CODES["blocked"], blocked=True)
            return

        if kind == "hit_npc" and detail:
            # NPC tier packets carry intent atomically, not identity. No offline
            # damage: the same shared Contact i-frame/authority path owns them.
            if not self.authoritative_sam_actions:
                snap = self.state.snapshot(now)
                self._emit(EventResult(False, "hit_ignored", "NPC Contact held: Sam authority unavailable.",
                    hp_before=snap["current_hp"], hp_after=snap["current_hp"], maximum_hp=snap["maximum_hp"],
                    metadata={"hit_type": detail, "source": "npc", "npc_intent": True}))
                return
            self.queue_hit(detail, now=now, source="npc")
            return

        if kind in {"hit", "hit_external"} and detail:
            if kind == "hit_external":
                source = "external"
            if source == "external" and self._family_duplicate(detail, now):
                snap = self.state.snapshot(now)
                self._emit(EventResult(
                    False,
                    "duplicate_hit_ignored",
                    f"Duplicate {detail.title()} contact pulse ignored.",
                    hp_before=snap["current_hp"],
                    hp_after=snap["current_hp"],
                    maximum_hp=snap["maximum_hp"],
                    metadata={"hit_type": detail, "source": source},
                ))
                return
            self.queue_hit(detail, now=now, source=source)
            return

        if kind == "status" and detail:
            if self.authoritative_sam_actions:
                self.queue_status(detail, now=now, source=source)
            else:
                result = self.state.apply_status(detail, now=now)
                self._emit(result)
                self.sync_outputs()

    def _set_telemetry(self, detail: str, value: Any, *, now: float, source: str) -> None:
        previous = self.telemetry.get(detail)
        action_fields = {
            "spell_cast_type", "technick_use_type", "item_use_type",
            "spell_type", "technick_type", "item_type",
        }
        direct_fields = {"spell_cast_type", "technick_use_type", "item_use_type"}
        numeric_value = int(value or 0) if detail in action_fields else 0

        if detail in direct_fields and numeric_value > 0 and self.telemetry.get("avatar_npc_mode", False):
            self.telemetry[detail] = 0
            self._last_direct_action_value[detail] = numeric_value
            parameter_key = {"spell_cast_type": "spell_type", "technick_use_type": "technick_type", "item_use_type": "item_type"}[detail]
            self.send_parameter(self.parameters[parameter_key], 0)
            return

        if detail in {"spell_cast_type", "technick_use_type"} and numeric_value > 0 and self.state.is_ko:
            self._last_direct_action_value[detail] = numeric_value
            self.telemetry[detail] = 0
            parameter_key = {
                "spell_cast_type": "spell_type",
                "technick_use_type": "technick_type",
                "item_use_type": "item_type",
            }.get(detail)
            if parameter_key and str(self.parameters.get(parameter_key) or "").strip():
                self.send_parameter(self.parameters[parameter_key], 0)
            snap = self.state.snapshot(now)
            self._emit(EventResult(
                False,
                "action_ignored_ko",
                f"{detail.replace('_', ' ').title()} ignored: the linked character is KO.",
                hp_before=snap["current_hp"],
                hp_after=snap["current_hp"],
                maximum_hp=snap["maximum_hp"],
                metadata={detail: numeric_value, "source": source, "reason": "actor_ko"},
            ))
            return

        # The payload builder clears one-shot telemetry after submission. Keep a
        # separate raw-parameter latch so a repeated OSC packet while a VRChat
        # Button is still held cannot charge MP or consume an item twice.
        if detail in direct_fields:
            if numeric_value == 0:
                self._last_direct_action_value.pop(detail, None)
            elif self._last_direct_action_value.get(detail) == numeric_value:
                self.telemetry[detail] = numeric_value
                return
            else:
                self._last_direct_action_value[detail] = numeric_value

        self.telemetry[detail] = value
        if detail in action_fields and numeric_value == 0:
            return
        if previous != value:
            snap = self.state.snapshot(now)
            self._emit(EventResult(
                True,
                "telemetry",
                f"{detail.replace('_', ' ').title()}: {value}",
                hp_before=snap["current_hp"],
                hp_after=snap["current_hp"],
                maximum_hp=snap["maximum_hp"],
                metadata={detail: value, "source": source},
            ))

    def _resolve_action_bus(self, bus_name: str, now: float) -> None:
        if not bool(getattr(self, f"_{bus_name}_bus_active")):
            return
        bits = getattr(self, f"_{bus_name}_bus_bits")
        action_id = sum((1 << bit) for bit, enabled in enumerate(bits) if enabled)
        if action_id <= 0:
            return
        self._set_telemetry(f"{bus_name}_type", action_id, now=now, source=f"{bus_name}_binary_contact_bus")

    def _mark_external_detected(self, parameter: str) -> None:
        first = not self.external_detected
        self.external_detected = True
        self.last_external_parameter = parameter
        if first:
            snap = self.state.snapshot()
            self._emit(EventResult(
                True,
                "external_detected",
                f"Compatible avatar health input detected from '{parameter}'.",
                hp_before=snap["current_hp"],
                hp_after=snap["current_hp"],
                maximum_hp=snap["maximum_hp"],
                metadata={"parameter": parameter},
            ))

    def _family_duplicate(self, hit_type: str, now: float) -> bool:
        dedupe = max(0.0, float(self.config.get("avatar_bridge", {}).get("family_dedupe_seconds", 0.10)))
        previous = self._last_family_event_at.get(hit_type, -10_000.0)
        self._last_family_event_at[hit_type] = now
        return now - previous < dedupe

    def _external_health_owns_damage(self, source: str) -> bool:
        if source == "external" and bool(self.config.get("avatar_bridge", {}).get("suppress_direct_damage", True)):
            return True
        return False

    def queue_hit(self, hit_type: str, now: float | None = None, *, source: str = "direct") -> None:
        t = time.monotonic() if now is None else float(now)
        block = self.config["combat"]["block"]
        # Authoritative Sam.py processing needs a brief packet-settle window so
        # SoY_DamageSourceEnemy and the hit tier are read from the same Contact.
        settle = max(0.04, float(block.get("hit_settle_seconds", 0.07))) if self.authoritative_sam_actions else (
            0.0 if hit_type == "critical" else max(0.0, float(block.get("hit_settle_seconds", 0.07)))
        )
        ticket = None
        if self.authoritative_sam_actions and source in {"direct", "npc"} and self._contact_continuity is not None:
            gate = self._contact_continuity
            if not self.state.combat_enabled or self.state.is_ko:
                gate.disarm()
            ticket = gate.ticket()
        pending = PendingHit(
            continuity_ticket=ticket,
            hit_type=hit_type,
            due_at=t + settle,
            received_at=t,
            source=source,
            source_enemy=self._current_damage_source_enemy(t),
            external_health_owns_damage=self._external_health_owns_damage(source),
        )
        self._pending_counter += 1
        heapq.heappush(self._pending_hits, (pending.due_at, self._pending_counter, pending))

    def queue_status(self, status_name: str, now: float | None = None, *, source: str = "direct") -> None:
        t = time.monotonic() if now is None else float(now)
        pending = PendingStatus(
            status_name=str(status_name).strip().lower(),
            due_at=t + 0.05,
            received_at=t,
            source=source,
            source_enemy=self._current_damage_source_enemy(t),
        )
        self._pending_status_counter += 1
        heapq.heappush(self._pending_statuses, (pending.due_at, self._pending_status_counter, pending))

    def manual_hit(self, hit_type: str, now: float | None = None) -> EventResult:
        t = time.monotonic() if now is None else float(now)
        block_cfg = self.config["combat"]["block"]
        critical_bypass = bool(block_cfg.get("critical_bypasses", True))
        blocked = bool(block_cfg.get("enabled", True)) and self.state.is_blocking(t) and not (hit_type == "critical" and critical_bypass)
        result = self.state.apply_hit(hit_type, now=t, blocked=blocked)
        self._emit(result)
        self._after_result(result)
        return result

    def manual_status(self, name: str, now: float | None = None) -> EventResult:
        result = self.state.apply_status(name, now=now)
        self._emit(result)
        self.sync_outputs()
        return result

    def commit_result(self, result: EventResult) -> EventResult:
        self._emit(result)
        self._after_result(result)
        return result

    def tick(self, now: float | None = None) -> None:
        t = time.monotonic() if now is None else float(now)
        if self._contact_continuity is not None:
            if not self.state.combat_enabled or self.state.is_ko:
                self._contact_continuity.disarm()
            else:
                self._contact_continuity.advance(now=t)
        for bus_name in ("spell", "technick", "item"):
            pending_attr = f"_{bus_name}_bus_pending_until"
            pending_until = float(getattr(self, pending_attr))
            if pending_until and pending_until <= t:
                setattr(self, pending_attr, 0.0)
                self._resolve_action_bus(bus_name, t)
        if self._help_item_bus_pending_until and self._help_item_bus_pending_until <= t:
            self._help_item_bus_pending_until = 0.0
            if self._help_item_bus_active:
                action_id = sum((1 << bit) for bit, enabled in enumerate(self._help_item_bus_bits) if enabled)
                if action_id > 0:
                    self.telemetry["helpful_item_received_type"] = action_id
                    snap = self.state.snapshot(t)
                    self._emit(EventResult(
                        True,
                        "helpful_item_received",
                        f"Helpful item ID {action_id} touched this avatar's Head.",
                        hp_before=snap["current_hp"],
                        hp_after=snap["current_hp"],
                        maximum_hp=snap["maximum_hp"],
                        metadata={"item_id": action_id, "source": "helpful_item_head_bus"},
                    ))
        while self._pending_hits and self._pending_hits[0][0] <= t:
            _, _, pending = heapq.heappop(self._pending_hits)
            block_cfg = self.config["combat"]["block"]
            critical_bypass = bool(block_cfg.get("critical_bypasses", True))
            blocked = bool(block_cfg.get("enabled", True)) and self.state.is_blocking(t) and not (
                pending.hit_type == "critical" and critical_bypass
            )
            snap = self.state.snapshot(t)
            continuity_ok, continuity_reason = True, ""
            # Only canonical physical hits use this experimental witness;
            # legacy external senders have no independent presence tag.
            if self.authoritative_sam_actions and pending.source in {"direct", "npc"}:
                if self._continuity_invalid:
                    continuity_ok, continuity_reason = False, "invalid_witness_configuration"
                elif self._contact_continuity is not None:
                    gate = self._contact_continuity
                    if pending.continuity_ticket is None or pending.continuity_ticket != gate.ticket():
                        continuity_ok, continuity_reason = False, "stale_or_missing_contact_interval"
                    else:
                        continuity_ok, continuity_reason = gate.claim(now=t)
            if not continuity_ok:
                result = EventResult(False, "contact_overlap_hold",
                    "Contact withheld: " + continuity_reason,
                    hp_before=snap["current_hp"], hp_after=snap["current_hp"], maximum_hp=snap["maximum_hp"],
                    metadata={"hit_type": pending.hit_type, "source": pending.source, "reason": continuity_reason})
            elif self.authoritative_sam_actions and self._contact_continuity is not None and pending.source in {"direct", "npc"} and self.state.is_ko:
                result = EventResult(False, "hit_ignored", "Contact withheld while KO.",
                    hp_before=snap["current_hp"], hp_after=snap["current_hp"], maximum_hp=snap["maximum_hp"],
                    metadata={"hit_type": pending.hit_type, "source": pending.source, "reason": "actor_ko"})
            elif not snap["combat_enabled"]:
                result = EventResult(
                    False,
                    "hit_ignored",
                    f"{pending.hit_type.title()} hit ignored: RP combat is disabled.",
                    hp_before=snap["current_hp"],
                    hp_after=snap["current_hp"],
                    maximum_hp=snap["maximum_hp"],
                    metadata={"hit_type": pending.hit_type, "source": pending.source},
                )
            elif blocked:
                result = EventResult(
                    True,
                    "blocked",
                    f"{pending.hit_type.title()} attack blocked.",
                    hp_before=snap["current_hp"],
                    hp_after=snap["current_hp"],
                    maximum_hp=snap["maximum_hp"],
                    reaction_code=self.REACTION_CODES["blocked"],
                    metadata={"hit_type": pending.hit_type, "source": pending.source},
                )
            elif self.authoritative_sam_actions and t < self._authoritative_contact_iframe_until:
                result = EventResult(
                    False,
                    "hit_ignored",
                    f"{pending.hit_type.title()} Contact ignored: local Contact i-frame is active.",
                    hp_before=snap["current_hp"],
                    hp_after=snap["current_hp"],
                    maximum_hp=snap["maximum_hp"],
                    metadata={"hit_type": pending.hit_type, "source": pending.source, "reason": "contact_iframe"},
                )
            elif self.authoritative_sam_actions:
                source_enemy = bool(pending.source_enemy or self._current_damage_source_enemy(t))
                # External sender telemetry can pulse next to a native Strong
                # receiver. Never turn a verified canonical TB18.2 hit into an
                # external/mixed signal solely because of that unrelated tag.
                external_source = bool(self._current_external_damage_source(t))
                if pending.source == "npc" or (pending.source == "direct" and self.prefer_native_protocol21_hits):
                    external_source = False
                self.telemetry["hit_event"] = pending.hit_type
                self.telemetry["damage_source_enemy"] = source_enemy
                self.telemetry["external_damage_source"] = external_source
                self._authoritative_contact_iframe_until = t + max(
                    0.0,
                    float(self.config.get("combat", {}).get("global_invulnerability_seconds", 1.0) or 1.0),
                )
                result = EventResult(
                    True,
                    "hit_contact",
                    f"{pending.hit_type.title()} Contact sent to Sam.py for armor/augment damage resolution.",
                    hp_before=snap["current_hp"],
                    hp_after=snap["current_hp"],
                    maximum_hp=snap["maximum_hp"],
                    metadata={
                        "hit_type": pending.hit_type,
                        "source": pending.source,
                        "source_enemy": source_enemy,
                        "npc_intent": pending.source == "npc",
                        "external_damage_source": external_source,
                    },
                )
            elif pending.source == "npc":
                result = EventResult(False, "hit_ignored", "NPC Contact held: Sam authority unavailable.",
                    hp_before=snap["current_hp"], hp_after=snap["current_hp"], maximum_hp=snap["maximum_hp"],
                    metadata={"hit_type": pending.hit_type, "source": "npc", "npc_intent": True})
            elif pending.external_health_owns_damage:
                result = EventResult(
                    True,
                    "external_hit_observed",
                    f"Observed {pending.hit_type.title()} hit; the avatar health controller owns damage.",
                    hp_before=snap["current_hp"],
                    hp_after=snap["current_hp"],
                    maximum_hp=snap["maximum_hp"],
                    reaction_code=self.REACTION_CODES.get(pending.hit_type, 0),
                    metadata={"hit_type": pending.hit_type, "source": pending.source},
                )
            else:
                result = self.state.apply_hit(pending.hit_type, now=t, blocked=False)
            self._emit(result)
            self._after_result(result)

        while self._pending_statuses and self._pending_statuses[0][0] <= t:
            _, _, pending_status = heapq.heappop(self._pending_statuses)
            snap = self.state.snapshot(t)
            if not snap["combat_enabled"]:
                result = EventResult(
                    False,
                    "status_ignored",
                    f"{pending_status.status_name.title()} ignored: RP combat is disabled.",
                    hp_before=snap["current_hp"],
                    hp_after=snap["current_hp"],
                    maximum_hp=snap["maximum_hp"],
                    metadata={"status": pending_status.status_name, "source": pending_status.source},
                )
            else:
                source_enemy = bool(pending_status.source_enemy or self._current_damage_source_enemy(t))
                external_source = bool(self._current_external_damage_source(t))
                self.telemetry["status_event"] = pending_status.status_name
                self.telemetry["damage_source_enemy"] = source_enemy
                self.telemetry["external_damage_source"] = external_source
                result = EventResult(
                    True,
                    "status_contact",
                    f"{pending_status.status_name.title()} Contact sent to Sam.py for alignment and resistance checks.",
                    hp_before=snap["current_hp"],
                    hp_after=snap["current_hp"],
                    maximum_hp=snap["maximum_hp"],
                    metadata={
                        "status": pending_status.status_name,
                        "source": pending_status.source,
                        "source_enemy": source_enemy,
                        "external_damage_source": external_source,
                    },
                )
            self._emit(result)
            self._after_result(result)

        if not self.authoritative_sam_actions:
            for result in self.state.tick(t):
                self._emit(result)
                self._after_result(result)
        self.sync_timed_outputs(t)

    def _after_result(self, result: EventResult) -> None:
        if result.event in {"damage", "dot_damage", "external_hit_observed"}:
            self._send_reaction(result.reaction_code, damaged=True)
        elif result.event == "blocked":
            self._send_reaction(self.REACTION_CODES["blocked"], blocked=True)
        elif result.event in {"healing", "revive"}:
            self._send_reaction(self.REACTION_CODES["healing"], healing=True)
        self.sync_outputs()

    def _send_reaction(self, code: int, *, damaged: bool = False, healing: bool = False, blocked: bool = False) -> None:
        self.send_parameter(self.parameters["damage_reaction"], int(code))
        if damaged:
            self.pulse_parameter(self.parameters["damaged"], 0.15)
        if healing:
            self.pulse_parameter(self.parameters["healing"], 0.18)
        if blocked:
            self.pulse_parameter(self.parameters.get("blocked", "SoY_Blocked"), 0.15)

    def consume_damage_alignment(self) -> None:
        self.telemetry["damage_source_enemy"] = False
        self.telemetry["external_damage_source"] = False
        self._damage_source_enemy_latched_until = 0.0
        self._external_damage_source_latched_until = 0.0

    def authoritative_hit_feedback(self, hit_type: str, *, blocked: bool = False) -> None:
        hit = str(hit_type or "").strip().lower()
        if blocked:
            self._send_reaction(self.REACTION_CODES["blocked"], blocked=True)
            return
        code = self.REACTION_CODES.get(hit, self.REACTION_CODES.get("average", 2))
        self._send_reaction(code, damaged=True)

    def authoritative_healing_feedback(self) -> None:
        self._send_reaction(self.REACTION_CODES["healing"], healing=True)

    def sync_timed_outputs(self, now: float | None = None) -> None:
        snap = self.state.snapshot(now)
        self.send_parameter(self.parameters["invulnerable"], bool(snap["invulnerable"]))

    def sync_outputs(self) -> None:
        snap = self.state.snapshot()
        self.send_parameter(self.parameters["hp_percent"], float(snap["hp_ratio"]))
        self.send_parameter(self.parameters["hp_stage"], int(snap["hp_stage"]))
        self.send_parameter(self.parameters["critical_hp"], bool(snap["critical_hp"]))
        self.send_parameter(self.parameters["ko"], bool(snap["is_ko"]))
        self.send_parameter(self.parameters["invulnerable"], bool(snap["invulnerable"]))
        active = snap["statuses"]
        self.send_parameter(self.parameters.get("burn_active", "SoY_BurnActive"), "burn" in active)
        self.send_parameter(self.parameters.get("silenced", "SoY_Silenced"), "silence" in active)
        self.send_parameter(self.parameters.get("frozen", "SoY_Frozen"), "freeze" in active)
        self.send_parameter(self.parameters.get("bound", "SoY_Bound"), "bind" in active)
        self.send_parameter(self.parameters.get("bleeding", "SoY_Bleeding"), "bleed" in active)
        self.send_parameter(self.parameters.get("magic_locked", "SoY_MagicLocked"), bool(snap["magic_locked"]))
        self.send_parameter(self.parameters.get("movement_locked", "SoY_MovementLocked"), bool(snap["movement_locked"]))

    def _handle_observed_health(self, raw_value: Any, *, source: str) -> None:
        try:
            ratio = float(raw_value)
        except Exception:
            return
        ratio = max(0.0, min(1.0, ratio))
        # Existing avatar controllers commonly expose accumulated damage:
        # 0.0 = full health, 1.0 = KO.
        if bool(self.config.get("avatar_bridge", {}).get("health_invert", True)):
            ratio = 1.0 - ratio
        requested_hp = round(self.state.maximum_hp * ratio)
        if self.authoritative_sam_actions:
            snap = self.state.snapshot()
            observed = EventResult(
                False,
                "external_health_observed",
                (
                    f"Observed {source.upper()} health request {requested_hp}/{snap['maximum_hp']}; "
                    "Sam.py remains authoritative for VRC damage and healing."
                ),
                hp_before=snap["current_hp"],
                hp_after=snap["current_hp"],
                maximum_hp=snap["maximum_hp"],
                metadata={"source": source, "raw_value": raw_value, "requested_hp": requested_hp},
            )
            self._emit(observed)
            self.sync_outputs()
            return
        result = self.state.set_hp(requested_hp)
        observed = EventResult(
            True,
            "external_health_update",
            f"Observed {source.upper()} health: {result.hp_after}/{result.maximum_hp}.",
            amount=result.amount,
            hp_before=result.hp_before,
            hp_after=result.hp_after,
            maximum_hp=result.maximum_hp,
            metadata={"source": source, "raw_value": raw_value},
        )
        self._emit(observed)
        self.sync_outputs()

    def _emit(self, result: EventResult) -> None:
        self.event_sink(result)
