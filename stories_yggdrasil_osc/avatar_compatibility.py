from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any
import time

MIN_UNITY_PROTOCOL = 20
MAX_UNITY_PROTOCOL = 21
RECOMMENDED_UNITY_TOOL = "0.5.11-TB18.2"
TB19_FEATURE_PARAMETER = "SoY_TB19PairedBeacon"

PARAM_PREFIX = "SoY_"
MARKER_FIELDS = {
    "SoY_UnityToolPresent": "present",
    "SoY_UnityToolMajor": "major",
    "SoY_UnityToolMinor": "minor",
    "SoY_UnityToolPatch": "patch",
    "SoY_UnityToolTB": "tb",
    "SoY_UnityToolTBRevision": "tb_revision",
    "SoY_ProtocolVersion": "protocol",
    "SoY_UnitySchemaValid": "schema_valid",
    "SoY_UnityMarkerBeacon": "beacon",
}
MARKER_PARAMETERS = frozenset(MARKER_FIELDS)

# Desktop -> avatar state/feedback parameters. Seeing these does not prove that
# the avatar contains a current Stories-generated gameplay schema.
OUTPUT_ONLY_PARAMETERS = frozenset(
    {
        "SoY_HPPercent",
        "SoY_MPPercent",
        "SoY_HPStage",
        "SoY_DamageReaction",
        "SoY_Damaged",
        "SoY_Healing",
        "SoY_CriticalHP",
        "SoY_KO",
        "SoY_Invulnerable",
        "SoY_Blocked",
        "SoY_BurnActive",
        "SoY_Silenced",
        "SoY_Frozen",
        "SoY_Bound",
        "SoY_Bleeding",
        "SoY_MagicLocked",
        "SoY_MovementLocked",
        "SoY_HealingRejected",
        "SoY_ItemUseResult",
        "SoY_ItemReceiveResult",
    }
)


def _as_bool(value: Any) -> bool:
    if isinstance(value, str):
        return value.strip().lower() in {"1", "true", "yes", "on"}
    try:
        return bool(int(float(value)))
    except (TypeError, ValueError):
        return bool(value)


def _as_int(value: Any) -> int:
    try:
        return int(float(value or 0))
    except (TypeError, ValueError):
        return 0


