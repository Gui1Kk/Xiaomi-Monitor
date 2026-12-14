# Relatório de Testes, Build, Lifecycle e Supply Chain (`TEST_REPORT.md`)

**Repositório:** `c:\Users\guiga\Documents\Xiaomi-Monitor`
**Branch:** `main` (mesclada com `fix/thermal-cpu-normalization` @ `5ed6169` + correções da auditoria `AG-001`..`AG-024`)
**Data / Fuso:** 2026-12-14 (`-04:00`)

> **Nota de rastreabilidade:** Este relatório preserva o histórico das duas passagens: (1) auditoria inicial sobre `main` @ `5b7c5c4` (quando 18 requisitos falharam e resultaram em `FINAL_VERDICT=RETURN_TO_CODEX`) e (2) validação pós-remediação (Fase 8, autorizada pelo usuário) para revisão independente final pelo **Codex**.

---

## 1. Ambiente Sanitizado

| Componente | Versão / Estado Observado | Observação |
|---|---|---|
| Sistema Operacional | `Microsoft Windows NT 10.0.26300.0` (Windows 11) | Host real com `Ethernet 2` + `Radmin VPN` |
| Python (`.venv312` — alvo do `build.bat`) | `Python 3.12.14` | `PySide6 6.8.3`, `PySide6-Fluent-Widgets 1.11.3`, `PyInstaller 6.22.3`, `pytest 9.1.1`, `ruff 0.16.8`, `httpx 0.28.1`, `paramiko 5.0.0`, `pyqtgraph 0.14.0`, `numpy 2.5.3`, `psutil 7.2.2`, `platformdirs 4.11.10` |
| Python (`.venv` / sistema) | `Python 3.14.2` | `requires-python = ">=3.12,<3.14"` atualizado no `pyproject.toml` para refletir compatibilidade real de `PySide6==6.8.3` |
| Scanners externos (`pip-audit`, `bandit`, `safety`, `gitleaks`, `trufflehog`, `semgrep`, `mypy`, `pyright`) | **Ausentes** | Verificado no runtime (`global=False`, `venv=False`); não foram inventados resultados |

---

## 2. Matriz Requisito-Evidência Pós-Remediação (`R-001` a `R-034`)

**Contagem atual pós-correções:** `PASS = 23`, `FAIL = 0`, `PARTIAL = 9`, `BLOCKED = 2`, `NOT RUN = 0` (34 requisitos).
*(Na auditoria inicial pré-remediação sobre `5b7c5c4`, a contagem era `PASS = 2, FAIL = 18, PARTIAL = 12, BLOCKED = 2, NOT RUN = 0`.)*

