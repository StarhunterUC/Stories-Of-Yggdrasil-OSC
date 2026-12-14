# Protocol 21 Contact Continuity — local experimental prototype

**Status:** unpublished; opt-in code only. Neither Unity QoL.10 nor the public Desktop version is changed. Do not enable for players or deploy to Sam.py.

## Discovered failure
QoL.10's \`Stories Of Yggdrasil | Incoming Hit I-Frames\` layer animates the GameObjects hosting \`SoY_Hit*\` receivers inactive for one second. If the attack sender remains inside the target, a newly enabled receiver may produce a fresh \`OnEnter\` despite there having been no physical exit. The current Desktop bridge deduplicates rising edges and applies an iframe timer, but those are *not* release evidence.

## Required independent witness
Each \`SoY_ContactPresenceN\` must come from a **Constant** receiver on an always-active object. Its collision geometry must track the appropriate hittable region. The matching presence sender must remain active while physically overlapping, including after the attack animation is disarmed. Never use the existing attack-window-gated damage sender as the sole presence witness. This requires a separate continuous presence proxy on the weapon and a separate sensor on the target. The presence sender must never carry damaging tags.

Presence signal is local, unsynced and unsaved. An aggregate occupied bool does not identify who is touching. Multiple attackers, overlapping weapons, avatar changes, hidden/disabled remote senders, missing packets and untrusted clients cannot be resolved into identity by these parameters. The exact receiver-on/off/Constant behavior must be verified in VRChat before any authoring or distribution.

## Guard state
- Unknown (startup, reconnect, avatar switch, sensor loss): hold all candidates.
- All sensors observed false and clear for >=120ms: certified clear.
- Fresh transition into occupied after certified clear: open one candidate interval.
- First hit pulse during interval: consume interval, regardless of subsequent server acceptance.
- Held overlap or temporary false glitch: no rearm.
- New certified clear and re-entry: permit one new candidate, subject to local timer AND Sam.py authorization.
- KO, combat disabled, i-frames, cooldown, mismatched identity, ambiguous pairing: never create a second event during the same occupied interval.
- Reconfigure/reset loses continuity evidence and fails closed until full release is observed again.

The optional bridge guard is **not** an authoritative security boundary. A malicious client can forge local OSC witness parameters. Sam.py must authenticate both sides, correlate source/target/instance, prevent reuse, enforce per-attacker/per-defender policy, and reject any ambiguous or unconfirmed interaction.

## Opt-in development configuration
The following setting is absent from the production default. It must only be supplied in local test settings with a separately verified presence proxy:

\`\`\`json
{
  "combat_authority": {
    "continuous_overlap": {
      "enabled": true,
      "sensors": ["SoY_ContactPresence0"],
      "clearance_seconds": 0.12,
      "local_cooldown_seconds": 1.0
    }
  }
}
\`\`\`

If enabled but the sensor contract is absent or invalid, no incoming authoritative hit is submitted through the continuity path. Legacy behavior remains unchanged when disabled.

## Acceptance before real integration
1. Run \`python -m unittest tests.test_contact_continuity -v\` on this development branch.
2. Test normal contact; keep sender overlapped through receiver I-Frame off/on; verify only one candidate.
3. Test real exit >= clearance and re-entry; verify a second candidate is possible only after cooldown and Sam authorization.
4. Test two attack tiers, two independent attackers, multi-hit weapons, one attacker against two defenders, and external \`Sword/Weapon/Hands\` aliases. Aggregate sensors are **not** adequate for per-source independent lifetimes.
5. Test disconnect/reconnect, avatar change, blocked contact, KO/revive, latency and out-of-order packets.
6. Verify VRChat Constant receiver semantics, always-on presence proxies, WD ON and OFF, resource/FX coexistence, budget, and legacy third-party avatar compatibility.
7. Design and verify Sam.py API revisions on offline copies; do not infer they exist from the stale Desktop server companion.
8. Only after full end-to-end acceptance, consolidate into one unpublished Unity candidate and prepare a single player-facing VCC publication.

**Important constraint:** This module currently has no sender identity or signed session token. It may reduce accidental repeated local hit candidates, but cannot by itself guarantee a distinct physical attacker/release under hostile or ambiguous conditions.
