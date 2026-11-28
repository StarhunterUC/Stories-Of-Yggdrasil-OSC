# Desktop v0.8.22-prebuild.15 — TB19 experimental test channel

Test Builds only. Stable untouched. API 0.8.19 / protocol 21 / revision 11.

Adds mixed runtime routing, exact-ID paired spell/technick prototype transport, read-only terminal status polling, stale queued contact guards, feature beacon verification and source audit fixes. Paired ability feature is disabled by default and requires explicit developer opt-in, current server runtime, staff-authorized mixed session and validated Unity feature beacon. Existing action gates remain local. No paired raycasts or automatic avatar migration. Actual multiplayer validation pending.

Use a separate test profile and duplicate Unity project; see included TB19_TEST_CHECKLIST.md. The normal updater replaces the installed executable; it does not isolate the existing AppData configuration. Do not enable experimental combat on live player profiles without staff authorization. No VPS changes.
