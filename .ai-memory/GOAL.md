# GOAL — Xiaomi Mesh Monitor 0.1.0 delivery

Objective: ship a working, read-only Windows monitor and thermal diagnostics EXE for Xiaomi Mesh
routers, reviewed by Codex and audited by AntiGravity. Gates and roles: `docs/GOAL_ORCHESTRATION.md`.
Current evidence: `CURRENT_STATE.md`.

## Gate status (2026-12-28)
| Gate | Status | Evidence / owner |
|---|---|---|
| 1. Functional correctness | Done by Claude Code | 124 tests, ruff clean |
| 2. Integration | Done by Claude Code, Codex review pending | full suite, live read-only discovery |
| 3. Artifact | Done | `build.bat` with tests; EXE opened on the real network |
| 4. Real QA | Partial | discovery and MAIN/NODE proven live; real login pending (user) |
| 5. Delivery | Done | pull request #2 and the redesign pull request |
| 6. AntiGravity | Pending for this round | external audit, reserved to Sol |

## Acceptance criteria
- `build.bat` passes from a clean `.venv312` (tests + PyInstaller).
- App opens, discovers routers, logs in without persisting secrets unless the user ticks "Lembrar senha", stays read-only.
- Missing metrics show as unknown with a technical reason, never stale or invented values.
- CPU is always a percentage (0–100); thermal events require explicit evidence.
- Independent Astra review returns APPROVED; AntiGravity external approval closes the global goal.
