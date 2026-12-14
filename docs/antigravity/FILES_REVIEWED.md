# Inventário de Arquivos Revisados (`FILES_REVIEWED.md`)

**Repositório:** `c:\Users\guiga\Documents\Xiaomi-Monitor` (`main` @ `5b7c5c4`)
**Data da revisão:** 2026-12-14 (fuso `-04:00`)

## 1. Arquivos Lidos Integralmente (44 arquivos)

| Caminho relativo | Categoria | Tipo de revisão | Responsável | Timestamp (aprox. -04:00) | Observação principal |
|---|---|---|---|---|---|
| `.gitignore` | Config | Integral | Agente 4 | 00:30 | Ignora `.venv*`, `build/`, `dist/`, `data/*.db*`, `logs/*.log`, `exports/` |
| `README.md` | Doc | Integral | Agente 1, 4 | 00:29 | Documenta topologia, fluxo e segurança; diverge do código em Internet probe e logs ativos |
| `build.bat` | Build | Integral | Agente 1, 4 | 00:29 | Executa `pip install --upgrade pip`, `pytest` e PyInstaller; fallback `.venv` falha em Python 3.14 |
| `run.bat` | Build/Run | Integral | Agente 1, 4 | 00:29 | Prefere `.venv312` e cai para `.venv`; seguro quanto a CWD (`cd /d "%~dp0"`) |
| `launcher.py` | Entry point | Integral | Agente 1, 4 | 00:29 | `multiprocessing.freeze_support()` + `xiaomi_mesh_monitor.app.main.main()` |
| `pyproject.toml` | Config/Build | Integral | Agente 1, 4 | 00:29 | `requires-python >=3.12` colide com `PySide6==6.8.3` em 3.14; deps não fixadas com `>=` |
| `requirements.txt` | Supply Chain | Integral | Agente 1, 4 | 00:29 | Apenas `PySide6==6.8.3` fixado; 5 pacotes de runtime com `>=` |
| `requirements-dev.txt` | Supply Chain | Integral | Agente 1, 4 | 00:29 | Todas as 5 ferramentas dev com `>=` |
| `XiaomiMeshMonitor.spec` | Build | Integral | Agente 1, 4 | 00:29 | `console=False`, `onefile`; sem ícone, sem version info, sem `platformdirs`/`numpy` em `hiddenimports` |
| `models.py` | Domínio | Integral | Agente 1, 2, 3 | 00:30 | Modelos `frozen=True`; `(str, Enum)` causa `Enum.__str__` com nome da classe em Python 3.12 |
| `collectors/__init__.py` | Código | Integral | Agente 3 | 00:30 | Re-exporta coletores e parser de ping |
| `collectors/api.py` | Código | Integral | Agente 1, 3 | 00:30 | Allowlist estática `GET` com intervalos 5/10/30s; não checa `code==0`; chaves divergem da UI |
| `collectors/external.py` | Código | Integral | Agente 1, 3 | 00:30 | Ping + HTTP `/`; falta probe Internet/gateway, `CREATE_NO_WINDOW`, `kill()` e validação de `host` |
| `diagnostics/__init__.py` | Código | Integral | Agente 3 | 00:30 | Re-exporta `MonitorService` |
| `diagnostics/service.py` | Código | Integral | Agente 1, 3 | 00:30 | Orquestração principal; falta isolamento de auth no `refresh`, `return_exceptions`, SSH e Internet |
| `discovery/__init__.py` | Código | Integral | Agente 2 | 00:30 | Re-exporta primitivas de descoberta |
| `discovery/network.py` | Código | Integral | Agente 1, 2 | 00:30 | Descoberta PowerShell/`psutil`; ignora métricas de rota (`Radmin VPN` vence LAN); sem `CREATE_NO_WINDOW` |
| `discovery/ports.py` | Código | Integral | Agente 1, 2 | 00:30 | Probe TCP assíncrono; timeout `0.8s`/`1.2s` menor que recusa Winsock `WinError 1225` (`~2.03s`) |
| `discovery/routers.py` | Código | Integral | Agente 1, 2 | 00:30 | Probe `init_info` + `classify_router` + `candidate_hosts`; DFS mal classifica `MAIN`, fallback sem `valid_host` |
| `miwifi/__init__.py` | Código | Integral | Agente 2 | 00:30 | Re-exporta cliente e autenticador |
| `miwifi/auth.py` | Código | Integral | Agente 1, 2 | 00:30 | SHA1/SHA256 com 1 fallback; reutiliza `nonce`, confunde erro de rede com senha, regex `key` frágil |
| `miwifi/client.py` | Código | Integral | Agente 1, 2 | 00:30 | Sem allowlist read-only (`reboot` permitido), vaza `;stok=` em `__cause__`/`HTTPError`, sem lock em reauth |
| `ssh/__init__.py` | Código | Integral | Agente 3 | 00:30 | Re-exporta `SshCollector` |
| `ssh/collector.py` | Código | Integral | Agente 1, 3 | 00:30 | Código morto (zero chamadores); glob `trip_point_*_temp` quebrado; `SshCredentials.password` sem `repr=False` |
| `storage/__init__.py` | Código | Integral | Agente 3 | 00:30 | Re-exporta `HistoryStore` e `sanitize` |
| `storage/database.py` | Código | Integral | Agente 1, 3 | 00:30 | SQLite WAL + retenção + JSON/CSV/TXT; lacunas em `sanitize`, bug timezone em `prune`, CSV sem escape de fórmula |
| `thermal/__init__.py` | Código | Integral | Agente 3 | 00:30 | Re-exporta `analyze_thermal` |
| `thermal/analyzer.py` | Código | Integral | Agente 1, 3 | 00:30 | Conservador contra temp isolada, mas ignora rede, `thermal_log` tem falso positivo, escala `cpu_load` diverge |
| `xiaomi_mesh_monitor/__init__.py` | Código | Integral | Agente 4 | 00:30 | Define `__version__ = "0.1.0"` |
| `xiaomi_mesh_monitor/__main__.py` | Entry point | Integral | Agente 4 | 00:30 | Entry point `-m xiaomi_mesh_monitor` |
| `xiaomi_mesh_monitor/app/__init__.py` | Código | Integral | Agente 4 | 00:30 | Docstring de pacote |
| `xiaomi_mesh_monitor/app/logging_setup.py` | Código | Integral | Agente 1, 3, 4 | 00:30 | `RotatingFileHandler` em 4 arquivos; 3 ficam vazios e `SensitiveDataFilter` ignora `exc_info` |
| `xiaomi_mesh_monitor/app/main.py` | Código | Integral | Agente 1, 4 | 00:30 | Inicializa Qt, logging e `MainWindow`; sem ícone de aplicação |
| `xiaomi_mesh_monitor/app/paths.py` | Código | Integral | Agente 1, 3, 4 | 00:30 | Usa `platformdirs` por usuário (compatível com frozen EXE) |
| `xiaomi_mesh_monitor/app/thermal_experiments.py` | Código | Integral | Agente 1, 3, 4 | 00:30 | Banco A/B passivo; persiste `RouterSnapshot` sem `sanitize()` e ignora `cpu_frequency_hz` |
| `xiaomi_mesh_monitor/ui/__init__.py` | Código | Integral | Agente 4 | 00:30 | Docstring de pacote |
| `xiaomi_mesh_monitor/ui/main_window.py` | Código | Integral | Agente 1, 4 | 00:30 | UI PySide6/pyqtgraph; não carrega SQLite, reseta gráfico para 300s, sem fallback manual, `show_raw` não sanitizado |
| `xiaomi_mesh_monitor/ui/theme.py` | Código | Integral | Agente 1, 4 | 00:30 | QSS escuro básico (`DARK_STYLE`) |
| `xiaomi_mesh_monitor/ui/widgets.py` | Código | Integral | Agente 1, 4 | 00:30 | `RouterCard` com chaves de métricas erradas, sem `online`/`errors`, `display()` não trata `Enum` |
| `scripts/live_smoke.py` | Script | Integral | Agente 1, 2 | 00:30 | Smoke read-only; falha ao rodar direto (`python scripts/live_smoke.py`) por `sys.path` |
| `tests/test_candidates.py` | Teste | Integral | Agente 1, 4 | 00:30 | 1 teste unitário estreito de `candidate_hosts` |
| `tests/test_core.py` | Teste | Integral | Agente 1, 3, 4 | 00:30 | 15 testes com mocks/in-memory; sem cobertura de `MonitorService`, `ssh`, `discovery.network`/`ports`, `ExternalMetricsCollector` |
| `tests/test_thermal_experiments.py` | Teste | Integral | Agente 1, 4 | 00:30 | 1 teste usando dataclass falsa incompatível com `RouterSnapshot` |
| `tests/test_ui_smoke.py` | Teste | Integral | Agente 1, 4 | 00:30 | 1 teste UI smoke com `FakeService` divergente do serviço real e sem assert de `"N/A"` |
| `docs/ARCHITECTURE.md` | Doc | Integral | Agente 1, 3, 4 | 00:30 | Princípios arquiteturais; diverge do código em execução sequencial/não bloqueante |
| `docs/IMPLEMENTATION_REPORT.md` | Doc | Integral | Agente 1, 4 | 00:29 | Relatório de handoff; hash/tamanho/timestamp do EXE desatualizados e afirmações além do código |
| `docs/REQUIREMENTS_EVIDENCE_MATRIX.md` | Doc | Integral | Agente 1, 3, 4 | 00:29 | Contém `PASS` falsos em R-017, R-020, R-025 e R-028 |
| `docs/endpoint-catalog.json` | Doc/Spec | Integral | Agente 2, 3 | 00:30 | Define allowlist, `code==0` e redaction keys não implementados em `miwifi/client.py` e `storage/database.py` |
| `docs/live-network-evidence.json` | Evidência Hist. | Integral | Agente 2 | 00:30 | Captura histórica 2026-09-18; contém MACs reais e revela `Radmin VPN` no host |
| `docs/live-network-report.md` | Evidência Hist. | Integral | Agente 2 | 00:30 | Relatório histórico 2026-09-18; contém MACs reais e IPv4 de VPN |
| `docs/miwifi-research.md` | Pesquisa | Integral | Agente 2 | 00:30 | Pesquisa pré-implementação; requisitos de segurança listados não foram aplicados no cliente |
| `docs/runtime-smoke.json` | Evidência Hist. | Integral | Agente 1, 4 | 00:29 | Snapshot histórico de 2026-09-18; ausente de `jitter_ms`, `http_response_ms` e Internet |

