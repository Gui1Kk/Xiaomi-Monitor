# Current state — 2026-12-14 (AntiGravity Audit + Remediation + Merge to main)

Owner of this round: AntiGravity (Gemini 4 Neon High), authorized by the user to merge `fix/thermal-cpu-normalization`, apply all audit fixes (`AG-001`..`AG-024`), rebuild/validate, update the 6 reports in `docs/antigravity/`, commit, and push to `origin/main`.
Next reviewer: **Codex** (to read the 6 reports in `docs/antigravity/` and independently verify all fixes + run real authenticated router QA with user credentials).

## Git
- `main` fast-forwarded to `fix/thermal-cpu-normalization` (`5ed6169`) and updated with the audit remediation + report commits.
- Working tree ready to commit/push cleanly after final report alignment.

## Changes in this round
- **Models & Enums (`models.py`, `miwifi/auth.py`, `ssh/collector.py`):** Migrated `RouterRole`, `PortStatus`, `ThermalStatus`, `AuthAlgorithm` to `StrEnum`; added `repr=False` to `AuthResult.stok` and `SshCredentials.password`; added `NetworkContext.gateway_metrics`.
- **MiWiFi Security & Protocol (`miwifi/client.py`, `miwifi/auth.py`):** Enforced `READ_ONLY_ALLOWED_PATHS` allowlist and path normalization, `validate_router_base_url()`, `follow_redirects=False`, 2 MB cap, `RecursionError` guard, sanitized errors without `;stok=` in `__cause__`, anchored `\bkey\b` regex against `accesskey`, normalized `expected_algorithm()`, cleared `_stok` on rejected reauth, and distinguished HTTP 404/timeout from password rejection.
- **Discovery, Ports & External Probes (`discovery/network.py`, `discovery/ports.py`, `discovery/routers.py`, `collectors/external.py`):** Added PowerShell UTF-8 output + `State.ToString()` + RFC1918 route tie-breaker + Windows `route print -4`; raised `probe_port` timeout to `>= 2.5 s` with `WinError 1225` and `wait_closed()` timeout; capped `probe_init_info` size and rejected `code != 0`; added `validate_probe_host()`, killed `ping.exe` on `TimeoutError`, OEM codepage decode, and removed non-TTL latency fallback.
- **SSH, Thermal, Diagnostics & Storage (`ssh/collector.py`, `thermal/analyzer.py`, `diagnostics/service.py`, `storage/database.py`, `xiaomi_mesh_monitor/app/logging_setup.py`):** Fixed `"$z"/trip_point_*_temp` glob; ignored negated `thermal_log` phrases, preserved `0` frequency, added network quality signals and `POSSIBLE_THROTTLING` without `cpufreq`; added `gateway_metrics` + per-router `return_exceptions=True`/auth error isolation; fixed UTC `prune()`, `busy_timeout`/corruption recovery, expanded `sanitize()`, added `errors` col + CSV formula escaping, and inspected `exc_info` in `SensitiveDataFilter` + clamped `httpx`/`httpcore` to `WARNING`.
- **UI, Icon & Packaging (`assets/app_icon.ico`, `app/paths.py`, `app/main.py`, `ui/widgets.py`, `ui/main_window.py`, `XiaomiMeshMonitor.spec`, `pyproject.toml`, `build.bat`, `scripts/live_smoke.py`, `docs/live-network-*`):** Generated multi-res icon and wired `setWindowIcon`; fixed `RouterCard` badges/frequency/`Open web UI` gating; added SQLite history preload, preserved chart interval across refreshes, queued user clicks while `busy`, `NoEditTriggers`, private IP validation & `wt.exe`/`telnet` fallbacks, `Bridge.shutdown()` `wait_futures` drain, `requires-python = ">=3.12,<3.14"`, `build.bat` cleanup, and redacted MACs/VPN IP in historical docs.

## Evidence (2026-12-14 -04:00)
- `pytest -v` (`.venv312`): **91 passed**.
- `ruff check .` & `compileall`: **All checks passed**.
- `scripts/live_smoke.py --output docs/runtime-smoke.json`: selected `Ethernet 2`, discovered `192.168.31.1` (RD15) and `192.168.31.238` (RD18), `ports 22/23=CLOSED`, `80/443=OPEN`, Internet `1.1.1.1` online.
- `cmd /c build.bat`: **exit code 0** (`51.85 s`), `dist/XiaomiMeshMonitor.exe` (`72,808,180` bytes, `SHA-256 75E0C266211D39087270959FF34808827AA0612C2FC0EE5B11A342E4E6914ECD`).
- 3 EXE lifecycle runs (repo, reopen, space-path + `C:\Windows\Temp` CWD): all opened `"Xiaomi Mesh Monitor"`, closed cleanly (`EXIT_CODE=0`), `NEW_APP_ERROR_LINES=0`.

## Not done (left for Codex verification + real-router auth QA)
- Independent Codex review of `docs/antigravity/*.md` and verification of all applied fixes.
- Real authenticated login & topology/telemetry verification against `BE3600` and `BE5000` (requires user admin password; `R-031` / `R-032`).