@dataclass
class UnityAvatarCompatibility:
    """Track the Unity Tool build/protocol marker emitted by the loaded avatar.

    Direct Stories-generated SoY gameplay input fails closed unless Protocol 20
    and a valid TB17 schema marker are observed. Non-SoY external compatibility
    inputs remain available for avatars that do not use the Stories Unity Tool.
    """

    avatar_id: str = ""
    values: dict[str, Any] = field(default_factory=dict)
    saw_protected_input: bool = False
    _logged_blocks: set[str] = field(default_factory=set)
    _paired_beacon: int = 0
    _paired_beacon_at: float = -1.0
    _paired_beacon_alternated: bool = False

    def reset(self, avatar_id: str = "") -> None:
        self.avatar_id = str(avatar_id or "")
        self.values.clear()
        self.saw_protected_input = False
        self._logged_blocks.clear()
        self.reset_paired_feature()

    def reset_paired_feature(self) -> None:
        self._paired_beacon = 0
        self._paired_beacon_at = -1.0
        self._paired_beacon_alternated = False

    def observe_paired_feature(self, value: Any, now: float) -> None:
        if type(value) not in (int, float) or value not in (191, 192):
            self.reset_paired_feature()
            return
        if not self.supports_isolated_native_hits:
            self.reset_paired_feature()
            return
        if self._paired_beacon_at < 0 or not 0 <= now - self._paired_beacon_at <= 6:
            self.reset_paired_feature()
        if value != self._paired_beacon:
            self._paired_beacon_alternated = self._paired_beacon != 0
            self._paired_beacon = int(value)
            self._paired_beacon_at = now

    def paired_feature_ready(self, now: float | None = None) -> bool:
        now = time.monotonic() if now is None else now
        return bool(self.supports_isolated_native_hits and self._paired_beacon_alternated
                    and 0 <= now - self._paired_beacon_at <= 6)

    @staticmethod
    def is_marker_parameter(name: str) -> bool:
        return str(name or "") in MARKER_PARAMETERS

    @staticmethod
    def is_output_only_parameter(name: str) -> bool:
        return str(name or "") in OUTPUT_ONLY_PARAMETERS

    @classmethod
    def is_protected_soy_parameter(cls, name: str) -> bool:
        parameter = str(name or "").strip()
        return bool(
            parameter.startswith(PARAM_PREFIX)
            and parameter not in MARKER_PARAMETERS
            and parameter not in OUTPUT_ONLY_PARAMETERS
        )

    def observe_parameter(self, name: str, value: Any) -> bool:
        field_name = MARKER_FIELDS.get(str(name or ""))
        if not field_name:
            return False
        if field_name in {"present", "schema_valid"}:
            self.values[field_name] = _as_bool(value)
        else:
            self.values[field_name] = _as_int(value)

        # Periodic local beacons recover compatibility even when Desktop starts
        # after VRChat emitted the static marker fields. Protocol 20/TB17 uses
        # 117/118; Protocol 21/TB18 uses 121/122.
        if field_name == "schema_valid" and not self.values[field_name]:
            self.reset_paired_feature()
        if field_name == "beacon" and self.values[field_name] == 0:
            self.reset_paired_feature()
        if field_name == "beacon" and self.values[field_name] in {117, 118, 121, 122}:
            protocol21 = self.values[field_name] in {121, 122}
            # A beacon is a fallback marker, not authoritative revision
            # metadata. Preserve the actual TB18.2 revision if already read
            # from SoY_UnityToolTBRevision. Otherwise fail safely as TB18.0
            # until the complete marker arrives.
            prior_revision = (
                _as_int(self.values.get("tb_revision", 0))
                if protocol21 and _as_int(self.values.get("tb", 0)) == 18
                and _as_int(self.values.get("protocol", 0)) == 21 else 0
            )
            # Preserve explicitly observed TB18+ version/build when the beacon
            # belongs to the same protocol; fallback remains v0.5.10 when unknown.
            explicit = self.core_marker_complete and self.protocol == (21 if protocol21 else 20)
            prior_version = {k: self.values[k] for k in ("major", "minor", "patch", "tb", "tb_revision")} if explicit else {}
            self.values.update(
                {
                    "present": True,
                    "major": 0,
                    "minor": 5,
                    "patch": 10,
                    "tb": 18 if protocol21 else 17,
                    "tb_revision": prior_revision if protocol21 else 5,
                    "protocol": 21 if protocol21 else 20,
                    "schema_valid": True,
                }
            )
            self.values.update(prior_version)
            self._logged_blocks.clear()
        return True

    def note_protected_input(self) -> None:
        self.saw_protected_input = True

    @property
    def marker_complete(self) -> bool:
        return all(
            key in self.values
            for key in ("present", "major", "minor", "patch", "tb", "tb_revision", "protocol", "schema_valid")
        )

    @property
    def core_marker_complete(self) -> bool:
        # SoY_UnityToolPresent is retained as diagnostics/legacy marker data, but
        # VRChat can briefly emit its Bool default before the local parameter
        # driver publishes the marker state. The version/protocol/schema fields
        # are sufficient to prove a current TB17+ authored avatar.
        return all(
            key in self.values
            for key in ("major", "minor", "patch", "tb", "tb_revision", "protocol", "schema_valid")
        )

    @property
    def tool_version(self) -> str:
        if not any(key in self.values for key in ("major", "minor", "patch", "tb")):
            return "Unknown"
        major = _as_int(self.values.get("major"))
        minor = _as_int(self.values.get("minor"))
        patch = _as_int(self.values.get("patch"))
        tb = _as_int(self.values.get("tb"))
        revision = _as_int(self.values.get("tb_revision"))
        build = f"TB{tb}" if tb > 0 else ""
        if build and revision > 0:
            build += f".{revision}"
        suffix = f" {build}" if build else ""
        return f"v{major}.{minor}.{patch}{suffix}"

    @property
    def protocol(self) -> int | None:
        if "protocol" not in self.values:
            return None
        return _as_int(self.values.get("protocol"))

    @property
    def schema_valid(self) -> bool | None:
        if "schema_valid" not in self.values:
            return None
        return bool(self.values.get("schema_valid"))

    @property
    def supports_isolated_native_hits(self) -> bool:
        """Canonical hit priority requires the corrected TB18.2 receiver map."""
        return bool(
            self.compatible and self.protocol == 21
            and _as_int(self.values.get("tb", 0)) >= 18
            and (_as_int(self.values.get("tb", 0)) > 18
                 or _as_int(self.values.get("tb_revision", 0)) >= 2)
        )

    @property
    def supports_npc_contact_intent(self) -> bool:
        tb = _as_int(self.values.get("tb", 0))
        rev = _as_int(self.values.get("tb_revision", 0))
        return bool(self.supports_isolated_native_hits and (tb > 19 or (tb == 19 and rev >= 4)))

    @property
    def status(self) -> str:
        protocol = self.protocol
        if protocol is not None and protocol > MAX_UNITY_PROTOCOL:
            return "update_required_desktop"
        if protocol is not None and protocol < MIN_UNITY_PROTOCOL:
            return "update_required_avatar"
        if self.schema_valid is False:
            return "schema_invalid"
        if self.core_marker_complete:
            tool_tb = _as_int(self.values.get("tb"))
            if protocol == 20 and tool_tb >= 17 and self.schema_valid is True:
                return "compatible"
            if protocol == 21 and tool_tb >= 18 and self.schema_valid is True:
                return "compatible"
            return "update_required_avatar"
        if self.saw_protected_input:
            return "update_required_avatar"
        return "reading_marker"

    @property
    def compatible(self) -> bool:
        return self.status == "compatible"

    def block_reason(self) -> str:
        status = self.status
        if status == "update_required_desktop":
            return (
                f"Avatar uses OSC protocol {self.protocol}; this Desktop supports "
                f"{MIN_UNITY_PROTOCOL}-{MAX_UNITY_PROTOCOL}. Update the OSC Desktop."
            )
        if status == "schema_invalid":
            return (
                f"{self.tool_version} reported an invalid/outdated Stories avatar schema. "
                "Open the current Unity Tool and run Migrate / Validate Avatar."
            )
        if status == "update_required_avatar":
            if self.protocol is not None and self.protocol != MIN_UNITY_PROTOCOL:
                return (
                    f"Stories avatar protocol {self.protocol} is unsupported. Supported protocols are "
                    f"{MIN_UNITY_PROTOCOL}-{MAX_UNITY_PROTOCOL}; use {RECOMMENDED_UNITY_TOOL} for Protocol 21 helpful-item interactions."
                )
            if self.protocol == MIN_UNITY_PROTOCOL and not self.core_marker_complete:
                return (
                    f"Protocol {MIN_UNITY_PROTOCOL} was detected, but the Unity Tool marker is incomplete. "
                    f"Run Safe Repair All / Migrate & Validate with {RECOMMENDED_UNITY_TOOL}, then reload the avatar."
                )
            return (
                "Stories gameplay input arrived without a complete current Unity Tool compatibility marker. "
                f"Migrate/repair the avatar with {RECOMMENDED_UNITY_TOOL}."
            )
        return "Waiting for the Unity Tool compatibility marker."

    def block_notice_due(self, parameter: str) -> bool:
        key = f"{self.status}:{parameter}"
        if key in self._logged_blocks:
            return False
        self._logged_blocks.add(key)
        return True

    def ui_summary(self) -> str:
        status = self.status
        if status == "compatible":
            return f"Unity Tool: {self.tool_version} • Protocol {self.protocol} • Schema valid"
        if status == "update_required_desktop":
            return f"Unity Tool: {self.tool_version} • Protocol {self.protocol} • DESKTOP UPDATE REQUIRED"
        if status == "schema_invalid":
            return f"Unity Tool: {self.tool_version} • Protocol {self.protocol if self.protocol is not None else '—'} • MIGRATION REQUIRED"
        if status == "update_required_avatar":
            proto = self.protocol if self.protocol is not None else "Unknown"
            return f"Unity Tool: {self.tool_version} • Protocol {proto} • AVATAR UPDATE REQUIRED"
        return "Unity Tool: waiting for TB17/Protocol 20 or TB18/Protocol 21 marker"

    def diagnostics_lines(self) -> list[str]:
        status_labels = {
            "compatible": "Supported",
            "reading_marker": "Waiting for marker",
            "update_required_avatar": "Avatar update required",
            "update_required_desktop": "Desktop update required",
            "schema_invalid": "Avatar migration/validation required",
        }
        return [
            f"Unity Tool: {self.tool_version}",
            f"Unity OSC protocol: {self.protocol if self.protocol is not None else 'unknown'} (supported {MIN_UNITY_PROTOCOL}-{MAX_UNITY_PROTOCOL})",
            f"Unity marker present flag: {self.values.get('present', 'unknown')}",
            f"Unity marker beacon: {self.values.get('beacon', 'unknown')}",
            f"Unity schema: {'valid' if self.schema_valid is True else 'invalid' if self.schema_valid is False else 'unknown'}",
            f"Unity compatibility: {status_labels.get(self.status, self.status)}",
            f"TB19 paired contact feature: {'observed' if self.paired_feature_ready() else 'not verified'}",
        ]

