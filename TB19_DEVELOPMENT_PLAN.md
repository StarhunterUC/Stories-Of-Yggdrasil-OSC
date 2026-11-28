# TB19 / Desktop prebuild 15 — phase 1

Baseline: VPS API 0.8.19, Protocol 21, handshake revision 11 (2026-11-28).
Server state fields: osc_release, mixed_npc_session, combat_runtime_id, paired_abilities.allowed/local_guard_ids/helpful_item_ids.
Server pairs /pvp/attempt and /pvp/receipt for melee tiers or spell:<id>/technick:<id>; mixed scope requires current server-issued runtime_id. Helpful item routes remain separate. Status lookup is GET /pvp/status?event_id=...; no new event ID on status query or retry.

This branch only negotiates and displays capabilities, suppresses rejected legacy fields in explicit paired sessions, and holds mixed melee pending runtime-bound routing. Existing non-opt-in sessions remain unchanged. No new avatar parameters or authority are enabled. Do not release until runtime transport, status polling, and actual physical ability attempt path are implemented and tested.

Next: design action intent/approval separately from contact proof (avoid circular gate); select additive TB19 feature marker; local unsynced attempt bus scoped to physical contact, no identity inference, explicit reset and no stale selector. Verify raycast/contact geometry and budget. Test server rejection/expiry, mode change, replay, no duplicate legacy path, guards, helpful items, and two-client VRChat contact behavior.

## Phase III implementation
Mixed opt-in melee attempts/receipts and helpful-item transport now include the exact server-acknowledged runtime generation, bound to the Desktop session, avatar, NPC key/mode and combat-enabled state. Require isolated Protocol 21 contacts; canonical Enemy alignment does not demote mixed receipts. Hold external, stale and transitioning contacts; no legacy fallback. Ordinary sessions retain existing routes. Pending status polling, paired ability transport, avatar authoring, queue invalidation and full in-world validation remain separate work. Do not publish this branch yet.
