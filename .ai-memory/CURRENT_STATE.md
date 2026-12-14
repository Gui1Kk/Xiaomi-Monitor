# Current state — 2026-12-14 (Claude Code handoff)

Owner of this round: Claude Code (Opus 5.5), by user instruction. Next reviewers: Codex and AntiGravity.
Goal and acceptance criteria: `GOAL.md`. Policy: `docs/GOAL_ORCHESTRATION.md`.

## Git
- Branch `fix/thermal-cpu-normalization` (from `main` @ `5b7c5c4`), not pushed, tree clean.
- `099ba61` Harden monitor and fix thermal/CPU normalization (includes previous Codex WIP).
- `115a903` Migrate UI to Fluent Windows 11 and hide console flashes.

## Changes in this round
- `xiaomi_mesh_monitor/app/thermal_experiments.py`: `_normalize_cpu_load_percent` crashed on
  `math.isfinite(None)` when the value was missing; now returns `None` (unknown stays unknown).
- `ssh/collector.py`:
  - CPU fallback: when `/proc/stat` deltas are unavailable, `cpu_load_percent` = 1-minute
    loadavg / core count from `/proc/cpuinfo`, capped at 100 (`cpu_load` alias kept as ratio).
  - Thermal parsing accepts output without `ZONE:` headers as one implicit zone.
- `diagnostics/service.py`: `# noqa: BLE001` on the intentional shutdown `BaseException` catch.
- `collectors/external.py`, `discovery/network.py`: subprocesses run with `CREATE_NO_WINDOW`,
  so the windowed EXE no longer flashes console windows (ping, discovery commands).
- UI migrated to PySide6-Fluent-Widgets 1.11.3 (GPLv3, non-commercial use; user chose it):
  `MainWindow` is a `FluentWindow` (Mica, sidebar: Dashboard, History, Diagnostics, Thermal A/B,
  Settings), `RouterCard` is an `ElevatedCardWidget`, `StatusLine` keeps the `statusBar()` API,
  `theme.apply_theme()` sets dark theme + Xiaomi orange. Export JSON/CSV/TXT moved from the old
  File menu to the Diagnostics page. Service/Bridge logic unchanged.

## Evidence
- `build.bat` (`.venv312`, Python 3.12.14): pip install OK, `pytest` 76 passed; the final
  PyInstaller copy failed only with `PermissionError` because the user had the EXE open.
- Standalone PyInstaller build from `115a903` sources: `dist/XiaomiMeshMonitor.exe`,
  72949974 bytes, SHA256 `3968aca80e840fe9c706842242fc1585b37150923aa524d74e328c29c924aa65`.
  Launched and stayed alive 8 s. No router access by Claude Code in this round.
- `ruff check .`: all checks passed. `ruff format --check` reports pre-existing drift in many
  files (not reformatted on purpose).

## Not done (left for user / Codex / AntiGravity)
- User re-ran `build.bat`: passed at 00:20, EXE 72820813 bytes, SHA256 starts `dcc5d92ddbf0fe1b`.
- User rejected the UI/UX (confusing, no icon, slow login and discovery, missing data).
  Full review brief for Codex: `docs/CODEX_FULL_REVIEW_PROMPT.md`.
- Visual review of the Fluent UI (no screenshot verification done).
- Independent adversarial gate review (Astra) of both commits.
- Real authenticated QA against MAIN/NODE routers (gate 4).
- Push + PR to `main` (needs user authorization).
- AntiGravity external audit (reserved to Sol).
