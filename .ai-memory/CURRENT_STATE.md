# Current state — 2026-12-14 (Claude Code handoff)

Owner of this round: Claude Code (Opus 5.5), by user instruction. Next reviewers: Codex and AntiGravity.
Goal and acceptance criteria: `GOAL.md`. Policy: `docs/GOAL_ORCHESTRATION.md`.

## Git
- Branch `main`, base HEAD `5b7c5c4`, single worktree. Nothing committed in this round.
- Previous Codex WIP (28 modified + 13 new files) preserved untouched except the fixes below.

## Changes in this round
- `xiaomi_mesh_monitor/app/thermal_experiments.py`: `_normalize_cpu_load_percent` crashed on
  `math.isfinite(None)` when the value was missing; now returns `None` (unknown stays unknown).
- `ssh/collector.py`:
  - CPU fallback: when `/proc/stat` deltas are unavailable, `cpu_load_percent` = 1-minute
    loadavg / core count from `/proc/cpuinfo`, capped at 100 (`cpu_load` alias kept as ratio).
  - Thermal parsing accepts output without `ZONE:` headers as one implicit zone.
- `diagnostics/service.py`: `# noqa: BLE001` on the intentional shutdown `BaseException` catch
  (re-raised in `BaseExceptionGroup`).

## Evidence
- `pytest`: 76 passed (`.venv312`, Python 3.12.14, `QT_QPA_PLATFORM=offscreen`).
- `ruff check .`: all checks passed.
- EXE rebuilt after last change: `dist/XiaomiMeshMonitor.exe`, 70502509 bytes,
  SHA256 `3f9f0ed3c05a01fe880f60e38821ac1b6083b0325629b5c864bb39967d03331f`.
  Launched and stayed alive 8 s, then closed. No router access in this round.

## Not done (left for Codex / AntiGravity)
- Independent adversarial gate review (Astra) of the full WIP diff.
- Real authenticated QA against MAIN/NODE routers (gate 4).
- AntiGravity external audit (reserved to Sol).
- Commit/push (needs user authorization).
