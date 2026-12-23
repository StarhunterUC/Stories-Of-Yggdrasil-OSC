# v0.8.22-prebuild.16 — Experimental NPC Contact preview

**Test Builds channel only. Not a stable release.** Published for Unity/VRChat acceptance testing; source and Windows regression tests passed on the artifact candidate, but physical Contact identity and damage acceptance are not yet verified.

- Dedicated TB19.4 NPC melee intent and four Contact tiers.
- Reject missing, unregistered, conflicting or ambiguous NPC source identities. No automatic PvP fallback and no local HP fallback.
- Preserve authoritative hit receipts, repeated Contact suppression, and existing normal combat routing.
- Compatible with Sam v2.2.4 / OSC API 0.8.19 and Unity QoL.11 (Protocol 21).
- Normal updater package uses the existing profile and pairing. It does not include the private development launcher or isolation marker.

## Before testing

Install Unity QoL.11 via the existing VCC preview feed into a duplicate project. Back up FX/menu/parameter assets; run Install / Repair NPC Mode Contacts and verify clean Unity compilation. NPC Mode defaults off. Keep the DM gate closed until an isolated staff test has been arranged. A registered mapping by itself does not establish remote sender identity; a raw Contact Bool only conveys intent/tier. If independent fresh source identity is missing, the expected result is a hold with no damage.

Verify closed gate, registered hit with resolved identity, sustained overlap/replay, fresh second hit, unregistered/ambiguous source holds and legacy player combat. Use authorized QA characters and do not retry uncertain results. Stable releases are unchanged. Downgrade using the previous known-good preview package if needed.
