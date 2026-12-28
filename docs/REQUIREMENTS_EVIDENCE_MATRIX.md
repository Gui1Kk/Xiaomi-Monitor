# Matriz de requisitos e evidências

Status desta matriz: linhas R-001, R-007, R-010, R-021, R-023 e R-030 revistas em 2026-12-28 (125 testes,
descoberta real somente leitura e EXE aberto na rede real). As demais são de 2026-12-14, após mesclagem de `fix/thermal-cpu-normalization`,
aplicação das correções da auditoria AntiGravity (`AG-001`..`AG-024`) e validação com 91 testes +
`live_smoke` + `build.bat` + EXE. A matriz detalhada completa da auditoria encontra-se em
[`docs/antigravity/TEST_REPORT.md`](antigravity/TEST_REPORT.md). `PASS` significa evidência reproduzível
atual para o escopo indicado; `PARTIAL`/`BLOCKED` não são aprovação final do requisito.

| ID | Requisito/cenário | Implementação | Método | Tipo de evidência | Resultado | Artefato/comando | Limitação/finding |
|---|---|---|---|---|---|---|---|
| R-001 | Descobrir adaptador, IPv4, prefixo, subnet, gateway e DNS | `discovery/network.py` | serviço live | real | PASS | `docs/runtime-smoke.json` | Repetido em 2026-12-28 com `route`, `arp` e `ipconfig` |
| R-002 | Priorizar gateway/vizinhos sem sweep amplo | `discovery/network.py` | revisão + live | review/real | PASS | `docs/live-network-report.md` | Fallback é deliberadamente limitado |
| R-003 | Filtrar broadcast, multicast, self e fora da subnet | `discovery/network.py` | testes de candidatos | simulado atual | PASS | `tests/test_candidates.py` | Não substitui todas as topologias Windows |
| R-004 | Testar as duas variantes de `init_info` em HTTP/HTTPS | `discovery/routers.py` | testes + descoberta live | simulado/real | PASS | `tests/test_core.py`, `docs/live-network-report.md` | HTTPS self-signed é tratado sem confiar na CA |
| R-005 | Identificar BE3600/BE5000 por resposta real | `diagnostics/service.py` | serviço live | real | PASS | `docs/runtime-smoke.json` | Identidade não depende de hostname |
| R-006 | Não promover BE5000 a MAIN por proximidade/gateway | `discovery/routers.py` | regressão + live | simulado/real | PASS | `tests/test_candidates.py` | `child_router=0` permanece ambíguo |
| R-007 | Determinar MAIN/NODE por topologia explícita | `discovery/routers.py` | revisão + live | review/real | PASS | `docs/runtime-smoke.json` | Papéis MAIN e NODE confirmados em 2026-12-28 pela topologia pública; a autenticada não foi obtida |
| R-008 | Descobrir futuros nós sem editar código | `discovery/routers.py`, `diagnostics/service.py` | regressão + revisão | simulado/review | PARTIAL | `tests/test_candidates.py` | Expansão controlada por IP/MAC da topologia foi implementada, mas ainda não exercitada com topologia real autenticada |
| R-009 | SHA-1/SHA-256 com um único fallback | `miwifi/auth.py` | testes de fórmula/fallback + tentativa manual | simulado/real | PARTIAL | `tests/test_core.py` | A tentativa real alcançou o fluxo de login, mas foi rejeitada; compatibilidade do firmware 1.0.87 não foi comprovada |
| R-010 | Solicitar senha, não `stok`, e não persistir segredo | `ui/main_window.py`, `diagnostics/service.py` | revisão + sanitização | review/simulado | PASS | `storage/database.py`, logs filtrados | Senha só na sessão, salvo escolha do usuário: Gerenciador de Credenciais do Windows, presa ao MAC |
| R-011 | Renovar sessão uma vez após 401 | `miwifi/client.py` | teste concorrente de ciclo 401 | simulado atual | PASS | `tests/test_core.py` | Single-flight comprovado por teste; não exercitado contra os roteadores reais |
| R-012 | Distinguir timeout, offline, endpoint ausente e senha rejeitada | collectors/client/service | testes + revisão | simulado atual | PASS | `tests/test_core.py`, `diagnostics/service.py` | Mensagens dependem do firmware |
| R-013 | Collectors independentes e tolerantes a falhas | `collectors/api.py` | teste de collector quebrado | simulado atual | PASS | `tests/test_core.py` | Cobertura live limitada sem login |
| R-014 | Preservar zero e representar ausência como N/A | `collectors/api.py`, `models.py` | teste missing/zero | simulado atual | PASS | `tests/test_core.py` | — |
| R-015 | Coletar sistema/WAN/Mesh/dispositivos sem endpoints sensíveis | `collectors/api.py` | revisão de allowlist | review | PASS | `docs/endpoint-catalog.json` | `wifi_detail_all` não é padrão |
| R-016 | Probes passivos 22/23/80/443 | `discovery/ports.py` | descoberta live + loopback Windows | real | PASS | `docs/runtime-smoke.json`, `tests/test_antigravity_fixes.py` | Timeout `2,5 s` + `WinError 1225` classificaram 22/23 como `CLOSED` e 80/443 como `OPEN` |
| R-017 | SSH/Telnet somente quando já disponíveis | `ssh/collector.py`, serviço, UI | testes + revisão + portas live | simulado/review/real | PARTIAL | `ssh/collector.py`, `tests/test_core.py` | Collector, fingerprint aprovado e normalização estão integrados; live bloqueado porque 22/23 não estavam abertos |
| R-018 | Thermal diagnosis multissinal e conservador | `thermal/analyzer.py` | testes de níveis térmicos | simulado atual | PASS | `tests/test_core.py`, `tests/test_thermal_experiments.py` | Telemetria interna live indisponível |
| R-019 | Não declarar throttling por temperatura isolada | `thermal/analyzer.py` | regressão | simulado atual | PASS | `tests/test_core.py` | — |
| R-020 | Medir ping, perda, jitter e HTTP separadamente para LAN e Internet | `collectors/external.py`, `diagnostics/service.py` | serviço live | real | PASS | `docs/runtime-smoke.json` | Internet e roteadores têm resultados distintos; amostra é um ciclo, não soak de 24 h |
| R-021 | UI desktop com dashboard, cards e estados N/A/offline | `xiaomi_mesh_monitor/ui/` | UI smoke + revisão | simulado/review | PARTIAL | `tests/test_ui_smoke.py` | Interface refeita em 2026-12-28 e revista por agente independente; falta validação do usuário |
| R-022 | Histórico SQLite, retenção, reidratação e exportação sanitizada | storage/service/UI | testes + dois ciclos do EXE | simulado/real | PASS | `tests/test_core.py`, `tests/test_ui_smoke.py`, `history.db` local | 58 snapshots dos dois roteadores permaneceram após reabertura; DB local não é versionado |
| R-023 | Gráficos em 5m/30m/1h/6h/24h e alertas | `xiaomi_mesh_monitor/ui/main_window.py` | revisão + UI smoke | review/simulado | PARTIAL | `tests/test_ui_smoke.py` | Layout conferido por capturas de tela; falta validação do usuário |
| R-024 | Abrir Web UI/SSH/Telnet com habilitação condicional | `xiaomi_mesh_monitor/ui/main_window.py` | revisão | review | PASS | `xiaomi_mesh_monitor/ui/main_window.py` | Não abriu terminal SSH/Telnet porque portas não estavam abertas |
| R-025 | Startup automático e endereço manual de fallback | `diagnostics/service.py`, UI | testes + revisão | simulado/review | PASS | `tests/test_core.py` | — |
| R-026 | Cadência conservadora | `diagnostics/service.py`, `collectors/api.py` | teste de rate/cadência | simulado atual | PASS | `tests/test_core.py` | — |
| R-027 | Sessões térmicas A/B sem carga destrutiva | `xiaomi_mesh_monitor/app/thermal_experiments.py` | testes | simulado atual | PASS | `tests/test_thermal_experiments.py` | Throughput é explicitamente opcional |
| R-028 | Logs separados sem segredos e paths por usuário | `xiaomi_mesh_monitor/app/` | revisão + teste UI | review/simulado | PASS | `xiaomi_mesh_monitor/app/logging_setup.py` | Logs locais existentes não fazem parte do commit |
| R-029 | Dependências reproduzíveis e build documentado | `requirements*.txt`, `pyproject.toml`, `build.bat` | instalação/build | real/review | PASS | `cmd /c build.bat`, exit code 0 | Dependências diretas estão fixadas; transitivas ainda não possuem lock com hashes e a instalação depende da rede |
| R-030 | EXE inicia, permanece responsivo e fecha/reabre | `launcher.py`, spec, `assets/app_icon.ico` | smoke de processo + caminho com espaços | real atual | PASS | `dist/XiaomiMeshMonitor.exe` | Não assinado digitalmente |
| R-031 | Relatórios de auditoria AntiGravity e revisão Codex | `docs/antigravity/*.md` | inspeção e execução completa | real | PARTIAL | `docs/antigravity/FINAL_VERDICT.md` | Os 6 relatórios foram gerados/atualizados; aguardando verificação final do Codex sobre as correções |
| R-032 | Repositório Git remoto criado e publicado | Git | `git push origin main` | real atual | PASS | `git@github.com:Gui1Kk/Xiaomi-Monitor.git`, branch `main` | Repositório privado; commit remoto verificado |

## Leitura do gate

Esta matriz não autoriza `APPROVED`. Os itens R-008, R-009, R-017,
R-021, R-023 e R-031 exigem validação ou integração adicional. O
AntiGravity deve repetir a auditoria contra o estado final, atualizar esta
matriz ou criar a própria matriz em `docs/antigravity/TEST_REPORT.md` e usar
`FINAL_VERDICT=RETURN_TO_CODEX` se qualquer requisito essencial permanecer
parcial, bloqueado ou sem evidência atual.