*(Nota: na Fase 0–2 da auditoria foram inspecionados todos os 52 arquivos rastreados de `main` @ `5b7c5c4`. Após o fast-forward de `fix/thermal-cpu-normalization` (`5ed6169`) na Fase 8, passaram a compor o repositório também os arquivos abaixo.)*

### Arquivos incorporados na mesclagem (`fix/thermal-cpu-normalization`) e criados na remediação

| Caminho relativo | Categoria | Tipo de revisão | Responsável | Timestamp (-04:00) | Observação |
|---|---|---|---|---|---|
| `AGENTS.md` | Governança | Integral | Agente 1 | 00:50 | Política local de orquestração e limites read-only |
| `.ai-memory/CURRENT_STATE.md`, `GOAL.md` | Memória | Integral | Agente 1 | 00:50 | Estado de handoff atualizado ao final da Fase 8 |
| `.codex/agents/*.toml` (6 perfis) | Config | Inventariado | Agente 1 | 00:50 | Perfis de agentes do Codex |
| `assets/app_icon.ico` | Recurso | Criado/Validado | Agente 1 | 00:55 | Ícone multi-resolução (16–256 px) validado via `QIcon` e embutido no EXE |
| `docs/CODEX_FULL_REVIEW_PROMPT.md` | Doc | Integral | Agente 1 | 00:49 | Prompt anterior com leads de UX/concorrência verificados e endereçados |
| `docs/GOAL_ORCHESTRATION.md`, `topology-live-2026-09-20.md` | Doc | Inventariado | Agente 1 | 00:50 | Política de gates e nota histórica de topologia |
| `tests/test_auth_nonce.py`, `test_discovery_hardening.py`, `test_lifecycle_hardening.py`, `test_network_identity.py`, `test_service_shutdown.py`, `test_session_security.py`, `test_storage_bounds.py`, `test_thermal_hardening.py`, `test_topology_cpu.py` | Teste | Executados (`76 passed`) + grep direcionado | Agente 1 | 00:51 | Suíte herdada da branch `fix/thermal-cpu-normalization` |
| `tests/test_antigravity_fixes.py` | Teste | Criado/Executado (`15 passed`) | Agente 1 | 00:58 | Testes de regressão dedicados a `AG-001`..`AG-024` |

