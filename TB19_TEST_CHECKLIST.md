# TB19 controlled test build (not a release)

Use a separate Windows test profile / duplicated Unity project. Do not run the production Desktop simultaneously (OSC ports conflict). Keep production AppData untouched: start Desktop using Launch-TB19-Test.cmd, which sets a separate APPDATA root for this process and children. Pair only an approved test character/device. Staff must explicitly authorize a mixed paired-ability session; no live player tests without consent. The experimental setting combat_authority.tb19_experimental_paired_contacts remains false by default. Enable only in the test profile after pairing and Unity feature publication. Do not use updater or Repair during prototype testing.

1. Verify clean launch and ordinary TB18.2 behavior, no experimental activation.
2. Duplicate avatar/project, compile Unity tool, ordinary validate, author both prototypes and publish the feature.
3. Check 191/192 heartbeat, exact low/high pulses, direct contact geometry, no self contact, no duplicate legacy execution.
4. Test both directions of melee Player/NPC and supported abilities in staff test session. Fire, 1000 Needles, Cure, First Aid, Raise, Protect, Silence; check authoritative MP/recast, rejection and expiry. Check overlapping distinct IDs, multiple targets, KO caster, non-mixed and unapproved roster, avatar/profile switch and reconnect.
5. Verify receipt and attempt terminal feedback, uncertain response no replay, no stale queue contact, helpful item self/other, Guard and reflect.
6. Inspect custom FX, Write Defaults, FaceEmo, parameter budget, healing/KO FX and existing raycasts. Raycast paired effects are NOT supported.
7. Record actual results and logs with tokens redacted. No production release until Unity compilation and two-client behavior pass.

Known limits: local OSC is not cryptographic proof of contact; server pairing/roster remains authority. Queue invalidation is before dispatch, not cancellation of in-flight HTTP. Existing local action gates unchanged. Feature publisher only covers direct contacts. No automatic migration. Test artifacts are not GitHub releases.
