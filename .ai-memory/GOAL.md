# GOAL — Xiaomi Mesh Monitor 0.1.0 delivery

Objective: ship a working, read-only Windows monitor and thermal diagnostics EXE for Xiaomi Mesh
routers, reviewed by Codex and audited by AntiGravity. Gates and roles: `docs/GOAL_ORCHESTRATION.md`.
Current evidence: `CURRENT_STATE.md`.

## Gate status (2026-12-14)
| Gate | Status | Evidence / owner |
|---|---|---|
| 1. Functional correctness | Done by Claude Code, awaiting review | 76/76 pytest, fixes in CURRENT_STATE |
| 2. Integration | Done by Claude Code, awaiting review | full suite + ruff clean; Astra review pending (Codex) |
| 3. Artifact | Done (rerun build.bat with app closed) | Fluent UI EXE `3968aca8…`, tests 76/76 in build.bat |
| 4. Real QA | Pending | user + Codex: discovery, manual safe login, MAIN/NODE metrics |
| 5. Delivery | Partial | commits `099ba61`, `115a903` on `fix/thermal-cpu-normalization`; push/PR need authorization |
| 6. AntiGravity | Pending | external audit, reserved to Sol |

## Acceptance criteria
- `build.bat` passes from a clean `.venv312` (tests + PyInstaller).
- App opens, discovers routers, logs in manually without persisting secrets, stays read-only.
- Missing metrics show as unknown with a technical reason, never stale or invented values.
- CPU is always a percentage (0–100); thermal events require explicit evidence.
- Independent Astra review returns APPROVED; AntiGravity external approval closes the global goal.