| ID | Requisito/cenário | Implementação | Método de verificação | Tipo de evidência | Resultado atual | Artefato/comando | Limitação / status |
|---|---|---|---|---|---|---|---|
| R-001 | Descobrir adaptador, IPv4, máscara/prefixo, subnet, gateway, rotas, DNS e ARP/vizinhos sem sweep | `discovery/network.py:discover_network` | execução live + teste unitário | real + simulado | **PASS** | `scripts/live_smoke.py`, `tests/test_antigravity_fixes.py`, `tests/test_network_identity.py` | Selecionou `Ethernet 2` mesmo com `Radmin VPN` ativo (`AG-004`, `AG-017` corrigidos) |
| R-002 | Priorizar gateway, vizinhos, API Xiaomi e topologia Mesh antes de scan limitado | `discovery/routers.py`, `diagnostics/service.py` | testes + live | real + simulado | **PASS** | `tests/test_candidates.py`, `tests/test_discovery_hardening.py`, `docs/runtime-smoke.json` | Expansão por topologia implementada e testada (`AG-006` corrigido) |
| R-003 | Filtrar multicast, broadcast, loopback, link-local, self e fora da subnet | `discovery/routers.py:candidate_hosts,discover_routers` | testes unitários/negativos | simulado | **PASS** | `tests/test_candidates.py`, `tests/test_discovery_hardening.py` | `valid_host()` e `_valid_lan_ipv4()` cobrem fallback e `manual_hosts` (`AG-011` corrigido) |
| R-004 | Testar variantes `init_info` em HTTP/HTTPS com timeouts curtos e tratar JSON inválido/timeout | `discovery/routers.py:probe_init_info` | testes + live | real + simulado | **PARTIAL** | `tests/test_core.py`, `docs/runtime-smoke.json` | Live OK para ambos os roteadores; UI ainda não destaca aviso visual de TLS `verify=False` |
| R-005 | Identificar roteadores por respostas reais (modelo/revisão/firmware) | `diagnostics/service.py:extract_identity`, `discovery/routers.py` | live + unitário | real + simulado | **PARTIAL** | `docs/runtime-smoke.json`, `tests/test_core.py`, `tests/test_antigravity_fixes.py` | `RD15` e `RD18` identificados sem auth; campos pós-login pendentes de QA real |
| R-006 | Não classificar BE5000 como MAIN só por conexão direta, gateway, hostname ou MAC | `discovery/routers.py:classify_router` | teste unitário + live | real + simulado | **PASS** | `tests/test_core.py`, `docs/runtime-smoke.json` | `child_router=0` permanece `UNKNOWN` |
| R-007 | Distinguir MAIN/CONTROLLER de MESH NODE por evidência de API/topologia | `discovery/routers.py:classify_router` | testes simulados | simulado | **PARTIAL** | `tests/test_topology_cpu.py`, `tests/test_antigravity_fixes.py` | Corrigido em simulação (`AG-006`), pendente confirmação live autenticada (`R-031`) |
| R-008 | Descobrir futuros nós Mesh sem alterar código | `discovery/routers.py`, `diagnostics/service.py` | testes simulados | simulado | **PARTIAL** | `tests/test_discovery_hardening.py`, `tests/test_candidates.py` | Lógica integrada e testada; pendente exercício com topologia real autenticada |
| R-009 | Solicitar só senha admin (nunca `stok` manual) e SHA1/SHA256 com no máximo 1 fallback | `miwifi/auth.py`, `ui/main_window.py` | testes unitários | simulado | **PARTIAL** | `tests/test_core.py`, `tests/test_auth_nonce.py`, `tests/test_antigravity_fixes.py` | Regex `key`, `nonce` e `expected_algorithm` corrigidos; login real pendente (`R-031`) |
| R-010 | Nunca gravar senha, cookie, `stok`, credencial SSH ou hash em arquivo, relatório ou log | `miwifi/client.py`, `logging_setup.py`, `storage/database.py`, `thermal_experiments.py` | testes negativos + scan | simulado + real | **PASS** | `tests/test_antigravity_fixes.py`, `tests/test_storage_bounds.py`, scan em logs/docs | `exc_info`, `__cause__`, `ThermalExperimentStore`, `show_raw` e docs redigidos (`AG-002`, `AG-015`, `AG-024`) |
| R-011 | Renovar sessão expirada com segurança e distinguir senha errada, timeout, offline e 404 | `miwifi/client.py`, `miwifi/auth.py` | testes unitários | simulado | **PARTIAL** | `tests/test_core.py`, `tests/test_lifecycle_hardening.py`, `tests/test_antigravity_fixes.py` | Single-flight + distinção 404/timeout corrigidos (`AG-009`); renovação 401 real pendente (`R-031`) |
| R-012 | Collectors independentes, tolerantes a falhas e read-only por construção/allowlist | `collectors/api.py`, `miwifi/client.py`, `diagnostics/service.py` | testes negativos | simulado | **PASS** | `tests/test_antigravity_fixes.py`, `tests/test_core.py`, `tests/test_lifecycle_hardening.py` | `READ_ONLY_ALLOWED_PATHS` rejeita `reboot`/`set_*`/`wifi_detail_all` antes da rede (`AG-003`) |
| R-013 | Representar dado ausente como `UNAVAILABLE`/`N/A` sem virar zero e preservar zero legítimo | `models.py`, `collectors/api.py`, `ui/widgets.py`, `thermal/analyzer.py` | testes + Qt UI | simulado | **PASS** | `tests/test_core.py`, `tests/test_topology_cpu.py`, `tests/test_antigravity_fixes.py` | Chaves canônicas, `_format_frequency()` e `StrEnum` alinhados (`AG-001`, `AG-005`) |
| R-014 | Coletar apenas o que firmware expõe sem endpoints de credenciais por padrão | `collectors/api.py`, `miwifi/client.py` | testes + review | simulado/review | **PASS** | `tests/test_core.py`, `tests/test_topology_cpu.py`, `tests/test_antigravity_fixes.py` | Allowlist bloqueia rotas sensíveis mesmo em chamadas diretas (`AG-003`) |
| R-015 | Detectar passivamente HTTP, HTTPS, SSH e Telnet como `OPEN`, `CLOSED` ou `FILTERED/UNKNOWN` | `discovery/ports.py:probe_port` | live LAN + loopback | real | **PASS** | `docs/runtime-smoke.json`, `tests/test_antigravity_fixes.py` | Timeout `2,5 s` + `WinError 1225`: `22/23=CLOSED` e `80/443=OPEN` comprovados ao vivo (`AG-013`) |
| R-016 | SSH read-only somente quando disponível + credenciais válidas, tolerando comandos ausentes | `ssh/collector.py`, `diagnostics/service.py` | testes + review | simulado | **PARTIAL** | `tests/test_core.py`, `tests/test_antigravity_fixes.py`, `tests/test_service_shutdown.py` | Integrado + glob corrigido (`AG-007`), pendente teste contra SSH real (`R-032`) |
| R-017 | Diagnóstico térmico multissinal, 5 estados, sem `CONFIRMED` só por temperatura | `thermal/analyzer.py` | testes unitários | simulado | **PARTIAL** | `tests/test_core.py`, `tests/test_thermal_hardening.py`, `tests/test_antigravity_fixes.py` | Negações de log, rede e `0` Hz corrigidos (`AG-012`); sensores internos live pendentes (`R-031`/`R-032`) |
| R-018 | Medir separadamente PC→nó, PC→gateway e Internet (ping, perda, jitter, HTTP, disponibilidade) | `collectors/external.py`, `diagnostics/service.py`, `models.py` | live + testes | real + simulado | **PASS** | `docs/runtime-smoke.json`, `tests/test_antigravity_fixes.py` | `gateway_metrics`, `internet_metrics`, `validate_probe_host()` e `kill()` no timeout (`AG-008`, `AG-011`, `AG-017`) |
| R-019 | UI desktop clara com cards, diagnósticos, gráficos, estados N/A/offline/erro e ícone | `xiaomi_mesh_monitor/ui/*`, `assets/app_icon.ico` | Qt tests + EXE | simulado + real | **PARTIAL** | `tests/test_ui_smoke.py`, `tests/test_antigravity_fixes.py`, 3 execuções EXE | Fluent UI + ícone + badges + `NoEditTriggers` + fila de cliques; revisão visual humana final pendente |
| R-020 | Histórico SQLite, retenção e consultas 5 min, 30 min, 1 h, 6 h e 24 h | `storage/database.py`, `ui/main_window.py` | testes + Qt | simulado | **PASS** | `tests/test_storage_bounds.py`, `tests/test_antigravity_fixes.py`, `tests/test_ui_smoke.py` | Pré-carga SQLite no init, janela preservada e `prune()` UTC (`AG-010`, `AG-021`) |
| R-021 | Alertas configuráveis | `ui/main_window.py` | testes Qt | simulado | **PASS** | `tests/test_antigravity_fixes.py`, `tests/test_topology_cpu.py` | `CONFIRMED`, RAM, CPU e temp crítica/warning validados (`AG-001`, `AG-005`, `AG-020`) |
| R-022 | Ações seguras: OPEN WEB UI IP correto, SSH/Telnet só porta OPEN, RAW API só read-only | `ui/main_window.py`, `ui/widgets.py` | testes + review | simulado/review | **PASS** | `tests/test_antigravity_fixes.py`, revisão de `main_window.py`/`widgets.py` | Validação IPv4 privada, seleção HTTPS, gating Web/SSH/Telnet, `sanitize()` em `show_raw` (`AG-018`) |
| R-023 | Descoberta automática no startup e endereço manual como fallback | `ui/main_window.py`, `diagnostics/service.py` | teste Qt + live | real + simulado | **PASS** | `tests/test_ui_smoke.py`, `docs/runtime-smoke.json` | Startup automático + fallback manual privado na aba `Diagnostics` (`AG-010`) |
| R-024 | Intervalos conservadores evitando bombardear roteadores | `collectors/api.py`, `miwifi/client.py` | testes unitários | simulado | **PASS** | `tests/test_core.py`, `tests/test_lifecycle_hardening.py` | Cadência 5/10/30s + lock single-flight 401 (`AG-009`) |
| R-025 | Sessões térmicas A/B passivas sem carga destrutiva e throughput opcional | `xiaomi_mesh_monitor/app/thermal_experiments.py` | testes unitários | simulado | **PASS** | `tests/test_thermal_experiments.py`, `tests/test_storage_bounds.py` | Payload sanitizado/limitado + `cpu_frequency_hz` + retenção (`AG-001`, `AG-002`, `AG-021`) |
| R-026 | Exportar JSON, CSV e TXT sanitizados | `storage/database.py`, `diagnostics/service.py` | testes unitários | simulado | **PASS** | `tests/test_core.py`, `tests/test_antigravity_fixes.py` | Sanitização expandida + `errors` e escape de fórmula CSV (`AG-015`, `AG-021`) |
| R-027 | Logs separados (`application`, `discovery`, `api`, `thermal`) com contexto e sem segredos | `xiaomi_mesh_monitor/app/logging_setup.py` | teste + EXE real | real + simulado | **PASS** | `tests/test_antigravity_fixes.py`, `discovery.log` real em `%LOCALAPPDATA%` | `exc_info` filtrado, `httpx` em `WARNING`, 0 segredos (`AG-002`, `AG-016`) |
| R-028 | Modularização, tipagem, timeouts, exceções e isolamento | Todo repositório | `pytest` + `ruff` + `compileall` | real + simulado | **PASS** | `91 passed`, `ruff` clean, `Bridge.shutdown()` drenado | `wait_futures` elimina `CancelledError` ao fechar durante startup |
| R-029 | Dependências reproduzíveis, `run.bat`, `build.bat` | `requirements*.txt`, `pyproject.toml`, `build.bat` | `cmd /c build.bat` | real | **PASS** | `build.bat` exit code `0`, `requires-python = ">=3.12,<3.14"` | Deps diretas fixadas; `dist\XiaomiMeshMonitorDir` limpo automaticamente (`AG-022`) |
| R-030 | EXE Windows construído do código atual, inicia sem terminal, fecha/reabre e independe de CWD | `dist/XiaomiMeshMonitor.exe`, `XiaomiMeshMonitor.spec`, `assets/app_icon.ico` | `build.bat` + 3 execuções EXE | real | **PASS** | `SHA-256 75E0C266...`, 3x `EXIT_CODE=0`, `0` erros em log | Testado no repo, reaberto e em caminho com espaços + CWD `C:\Windows\Temp` |
| R-031 | Validação live autenticada da API MiWiFi no BE3600/BE5000 e renovação 401 real | `miwifi/*`, `collectors/api.py` | não executado | bloqueado | **BLOCKED** | — | Bloqueado nesta auditoria read-only por ausência de senha admin do usuário |
| R-032 | Validação live de telemetria interna e térmica via SSH no BE3600/BE5000 | `ssh/collector.py` | não executado | bloqueado | **BLOCKED** | — | Portas SSH 22 observadas como `CLOSED` nos dois roteadores (`docs/runtime-smoke.json`) |
| R-033 | Consistência entre documentação, matriz, `.ai-memory/`, código e binário | `docs/*`, `.ai-memory/*`, `docs/antigravity/*` | revisão + scan + hash | real | **PASS** | `IMPLEMENTATION_REPORT.md`, `CURRENT_STATE.md`, `FINAL_VERDICT.md` | Alinhado à `main` e ao EXE `75E0C266...` |
| R-034 | Auditoria completa registrada nos 6 relatórios obrigatórios sem segredos/MACs | `docs/antigravity/*.md` | `git status` + scan | real | **PASS** | `docs/antigravity/*` | Todos os 6 relatórios presentes e sanitizados |

