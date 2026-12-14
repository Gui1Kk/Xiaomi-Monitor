# Registro de Alterações (`CHANGES.md`)

**Escopo:**
- **Fases 0–7 (Auditoria independente inicial sobre `main` @ `5b7c5c4`):** Somente leitura fora de `docs/antigravity/`; criados apenas os 6 relatórios obrigatórios.
- **Fase 8 (Autorização explícita do usuário em `2026-12-14T00:49:30-04:00`):** Mesclagem via `git merge --ff-only fix/thermal-cpu-normalization` (`5ed6169`), aplicação de todas as correções de `AG-001`..`AG-024` + `Bridge.shutdown()` + `assets/app_icon.ico`, expansão dos testes, reconstrução do EXE, atualização da documentação/relatórios e preparo para revisão independente final pelo **Codex**.

## 1. Arquivos Criados/Modificados na Fase 8 (Código, Ícone, Build e Testes)

| Arquivo | Ação | Motivo |
|---|---|---|
| `models.py` | Modificado | Migração de `RouterRole`, `PortStatus`, `ThermalStatus` para `StrEnum` (`AG-005`); adição de `NetworkContext.gateway_metrics` (`AG-008`) |
| `miwifi/auth.py` | Modificado | `AuthAlgorithm(StrEnum)`, `AuthResult.stok` `repr=False`, `validate_router_base_url`, `\bkey\b` contra `accesskey`, normalização `expected_algorithm`, `follow_redirects=False`, distinção HTTP 404/timeout (`AG-009`, `AG-011`, `AG-019`, `AG-024`) |
| `miwifi/client.py` | Modificado | `READ_ONLY_ALLOWED_PATHS` + `normalize_read_only_path`, `validate_router_base_url`, `follow_redirects=False`, limite 2 MB + `RecursionError`, remoção de `;stok=` em `__cause__`, limpeza de `_stok` em falha (`AG-002`, `AG-003`, `AG-011`, `AG-019`) |
| `discovery/network.py` | Modificado | UTF-8 no PowerShell, `State.ToString()`, tie-breaker RFC1918 em rotas default, `route print -4` no fallback Windows (`AG-004`, `AG-017`) |
| `discovery/ports.py` | Modificado | Timeout `2,5 s`, `winerror == 1225` (`CLOSED`), timeout em `wait_closed()` (`AG-013`) |
| `discovery/routers.py` | Modificado | Rejeição de `code != 0` em `_is_xiaomi_info`, limite 1 MB + `RecursionError` em `probe_init_info` (`AG-019`) |
| `collectors/external.py` | Modificado | `validate_probe_host`, `process.kill()`/`wait()` em `TimeoutError`, decode OEM no Windows, remoção de fallback sem `TTL=` em `parse_ping_output` (`AG-011`, `AG-017`) |
| `ssh/collector.py` | Modificado | Correção de glob `"$z"/trip_point_*_temp` e `SshCredentials.password` `repr=False` (`AG-007`, `AG-019`) |
| `thermal/analyzer.py` | Modificado | `_first_number` sem coerção falsy de `0`, ignorar negações em `thermal_log`, exigir `temperature_c` para `HOT`, sinais de qualidade de rede, `POSSIBLE_THROTTLING` sem `cpufreq` (`AG-012`) |
| `storage/database.py` | Modificado | Expansão de `_SENSITIVE_KEY` e `sanitize()`, `prune()` em UTC, `PRAGMA busy_timeout=5000` + recuperação de DB corrompido, coluna `errors` e escape de fórmula em CSV (`AG-015`, `AG-021`) |
| `diagnostics/service.py` | Modificado | Coleta separada `gateway_metrics`, `probe_ports >= 2,5 s`, `return_exceptions=True` + isolamento de auth em `refresh()`, remoção de `_deep_value`, `_csv_safe` + `errors` no CSV (`AG-008`, `AG-013`, `AG-014`, `AG-021`, `AG-023`) |
| `xiaomi_mesh_monitor/app/logging_setup.py` | Modificado | `SensitiveDataFilter` inspecionando `exc_info`/`exc_text` + clamp `WARNING` em `httpx`/`httpcore` (`AG-002`, `AG-016`) |
| `xiaomi_mesh_monitor/app/paths.py` | Modificado | Helper `resource_path` utilizando `is_frozen()` para assets empacotados (`AG-023`) |
| `xiaomi_mesh_monitor/app/main.py` | Modificado | Carregamento de `assets/app_icon.ico` com `setWindowIcon` na aplicação e janela (`AG-023`) |
| `xiaomi_mesh_monitor/ui/widgets.py` | Modificado | `display()` desempacotando `Enum`/`bool`, `_format_frequency()`, badges `ONLINE/OFFLINE` + contagem de erros, gating de `Open web UI` (`AG-001`, `AG-005`, `AG-018`, `AG-020`) |
| `xiaomi_mesh_monitor/ui/main_window.py` | Modificado | Pré-carga SQLite no init, preservação de `_history_window_seconds`, fila de ações `_run_or_queue`/`_drain_queued_action`, `NoEditTriggers`, validação IPv4 privada + HTTPS + fallback `wt.exe`/`telnet`, drenagem `wait_futures` em `Bridge.shutdown()`, alertas corrigidos e filtros de export (`AG-005`, `AG-010`, `AG-014`, `AG-018`, `AG-020`, `AG-023`) |
| `assets/app_icon.ico` | Criado | Ícone multi-resolução (16/32/48/64/256 px) do aplicativo Windows (`AG-023`) |
| `XiaomiMeshMonitor.spec`, `pyproject.toml`, `build.bat` | Modificado | Inclusão de ícone/hiddenimports, `requires-python = ">=3.12,<3.14"`, limpeza de `dist\XiaomiMeshMonitorDir` (`AG-022`, `AG-023`) |
| `scripts/live_smoke.py` | Modificado | Inclusão da raiz do repo no `sys.path` para execução direta (`AG-021`) |
| `tests/test_core.py` | Modificado | Ajuste do caminho de teste de `code 500` para endpoint allowlisted `/api/xqsystem/status` (`AG-003`) |
| `tests/test_antigravity_fixes.py` | Criado | 15 testes de regressão cobrindo `AG-001`..`AG-024` (`AG-022`) |