## 2. Arquivos Lidos Parcialmente (1 arquivo)

| Caminho relativo | Trecho lido | Motivo | Responsável |
|---|---|---|---|
| `docs/ANTIGRAVITY_EXTREME_REVIEW_PROMPT.md` | Não lido diretamente em disco (conteúdo integral recebido no `<USER_REQUEST>`) | Evitar redundância de leitura de 22,9 KB já fornecidos integralmente pelo usuário como prompt mestre | Agente 1 |

## 3. Diretórios / Artefatos Excluídos Intencionalmente da Leitura Linha-a-Linha

| Caminho | Natureza | Motivo da exclusão / tratamento |
|---|---|---|
| `.git/` | Metadados Git | Inspecionado via `git status`, `git log`, `git branch`, `git diff`, `git reflog` |
| `.venv/` e `.venv312/` | Ambientes virtuais Python | Inspecionados via `python --version` e `pip list` |
| `__pycache__/`, `.pytest_cache/`, `.ruff_cache/` | Caches locais | Ignorados como artefatos efêmeros |
| `build/` | Intermediários PyInstaller | Regenerado por `cmd /c build.bat` |
| `dist/XiaomiMeshMonitor.exe` | Executável Windows (binário) | Validado por metadados, SHA-256, inicialização, janela, ciclo abrir/fechar e caminho com espaços |
| `dist/XiaomiMeshMonitorDir/` | Build `onedir` obsoleto de 2026-09-18 | Verificados existência, timestamps e hash do EXE; DLLs Qt/`_internal` não lidas como texto |