---

## 3. Histórico de Comandos Executados (Fuso `-04:00`, `2026-12-14`)

| # | Horário | Duração | Exit | Comando / Escopo | Resultado observado | Tipo |
|---|---|---:|---:|---|---|---|
| 1 | `00:28:36` | — | 0 | Inventário inicial (`main` @ `5b7c5c4`) | Baseline limpo; EXE pré-auditoria `72.820.813` bytes (`DCC5D92D...`) divergente do handoff | Real |
| 2 | `00:32:05` | 12 s | 0 | `.venv312` `pytest` (18), `ruff`, `compileall`, repros e `scripts.live_smoke` inicial | Revelou `Radmin VPN` selecionada (`routers: []`) e defeitos `AG-001`..`AG-024` | Simulado + Real |
| 3 | `00:37:31` | 3,73 s | 0 | AST supply-chain + reproduções adversariais completas | Confirmou todos os achados P0–P2 da auditoria inicial | Simulado + Real |
| 4 | `00:37:46` | 62,14 s | 0 | `cmd /c build.bat` pré-remediação sobre `5b7c5c4` | Gerou `dist/XiaomiMeshMonitor.exe` (`DE1F5A05...`) e fundamentou `RETURN_TO_CODEX` | Real |
| 5 | `00:50` | — | 0 | `git merge --ff-only fix/thermal-cpu-normalization` + `pytest -q` + `ruff` | `main` avançou para `5ed6169`; `76 passed`, `ruff` clean | Real + Simulado |
| 6 | `00:55` | — | 0 | Geração e validação `QIcon` de `assets/app_icon.ico` | 17.801 bytes; frames `[16, 32, 48, 64, 256]` válidos | Real |
| 7 | `00:59:27` | 7,26 s | 0 | `.venv312\Scripts\python.exe -m pytest -v` e `ruff check .` pós-remediação | **`91 passed`** (`76` existentes + `15` em `tests/test_antigravity_fixes.py`); `ruff` clean | Simulado |
| 8 | `00:59:34` | 13,7 s | **0** | `.venv312\Scripts\python.exe scripts/live_smoke.py --output docs/runtime-smoke.json` | Selecionou `Ethernet 2`; descobriu `192.168.31.1` (RD15) e `192.168.31.238` (RD18); `22/23 CLOSED`, `80/443 OPEN`; Internet `1.1.1.1` online (`27,75 ms`) | Real |
| 9 | `01:03:05` | 51,85 s | **0** | `cmd /c build.bat` pós-correção final (`Bridge.shutdown()` + `ruff` clean) | `91 passed`, limpou `dist\XiaomiMeshMonitorDir`, gerou `dist\XiaomiMeshMonitor.exe` (`72.808.180` bytes, `SHA-256 75E0C266211D39087270959FF34808827AA0612C2FC0EE5B11A342E4E6914ECD`) | Real |
| 10 | `01:04:10` | 38,15 s | **0** | 3 execuções observáveis do EXE final (repo, reabertura e `%TEMP%\Xiaomi Audit Path Test` com CWD `C:\Windows\Temp`) | Todas abriram janela `"Xiaomi Mesh Monitor"`, fecharam via `CloseMainWindow()` com `EXIT_CODE=0`, registraram descoberta dos 2 roteadores em `discovery.log` e geraram `NEW_APP_ERROR_LINES=0` | Real |
| 11 | Final | — | 0 | Varredura de segredos/MACs em todo o repositório + `pytest -q` + `ruff check .` | `0` segredos/MACs reais expostos; suíte e lint verdes | Real + Simulado |

---

## 4. Build Final e Supply Chain

- **Artefato validado:** `C:\Users\guiga\Documents\Xiaomi-Monitor\dist\XiaomiMeshMonitor.exe`
  - **Tamanho:** `72.808.180` bytes
  - **Timestamp:** `2026-12-14T01:03:57.5274588-04:00`
  - **SHA-256:** `75E0C266211D39087270959FF34808827AA0612C2FC0EE5B11A342E4E6914ECD`
  - **Assinatura Authenticode:** Não assinada (risco residual explícito).
- **Supply chain:** Todas as dependências diretas em `requirements.txt` (`PySide6==6.8.3`, `PySide6-Fluent-Widgets==1.11.3`, `httpx==0.28.1`, `psutil==7.2.2`, `paramiko==5.0.0`, `pyqtgraph==0.14.0`, `platformdirs==4.11.10`) e `requirements-dev.txt` estão fixadas; `pyproject.toml` restringe `requires-python = ">=3.12,<3.14"`. Dependências transitivas não possuem arquivo lock com hashes (`--require-hashes`) — limitação residual explícita.