## 2. Documentação, Memória e Relatórios de Auditoria Atualizados

| Arquivo | Ação | Motivo |
|---|---|---|
| `docs/live-network-evidence.json`, `docs/live-network-report.md` | Modificado | Redação de endereços MAC reais e IPv4 de VPN (`AG-024`) |
| `docs/runtime-smoke.json` | Atualizado | Evidência live atual de `2026-12-14` (`Ethernet 2`, `RD15` + `RD18`, `22/23 CLOSED`, `80/443 OPEN`, Internet `1.1.1.1`) com DNS EUI-64 mascarado |
| `docs/IMPLEMENTATION_REPORT.md`, `docs/REQUIREMENTS_EVIDENCE_MATRIX.md`, `.ai-memory/CURRENT_STATE.md` | Atualizados | Alinhamento com código mesclado, 91 testes, novo EXE (`SHA-256 75E0C266...`) e próximos passos para Codex |
| `docs/antigravity/{COORDINATION,FILES_REVIEWED,TEST_REPORT,FINDINGS,CHANGES,FINAL_VERDICT}.md` | Criados/Atualizados | Registro completo da auditoria e das correções aplicadas para verificação final do Codex |

## 3. Artefatos Efêmeros / Gitignored

- `dist/XiaomiMeshMonitor.exe` reconstruído via `cmd /c build.bat` (`72.808.180` bytes, `SHA-256 75E0C266211D39087270959FF34808827AA0612C2FC0EE5B11A342E4E6914ECD`); `dist/XiaomiMeshMonitorDir/` antigo removido pelo próprio `build.bat`.
- `%TEMP%\Xiaomi Audit Path Test` e `%TEMP%\xiaomi_audit_stdio` criados e removidos integralmente após os testes.
