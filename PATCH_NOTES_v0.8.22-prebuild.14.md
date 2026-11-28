# v0.8.22-prebuild.14 — Updater Reliability & Recovery

- Validate ZIP paths, Windows case conflicts, parent file/directory collisions, links, metadata and CRC before shutdown.
- Use attempt-local progress checkpoints and extraction; transient I/O retries and nonfatal progress telemetry.
- Back up overwritten files and verify hashes before copying; maintain a rollback journal, verify every new file, restore on failure, retain the previous touched files and recover interrupted transactions on the next update.
- Record operation and entry on worker failure, retain last progress, per-install logs and OneDrive warning.
- Clean current temporary files and narrowly matched legacy staging folders older than seven days; retain recovery data when rollback is incomplete.
- Offer same-version repair on the selected release channel. AppData configuration is not changed by the installer.
- File-level rollback is not an atomic directory swap; unrelated files and obsolete runtime files are retained. Multiple-install detection and manual rollback UI are not included.
- No changes to combat, Sam.py, Unity or Protocol 21. The first upgrade to this version still uses the old installed updater.
