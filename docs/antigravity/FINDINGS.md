# Achados da Auditoria (`FINDINGS.md`)

**Alvo auditado originalmente:** `c:\Users\guiga\Documents\Xiaomi-Monitor` (branch `main`, commit `5b7c5c4`)
**Estado pós-remediação (Fase 8, autorizado pelo usuário):** `main` mesclada com `fix/thermal-cpu-normalization` (`5ed6169`) + correções diretas aplicadas e validadas em `2026-12-14` (`91 passed`, `ruff` clean, `live_smoke` OK, EXE `SHA-256 75E0C266...`). Todos os achados abaixo permanecem documentados para verificação independente pelo **Codex**.

## Resumo por Severidade

| Severidade | Quantidade | Status pós-remediação | IDs |
|---|---:|---|---|
| **P0 — Crítico** | 2 | `FIXED (PENDING CODEX VERIFICATION)` | `AG-001`, `AG-002` |
| **P1 — Alto** | 13 | `FIXED (PENDING CODEX VERIFICATION)` | `AG-003`..`AG-015` |
| **P2 — Médio** | 7 | `FIXED (PENDING CODEX VERIFICATION)` | `AG-016`..`AG-022` |
| **P3 — Baixo** | 2 | `FIXED (PENDING CODEX VERIFICATION)` | `AG-023`, `AG-024` |
| **Total** | **24** | **24 corrigidos, pendentes de verificação do Codex** | `AG-001`..`AG-024` |

---

## P0 — Crítico

### `AG-001` — Contrato quebrado de nomes e escalas de métricas entre coletores, UI, alertas e Thermal A/B
- **Severidade:** `P0`
- **Requisito(s) afetado(s):** `R-013`, `R-017`, `R-019`, `R-021`, `R-025`
- **Evidência atual:**
  - `collectors/api.py:53-58` emite `"uptime_s"`, `"cpu_frequency_hz"`, `"memory_usage_percent"` e `"cpu_load"`.
  - `xiaomi_mesh_monitor/ui/widgets.py:67-70` (`RouterCard._fields`) procura `metrics.uptime`/`uptime_seconds`, `metrics.cpu_frequency`/`cpu_frequency_mhz`, `metrics.ram_usage`/`ram_usage_percent` e exibe `cpu_load` com sufixo `" %"`.
  - `xiaomi_mesh_monitor/ui/main_window.py:274,457-458` compara `cpu_load` (escala `0.0–1.0` em `thermal/analyzer.py:31` e `tests/test_core.py:256`) contra limiar padrão `90.0` (%) e lê `metrics.get("ram_usage_percent")`.
  - `xiaomi_mesh_monitor/app/thermal_experiments.py:68` (`_router_summary`) procura `metrics.cpu_frequency`/`cpu_frequency_mhz`, ignorando `cpu_frequency_hz`.
  - Reprodução local confirmou `nested(d, ...)` retornando `None` para uptime, frequência e RAM.
- **Passos mínimos de reprodução seguros:** Instanciar `RouterSnapshot` com as chaves emitidas por `DEFAULT_COLLECTORS` (`uptime_s=500`, `cpu_frequency_hz=1100000000`, `memory_usage_percent=95.0`, `cpu_load=0.95`) e renderizar `RouterCard`, executar `MainWindow._evaluate_alerts` e `ThermalExperimentStore.compare`.
- **Resultado esperado:** Uptime, frequência da CPU, uso de RAM e alertas de CPU/RAM refletem os valores coletados em unidades consistentes.
- **Resultado observado:** Cards mostram `N/A` para Uptime/Frequência/RAM mesmo autenticados; alerta de RAM nunca dispara; alerta de CPU não dispara na escala `0..1`; comparação A/B retorna `None` para frequência.
- **Impacto:** O objetivo central de monitoramento e diagnóstico térmico (CPU/RAM/frequência) fica inutilizável na interface e nos alertas mesmo após autenticação.
- **Hipótese de causa:** Falta de contrato único de nomes/unidades entre `collectors/`, `thermal/`, `ui/` e `thermal_experiments.py`, mascarada por mocks nos testes.
- **Recomendação:** Padronizar um esquema canônico único de métricas (ex.: `uptime_s`, `cpu_frequency_hz`, `memory_usage_percent`, `cpu_load_percent` ou normalização explícita na ingestão) e alinhar `RouterCard`, `_evaluate_alerts`, `_record_history`, `ThermalExperimentStore` e `analyze_thermal`.
- **Arquivos/linhas e símbolos:** `collectors/api.py:53-59`, `xiaomi_mesh_monitor/ui/widgets.py:66-71`, `xiaomi_mesh_monitor/ui/main_window.py:274-275,403-410,457-460`, `thermal/analyzer.py:31`, `xiaomi_mesh_monitor/app/thermal_experiments.py:65-72`.
- **Correção aplicada:** Integrado de `fix/thermal-cpu-normalization` o esquema canônico (`uptime_s`, `cpu_frequency_hz`, `memory_usage_percent`, `cpu_load_percent` / `canonical_cpu_load_percent`), adicionado `_format_frequency()` em `widgets.py` e validado em `tests/test_topology_cpu.py` e `tests/test_antigravity_fixes.py::test_strenum_rendering_and_confirmed_throttling_alert`.
- **Status:** `FIXED (PENDING CODEX VERIFICATION)`

### `AG-002` — Vazamento potencial de `stok` em exceções/logs e persistência/exibição não sanitizada
- **Severidade:** `P0`
- **Requisito(s) afetado(s):** `R-010`, `R-022`, `R-025`, `R-027`
- **Evidência atual:**
  - `miwifi/client.py:82,85` executam `self._http.get(self.base_url + request_path, ...)` **fora** do `try/except`, e a linha 94 encadeia `raise MiWifiError(...) from exc` preservando `httpx.HTTPStatusError` (que contém a URL completa com `;stok=<SECRET>`) em `__cause__`. Reprodução local com HTTP 404 confirmou `"SECRET_TEST_TOKEN" in str(exc.__cause__) == True`.
  - `xiaomi_mesh_monitor/app/logging_setup.py:16-18` (`SensitiveDataFilter.filter`) inspeciona apenas `record.getMessage()`, ignorando `record.exc_info`/`exc_text`. Reprodução com `logger.exception(...)` (como em `main_window.py:79`) gravou `;stok=SECRET123456` no log.
  - `xiaomi_mesh_monitor/app/thermal_experiments.py:37-43` (`add_state`) grava `asdict(router)` em `thermal-tests.db` sem `sanitize()`, persistindo `raw_info`, `metrics` e `errors` brutos (reprodução confirmou `LEAKED_STOK_999` gravado no SQLite).
  - `xiaomi_mesh_monitor/ui/main_window.py:504-505` (`show_raw`) exibe `"Discovered, sanitized router data"` mas serializa `as_mapping(router)` sem chamar `sanitize()`.
- **Passos mínimos de reprodução seguros:** Em mock local, forçar HTTP 404 ou timeout em `MiWifiClient.get_json()` com `stok` fictício e logar com `SensitiveDataFilter`; ou passar `RouterSnapshot(metrics={"stok": "TEST"})` a `ThermalExperimentStore.add_state()` e `MainWindow.show_raw()`.
- **Resultado esperado:** Nenhum token `stok`, cookie, senha ou payload bruto sensível aparece em exceções, tracebacks, logs, banco SQLite ou diálogo RAW API.
- **Resultado observado:** `;stok=` vaza em `__cause__` e tracebacks do `application.log`; `ThermalExperimentStore` e `show_raw` armazenam/exibem dados sem sanitização.
- **Impacto:** Exposição direta de token de sessão administrativo do roteador em arquivos de log locais, banco SQLite e tela.
- **Hipótese de causa:** Uso de `from exc` com exceções `httpx` contendo URL autenticada, filtro de log restrito à mensagem principal e esquecimento de `sanitize()` no segundo banco e na UI.
- **Recomendação:** Envolver todas as chamadas `self._http.get` no mesmo tratamento sanitizado sem encadear URL com `;stok=`; atualizar `SensitiveDataFilter` (ou `Formatter`) para redigir também `exc_info`/`exc_text`; aplicar `sanitize()` (e remover `raw_info`) antes de gravar `thermal-tests.db` e antes de exibir em `show_raw()`.
- **Arquivos/linhas e símbolos:** `miwifi/client.py:82-94`, `xiaomi_mesh_monitor/app/logging_setup.py:11-18`, `xiaomi_mesh_monitor/app/thermal_experiments.py:36-43,85-92`, `xiaomi_mesh_monitor/ui/main_window.py:79,491-506`.
- **Correção aplicada:** `MiWifiClient.get_json()` envolve todas as requisições `httpx` e levanta `MiWifiError(...) from None` sem `__cause__`; `SensitiveDataFilter` inspeciona `exc_info`/`exc_text`; `ThermalExperimentStore` grava apenas `_comparison_payload()` sanitizado; `show_raw()` usa `sanitize(data)`. Verificado em `tests/test_antigravity_fixes.py` e `tests/test_storage_bounds.py`.
- **Status:** `FIXED (PENDING CODEX VERIFICATION)`

---

## P1 — Alto

### `AG-003` — Ausência de allowlist read-only em `MiWifiClient.get_json`
- **Severidade:** `P1`
- **Requisito(s) afetado(s):** `R-012`, `R-014`
- **Evidência atual:** `miwifi/client.py:57-97` aceita qualquer string `path` e envia `GET /cgi-bin/luci/;stok=<stok><path>` sem allowlist ou bloqueio de padrões destrutivos/sensíveis listados em `docs/endpoint-catalog.json:253-276`. Reprodução em `httpx.MockTransport` confirmou que `await client.get_json("/api/xqsystem/reboot")` executa normalmente e retorna `{'code': 0, 'msg': 'rebooting'}`.
- **Passos mínimos de reprodução seguros:** Instanciar `MiWifiClient` contra `httpx.MockTransport` e chamar `get_json("/api/xqsystem/reboot")` ou `get_json("/api/xqnetwork/wifi_detail_all")`.
- **Resultado esperado:** O cliente HTTP deve rejeitar por construção qualquer endpoint fora da allowlist read-only (e bloquear `..`, query strings arbitrárias e rotas `reboot`/`reset`/`set_*`/`wifi_detail_all`).
- **Resultado observado:** Qualquer caminho arbitrário é requisitado ao roteador autenticado.
- **Impacto:** Violação da garantia "read-only por construção" (`docs/ARCHITECTURE.md:5`); qualquer chamada interna equivocada ou futuro recurso de UI pode disparar ação destrutiva via `GET` no OpenWrt/MiWiFi.
- **Hipótese de causa:** A allowlist foi documentada em `docs/endpoint-catalog.json`, mas não aplicada dentro de `MiWifiClient`.
- **Recomendação:** Impor uma `frozenset` explícita de caminhos read-only permitidos (derivada dos coletores aprovados) e normalização estrita dentro de `MiWifiClient.get_json`, levantando `MiWifiError` antes de qualquer I/O de rede para caminhos fora dela.
- **Arquivos/linhas e símbolos:** `miwifi/client.py:57-97` (`MiWifiClient._authenticated_path`, `MiWifiClient.get_json`).
- **Correção aplicada:** Implementados `READ_ONLY_ALLOWED_PATHS` e `normalize_read_only_path()` em `miwifi/client.py`, bloqueando `reboot`, `set_*`, `wifi_detail_all`, `newstatus`, `?`, `#` e `..` antes de qualquer requisição. Validado em `tests/test_antigravity_fixes.py::test_miwifi_client_enforces_read_only_allowlist_and_sanitizes_errors`.
- **Status:** `FIXED (PENDING CODEX VERIFICATION)`

### `AG-004` — Descoberta de rede Windows ignora métricas de rota e seleciona adaptador VPN (`Radmin VPN`), zerando descoberta live
- **Severidade:** `P1`
- **Requisito(s) afetado(s):** `R-001`, `R-004`, `R-005`
- **Evidência atual:** `discovery/network.py:95` seleciona `next((c for c in configs if c.get("Gateway")), configs[0] if configs else {})`, descartando `RouteMetric`/`InterfaceMetric` mesmo após coletar `Get-NetRoute` na linha 81. Execução real de `.venv312\Scripts\python.exe -m scripts.live_smoke` em `2026-12-14T00:32:05-04:00` retornou `"adapter": "Radmin VPN"`, `"subnet": "26.0.0.0/8"`, `"gateway": "26.0.0.1"`, `"routers": []`.
- **Passos mínimos de reprodução seguros:** Executar `.venv312\Scripts\python.exe -m scripts.live_smoke` neste host Windows com `Radmin VPN` ativo ao lado de `Ethernet 2`.
- **Resultado esperado:** Selecionar o adaptador com menor métrica efetiva para rota padrão `0.0.0.0/0` (`Ethernet 2` -> `192.168.31.0/24`, gateway `192.168.31.1`) e descobrir os roteadores Xiaomi na LAN.
- **Resultado observado:** Selecionou `Radmin VPN` (`26.x.x.x/8`), excluiu todos os vizinhos `192.168.31.x` por estarem fora da subnet e retornou 0 roteadores.
- **Impacto:** Aplicação inutilizável na inicialização automática em máquinas Windows com VPN/adaptadores virtuais ativos.
- **Hipótese de causa:** `Get-NetIPConfiguration` retorna interfaces em ordem de índice/enumeração sem ordenar pela métrica da rota default `0.0.0.0/0` (`RouteMetric + InterfaceMetric`) nem considerar múltiplas interfaces privadas ativas.
- **Recomendação:** Ordenar/selecionar configurações pela menor métrica efetiva da rota `0.0.0.0/0` (e/ou agregar vizinhos/gateways válidos de todas as interfaces privadas físicas ativas, filtrando VPNs/virtuais quando houver rota física de menor métrica).
- **Arquivos/linhas e símbolos:** `discovery/network.py:78-96` (`_windows_details`), `discovery/network.py:42-58` (`_active_interface`).
- **Correção aplicada:** Ordenação por `not _is_private_ipv4(NextHop)` + `RouteMetric + InterfaceMetric` em `_windows_details()` e seleção de rota UDP/não-VPN em `_active_interface()`. Validado ao vivo via `scripts/live_smoke.py` (`adapter: Ethernet 2`, descobrindo `192.168.31.1` e `192.168.31.238`) e em `tests/test_antigravity_fixes.py::test_windows_details_prefers_private_lan_route_and_str_state`.
- **Status:** `FIXED (PENDING CODEX VERIFICATION)`

### `AG-005` — `Enum.__str__` em Python 3.12 quebra exibição de status na UI e desativa alertas de `THERMAL THROTTLING CONFIRMED`
- **Severidade:** `P1`
- **Requisito(s) afetado(s):** `R-017`, `R-019`, `R-021`
- **Evidência atual:** `models.py:12-29` define `RouterRole`, `PortStatus` e `ThermalStatus` como `(str, Enum)`. No Python 3.12.14, `str(ThermalStatus.CONFIRMED)` retorna `"ThermalStatus.CONFIRMED"`. `xiaomi_mesh_monitor/ui/main_window.py:448-450` verifica `if "THROTTLING" in thermal.upper():` (que resulta em `False` para `"THERMALSTATUS.CONFIRMED"`). Em teste Qt local, `router_table` exibiu `'RouterRole.MAIN'`, `'PortStatus.OPEN'`, `'PortStatus.UNKNOWN'` e `RouterCard` exibiu `'ThermalStatus.UNKNOWN'` / `'ThermalStatus.CONFIRMED'`, enquanto `statusBar` permaneceu `'Starting read-only discovery…'` sem alerta de throttling.
- **Passos mínimos de reprodução seguros:** Renderizar `RouterSnapshot(role=RouterRole.MAIN, ports={80: PortStatus.OPEN}, thermal=ThermalAssessment(status=ThermalStatus.CONFIRMED))` em `MainWindow` sob Python 3.12.
- **Resultado esperado:** Exibir `MAIN`, `OPEN`, `THERMAL THROTTLING CONFIRMED` e emitir alerta na barra de status.
- **Resultado observado:** Exibe nomes qualificados de enum e silencia completamente o alerta de throttling confirmado.
- **Impacto:** O alerta mais crítico do produto (throttling térmico confirmado) nunca dispara em tempo de execução.
- **Hipótese de causa:** Mudança de comportamento de `str(Enum)` em `(str, Enum)` no Python 3.11+ (requer `StrEnum` ou extração consistente de `.value`).
- **Recomendação:** Migrar os enums de domínio em `models.py` para `enum.StrEnum` (disponível desde Python 3.11) e garantir `.value` em `display()` e `_evaluate_alerts()`.
- **Arquivos/linhas e símbolos:** `models.py:12-29`, `xiaomi_mesh_monitor/ui/widgets.py:45-50`, `xiaomi_mesh_monitor/ui/main_window.py:387-396,448-450`.
- **Correção aplicada:** `RouterRole`, `PortStatus` e `ThermalStatus` migrados para `enum.StrEnum`; `display()` e `_evaluate_alerts()` desempacotam `.value`. Validado em `tests/test_antigravity_fixes.py::test_strenum_rendering_and_confirmed_throttling_alert`.
- **Status:** `FIXED (PENDING CODEX VERIFICATION)`

### `AG-006` — `classify_router` classifica `MAIN` como `NODE` em `topo_graph` real e nunca descobre nós futuros via Mesh
- **Severidade:** `P1`
- **Requisito(s) afetado(s):** `R-002`, `R-007`, `R-008`
- **Evidência atual:**
  - `discovery/routers.py:44-57,74-98` (`_find_value`, `classify_router`) faz DFS irrestrita em toda a árvore JSON. Em um `topo_graph` real do controller (`{"ip": "192.168.31.1", "mac": "aa:bb:cc:dd:ee:01", "leafs": [{"ip": "192.168.31.238", "parent": "aa:bb:cc:dd:ee:01"}]}`), `controller_id` não existe com esses nomes de chave e `_find_value(topology, "parent", ...)` desce para `leafs[0]` e encontra `"parent"`, classificando o roteador **MAIN** como **`NODE`** (confirmado por execução local). O mesmo ocorre se `init_info` contiver `mesh_nodes: [{"role": "node"}]`.
  - Adicionalmente, nem `discover_routers` nem `MonitorService.refresh` leem IPs de nós da topologia Mesh para descobrir novos nós ausentes da tabela ARP do PC.
- **Passos mínimos de reprodução seguros:** Chamar `classify_router({"hardware": "RD15", "routerId": "main-uuid", "child_router": "0"}, {"ip": "192.168.31.1", "mac": "aa:bb:cc:dd:ee:01", "leafs": [{"ip": "192.168.31.238", "parent": "aa:bb:cc:dd:ee:01"}]})`.
- **Resultado esperado:** Identificar `192.168.31.1` como `MAIN` (raiz com `leafs` e sem `parent` próprio) e usar IPs de `leafs`/`mesh_nodes` para descobrir nós satélites.
- **Resultado observado:** Classifica o controlador como `NODE` (`authenticated topology reports a parent router`) e ignora nós de topologia na descoberta.
- **Impacto:** Inversão ou perda de classificação `MAIN` vs `NODE` ao autenticar e incapacidade de descobrir novos nós Mesh conectados atrás do roteador principal.
- **Hipótese de causa:** Helper genérico `_find_value` sem consciência de nível/identidade do nó avaliado e ausência de realimentação de candidatos a partir de `topo_graph`/`mesh_nodes`.
- **Recomendação:** Fazer matching ancorado no registro correspondente ao próprio roteador (`ip`/`mac`/`routerId`) na árvore `topo_graph` (raiz com `leafs` e sem `parent` próprio vs folha com `parent`) e alimentar novos IPs de `mesh_topology`/`mesh_nodes` no ciclo de descoberta.
- **Arquivos/linhas e símbolos:** `discovery/routers.py:44-98,167-242` (`_find_value`, `classify_router`, `discover_routers`), `diagnostics/service.py:169-210`.
- **Correção aplicada:** Integrada classificação ancorada por registro próprio + `topology_candidate_hosts()` de `fix/thermal-cpu-normalization` e validado em `tests/test_topology_cpu.py`, `tests/test_discovery_hardening.py` e `tests/test_antigravity_fixes.py::test_classify_router_handles_live_topo_graph_with_leaf_parent`.
- **Status:** `FIXED (PENDING CODEX VERIFICATION)`

### `AG-007` — `SshCollector` é código morto (nunca integrado) e comando `thermal` tem glob quebrado
- **Severidade:** `P1`
- **Requisito(s) afetado(s):** `R-016`, `R-032`
- **Evidência atual:** Busca no repositório (`ssh/collector.py`, `diagnostics/service.py`, `xiaomi_mesh_monitor/`) confirma zero importações ou chamadas a `SshCollector` em todo o código de produção ou testes. Além disso, `ssh/collector.py:27` executa `for f in ... trip_point_*_temp trip_point_*_type; do [ -r "$z/$f" ] ...`, onde `trip_point_*_temp` faz globbing no diretório atual (`$PWD`) e não em `$z`, e o `[ -r "$z/$f" ]` preserva `*` literal entre aspas duplas, nunca lendo nenhum trip point.
- **Passos mínimos de reprodução seguros:** Buscar referências a `SshCollector` no código e testar o snippet de shell em `/tmp` simulando `thermal_zone0/trip_point_0_temp`.
- **Resultado esperado:** Quando porta 22 estiver aberta e usuário fornecer credenciais SSH, coletar e parsear zonas térmicas, trip points, `cooling_device*`, `cpufreq` e kernel log para o `analyze_thermal`.
- **Resultado observado:** SSH nunca é executado pelo serviço/UI e não existe parser das saídas SSH para métricas térmicas; comando `thermal` falha ao ler trip points.
- **Impacto:** Requisito de coleta SSH read-only e diagnóstico térmico via OpenWrt está inoperante em runtime (apesar de `R-017` marcado como `PASS` na matriz do Codex).
- **Hipótese de causa:** Módulo criado isoladamente sem integração no `MonitorService`/`MainWindow` nem testes unitários.
- **Recomendação:** Integrar coleta SSH opcional condicionada a `ports[22] == OPEN` e credencial fornecida pelo usuário, implementar parser tolerante a falhas/ausências e corrigir o glob em `$z/trip_point_*_temp`.
- **Arquivos/linhas e símbolos:** `ssh/collector.py:27-31,41-88` (`READ_ONLY_COMMANDS`, `SshCollector`), `diagnostics/service.py`.
- **Correção aplicada:** Integrados `SshCollector`, `fetch_host_fingerprint` e `normalize_ssh_metrics` ao `MonitorService`/UI (com porta 22 `OPEN` + fingerprint aprovado) e corrigido o glob `"$z"/trip_point_*_temp` em `ssh/collector.py`. Validado em `tests/test_core.py` e `tests/test_antigravity_fixes.py::test_ssh_thermal_glob_and_credentials_repr`.
- **Status:** `FIXED (PENDING CODEX VERIFICATION)`

### `AG-008` — Sondas separadas PC→gateway e PC→Internet ausentes (`Internet: N/A` permanente)
- **Severidade:** `P1`
- **Requisito(s) afetado(s):** `R-018`
- **Evidência atual:** `diagnostics/service.py:99-182` só coleta `ExternalMetricsCollector.collect(ip)` para roteadores descobertos. `models.py:40-50` (`NetworkContext`) não tem campo de Internet; `xiaomi_mesh_monitor/ui/main_window.py:335` lê `nested(network, "internet_available", "internet")` inexistente, resultando em `Internet: N/A` em todos os estados observados.
- **Passos mínimos de reprodução seguros:** Executar `MonitorService.startup()` ou abrir `MainWindow` e observar `internet_label.text()`.
- **Resultado esperado:** Medir separadamente PC→nó, PC→gateway e PC→Internet (latência, perda, jitter, resposta/disponibilidade).
- **Resultado observado:** Nenhuma sonda de Internet nem sonda dedicada de gateway (quando não descoberto como Xiaomi) é executada; `Internet: N/A` permanente.
- **Impacto:** Impossibilita distinguir queda/latência da Internet versus gargalo entre PC, nó Mesh e gateway.
- **Hipótese de causa:** Recurso descrito em `README.md` e `REQUIREMENTS_EVIDENCE_MATRIX.md` (`R-020`), mas omitido de `MonitorService` e `NetworkContext`.
- **Recomendação:** Adicionar sonda leve read-only para `network.gateway` e alvo(s) de Internet configuráveis/padrão (ex.: DNS público / conectividade HTTP/ICMP controlada), exibindo resultados separados no `MonitorState` e cabeçalho.
- **Arquivos/linhas e símbolos:** `collectors/external.py:40-81`, `diagnostics/service.py:99-210`, `models.py:40-50`, `xiaomi_mesh_monitor/ui/main_window.py:335-336`.
- **Correção aplicada:** Adicionadas sondas independentes para `internet_metrics` (`1.1.1.1`) e `gateway_metrics` (`NetworkContext.gateway_metrics`) em `MonitorService.startup()`/`refresh()`, além de cabeçalho `Internet: ONLINE/OFFLINE/N/A` na UI. Validado ao vivo em `docs/runtime-smoke.json`.
- **Status:** `FIXED (PENDING CODEX VERIFICATION)`

### `AG-009` — Falhas de protocolo e concorrência na autenticação/sessão MiWiFi (`nonce` repetido, confusão de erros, corrida de 401 e omissão de `code==0`)
- **Severidade:** `P1`
- **Requisito(s) afetado(s):** `R-009`, `R-011`, `R-012`, `R-024`
- **Evidência atual:**
  - `miwifi/auth.py:117-127` gera `nonce` uma única vez antes do loop `(preferred, alternate)`.
  - `miwifi/auth.py:138-143` retorna `None` tanto em `httpx.HTTPError` (timeout/offline) quanto em 404 ou rejeição (`401`/`code!=0`), fazendo `authenticate()` tentar o algoritmo alternativo e lançar erro genérico `"authentication rejected..."` mesmo em `ReadTimeout` (reproduzido localmente: 2 POSTs com mesmo `nonce` em `ReadTimeout`).
  - `miwifi/client.py:50-55,78-89` não possui `asyncio.Lock` em `_reauthenticate()`. Reprodução com 4 coletores em `collect_all` sobre token expirado disparou 4 `POST /login` simultâneos.
  - `miwifi/client.py:88-97` não verifica `payload.get("code") == 0`; respostas HTTP 200 com `{"code": 1523}` passam sem erro.
- **Passos mínimos de reprodução seguros:** Mockar `ReadTimeout` no login e verificar número de tentativas/`nonce`s/mensagem; mockar `401` para 4 coletores concorrentes e contar chamadas `/login`.
- **Resultado esperado:** Gerar `nonce` novo no fallback; diferenciar timeout/offline/endpoint ausente de senha rejeitada; serializar reautenticação com lock (1 login para todos os coletores); validar `code == 0` no JSON.
- **Resultado observado:** Reutiliza `nonce`, confunde timeout com senha inválida e dispara rajada de logins concorrentes.
- **Impacto:** Pode causar bloqueio temporário por anti-bruteforce do roteador ou falso diagnóstico de senha errada quando o roteador estiver lento/offline.
- **Hipótese de causa:** Implementação inicial sem máquina de estados de erro de rede/JSON nem lock assíncrono compartilhado.
- **Recomendação:** Mover criação de `nonce` para dentro do loop por tentativa, propagar erros de rede/HTTP 404 distintamente da rejeição de credencial (`code` 401/1582), proteger `_reauthenticate` com `asyncio.Lock` (double-check `_stok`) e validar `code == 0`.
- **Arquivos/linhas e símbolos:** `miwifi/auth.py:113-152`, `miwifi/client.py:50-97`.
- **Correção aplicada:** Novo `nonce` por tentativa, `asyncio.Lock` + single-flight `asyncio.shield` em `_reauthenticate`, verificação de `code == 0`, e distinção explícita de HTTP 404 / timeout / transporte / rejeição em `MiWifiAuthenticator._attempt()`. Validado em `tests/test_auth_nonce.py`, `tests/test_core.py` e `tests/test_antigravity_fixes.py`.
- **Status:** `FIXED (PENDING CODEX VERIFICATION)`

### `AG-010` — Gráficos não restauram histórico SQLite, resetam janela para 5 min a cada 5s e falta fallback de endereço manual na UI
- **Severidade:** `P1`
- **Requisito(s) afetado(s):** `R-020`, `R-023`
- **Evidência atual:**
  - `xiaomi_mesh_monitor/ui/main_window.py:106` mantém `self.history` apenas em RAM; na inicialização do `MainWindow`, `UI_PRE_RENDER_HISTORY_KEYS: 0` mesmo com `history.db` previamente populado (`HistoryStore.rows()` nunca é chamado pela UI).
  - `main_window.py:363` executa `self._draw_history(300)` incondicionalmente a cada refresh. Reprodução local registrou `CHART_INTERVALS_DRAWN: [300, 86400, 300]`.
  - `main_window.py:297` fixa `manual_hosts=()` sem campo ou diálogo para endereço manual em toda a UI.
- **Passos mínimos de reprodução seguros:** Pré-popular `history.db`, abrir `MainWindow` e observar `len(win.history)==0`; selecionar `24 h` (`86400s`), disparar `_render_state()` e verificar retorno a `300s`.
- **Resultado esperado:** Restaurar histórico do SQLite no startup, preservar o intervalo selecionado (`5m`/`30m`/`1h`/`6h`/`24h`) entre atualizações e permitir informar IP manual apenas quando necessário como fallback.
- **Resultado observado:** Histórico visual zera ao reiniciar, gráfico volta para `5 min` a cada 5 segundos e não existe input de IP manual na interface.
- **Impacto:** Perda funcional dos gráficos de `30 min`–`24 h` e ausência do fallback manual exigido quando a descoberta automática falha.
- **Hipótese de causa:** Armazenamento em memória separado do `HistoryStore`, janela fixa `300` em `_render_state()` e omissão de controle manual na aba `Diagnostics`.
- **Recomendação:** Carregar histórico recente do `HistoryStore.rows(since=...)` na inicialização, persistir o intervalo ativo (`self.selected_window_seconds`) e adicionar diálogo/campo opcional de IP manual validado como IPv4 privado na aba `Diagnostics`.
- **Arquivos/linhas e símbolos:** `xiaomi_mesh_monitor/ui/main_window.py:106,179-191,293-297,363,399-433`, `diagnostics/service.py`.
- **Correção aplicada:** Pré-carga de histórico SQLite no `__init__` (`_preload_persisted_history`), preservação de `_history_window_seconds` entre refreshes, e fallback manual privado na aba `Diagnostics`. Validado em `tests/test_antigravity_fixes.py::test_is_xiaomi_info_rejects_nonzero_code_and_main_window_queues_actions` e `tests/test_ui_smoke.py`.
- **Status:** `FIXED (PENDING CODEX VERIFICATION)`

### `AG-011` — Bypasses de validação de host/IP/URL (SSRF fora da LAN e injeção de flags em `ping`)
- **Severidade:** `P1`
- **Requisito(s) afetado(s):** `R-002`, `R-003`, `R-018`
- **Evidência atual:**
  - `discovery/routers.py:197-206` (`candidate_hosts` fallback) calcula `subnet.network_address + offset` sem chamar `valid_host()`. Reproduzido localmente para `26.0.0.0/8`: retornou `[('26.0.0.1', ...), ('26.0.0.254', ...), ('26.0.0.2', ...)]` (IPs públicos!).
  - `discovery/routers.py:220-227` (`manual_hosts`) aceita qualquer IP válido sem exigir IPv4 privado. Reproduzido localmente com `manual_hosts=("8.8.8.8",)`: sondou `['8.8.8.8']`.
  - `miwifi/client.py:31` e `miwifi/auth.py:71` aceitam qualquer `base_url` sem validar esquema `http`/`https` nem restringir host a IPv4 privado/local.
  - `collectors/external.py:45-77` passa `host` diretamente para `["ping", ..., host]` e `f"{scheme}://{host}/"` sem validação (aceita flags como `"-t"` ou caracteres de URL).
- **Passos mínimos de reprodução seguros:** Passar `NetworkContext(ipv4="26.0.0.10", subnet="26.0.0.0/8")` para `candidate_hosts()` ou `manual_hosts=("8.8.8.8",)` para `discover_routers()` com `MockTransport`.
- **Resultado esperado:** Garantir estritamente que alvos de descoberta, cliente MiWiFi e `ping` de roteadores sejam IPv4 privados válidos na LAN pretendida (ou hostname/IP válido explícito para a sonda de Internet separada).
- **Resultado observado:** Permite envio de requisições HTTP/HTTPS e `ping` para IPs públicos ou argumentos malformados.
- **Impacto:** Risco de SSRF para fora da LAN (ou metadata `169.254.169.254` via `manual_hosts`) e injeção de argumento no `ping`.
- **Hipótese de causa:** `valid_host()` foi aplicado só ao gateway/vizinhos, não ao fallback, `manual_hosts`, `base_url` ou `ExternalMetricsCollector`.
- **Recomendação:** Centralizar validador estrito de alvo LAN (`ipaddress.IPv4Address` privado, não loopback/link-local/multicast) em `candidate_hosts`, `manual_hosts`, `MiWifiClient`, `MiWifiAuthenticator` e `ExternalMetricsCollector`.
- **Arquivos/linhas e símbolos:** `discovery/routers.py:197-227`, `miwifi/client.py:31`, `miwifi/auth.py:71`, `collectors/external.py:45-77`.
- **Correção aplicada:** `valid_host()` aplicado também no fallback de `candidate_hosts()`, `_valid_lan_ipv4()` em `manual_hosts`, `validate_router_base_url()` em `MiWifiClient`/`MiWifiAuthenticator` e `validate_probe_host()` em `ExternalMetricsCollector`. Validado em `tests/test_discovery_hardening.py` e `tests/test_antigravity_fixes.py`.
- **Status:** `FIXED (PENDING CODEX VERIFICATION)`

### `AG-012` — Motor térmico ignora rede, faz falso positivo em `thermal_log` e tem falhas de lógica/tipo
- **Severidade:** `P1`
- **Requisito(s) afetado(s):** `R-013`, `R-017`
- **Evidência atual:**
  - `thermal/analyzer.py:18-71` nunca avalia qualidade de rede (`ping_ms`, `packet_loss_percent`, `jitter_ms`), apesar do requisito combinar sinais térmicos e de rede.
  - Linha 30 (`explicit_event`) busca substrings `"thrott"`/`"overheat"` e a linha 56 promove para `ThermalStatus.HOT` mesmo com `temperature_c=None` e `trip_point_c=None`. Reprodução local: `analyze_thermal({"thermal_log": "thermal throttling disabled"})` retornou `HOT`, `temperature_c=None`.
  - Linha 22 (`min(valid_trips)`) ignora tipo de trip point (`active` vs `passive`/`critical`).
  - Linha 54 exige `frequency_drop` para `POSSIBLE_THROTTLING`, tornando-o inalcançável sem `cpufreq`.
  - Linhas 24–25 usam `or`, tratando `0` legítimo como ausente; `_number()` aceita `bool` (`True`->`1.0`) e `NaN`/`inf`.
- **Passos mínimos de reprodução seguros:** Chamar `analyze_thermal({"thermal_log": "thermal throttling disabled"})` ou `analyze_thermal({"temperature_c": 95, "thermal_trip_points_c": [85], "cpu_load": 0.95, "cooling_states": [3], "thermal_log": "cpu throttled"})`.
- **Resultado esperado:** Negação explícita no log não vira `HOT` sem temperatura; ausência de `cpufreq` com `at_trip + high_load + cooling_active` permite `POSSIBLE THROTTLING`; sinais de rede compõem contexto rastreável; `0` não é tratado como `None`.
- **Resultado observado:** Falso `HOT` com temperatura `None` e impossibilidade de `POSSIBLE_THROTTLING` sem dados de frequência.
- **Impacto:** Falsos positivos/negativos no diagnóstico térmico do BE3600/BE5000.
- **Hipótese de causa:** Heurística simplificada sem parser de tipo de trip point, negação de log ou suporte a `0`/ausência de `cpufreq`.
- **Recomendação:** Exigir contexto positivo para eventos de log, diferenciar trip points passivos/críticos de ativos, incorporar sinais de degradação de rede nas razões/avaliação, substituir `or` por fallback explícito `is not None` e rejeitar `bool`/`NaN`/`inf` em `_number`.
- **Arquivos/linhas e símbolos:** `thermal/analyzer.py:11-71` (`_number`, `analyze_thermal`).
- **Correção aplicada:** Zonas pareadas (`_thermal_context`), `_first_number()` preservando `0`, exclusão de negações em `thermal_log`, exigência de `temperature_c` para `HOT`, suporte a `POSSIBLE_THROTTLING` sem `cpufreq`, rejeição de `bool`/`NaN` e inclusão de sinais de degradação de rede. Validado em `tests/test_thermal_hardening.py` e `tests/test_antigravity_fixes.py`.
- **Status:** `FIXED (PENDING CODEX VERIFICATION)`

### `AG-013` — Probe TCP passivo classifica portas `CLOSED` como `FILTERED/UNKNOWN` no Windows devido ao timeout < Winsock RST
- **Severidade:** `P1`
- **Requisito(s) afetado(s):** `R-015`
- **Evidência atual:** `discovery/ports.py:11-34` usa `timeout=0.8` por padrão (`1.2s` no `MonitorService`). No Windows (`ProactorEventLoop`/IOCP `ConnectEx`), o Winsock realiza retentativas SYN antes de emitir `ConnectionRefusedError` (`WinError 1225`). Reprodução empírica local contra porta local sem bind em `127.0.0.1` retornou `FILTERED/UNKNOWN` com `timeout=0.8` e `CLOSED` com `timeout=4.0` (latência de recusa medida: `~2.03s`), além de `ports.py:19` não checar `getattr(exc, "winerror", None) == 1225`.
- **Passos mínimos de reprodução seguros:** Ligar e fechar socket efêmero em `127.0.0.1`, chamar `await probe_port("127.0.0.1", port, timeout=0.8)` e `timeout=4.0`.
- **Resultado esperado:** Porta recusada rapidamente na LAN (`RST`) deve ser reportada como `CLOSED`.
- **Resultado observado:** Reportada como `FILTERED/UNKNOWN` em `0.8s` e `1.2s`.
- **Impacto:** Impede distinguir portas realmente fechadas de portas filtradas por firewall no Windows.
- **Hipótese de causa:** Timeout curto incompatível com o comportamento padrão de retransmissão SYN do `ConnectEx` no Windows (`~2s`).
- **Recomendação:** Aumentar timeout de probe TCP para `>= 2.5s` (ou `select`/socket não bloqueante curto para `RST` rápido) e incluir `winerror == 1225` na detecção de `CLOSED`, além de timeout em `writer.wait_closed()`.
- **Arquivos/linhas e símbolos:** `discovery/ports.py:11-34` (`probe_port`, `probe_ports`), `diagnostics/service.py:118`.
- **Correção aplicada:** Timeout padrão `2,5 s` (`max(self.discovery_timeout, 2.5)` no serviço), verificação de `winerror == 1225` e timeout em `writer.wait_closed()`. Validado em loopback real e ao vivo (`22/23 CLOSED` em `docs/runtime-smoke.json`).
- **Status:** `FIXED (PENDING CODEX VERIFICATION)`

### `AG-014` — Falhas de isolamento por roteador, concorrência `busy`, atualização pós-login e bloqueio da thread UI
- **Severidade:** `P1`
- **Requisito(s) afetado(s):** `R-011`, `R-012`, `R-019`, `R-026`, `R-028`
- **Evidência atual:**
  - `diagnostics/service.py:157` grava `self._passwords[ip] = password` **antes** do sucesso de `await client.authenticate(password)`.
  - `diagnostics/service.py:169-173` executa `reauthenticate` em loop sem `try/except` (falha em um roteador aborta o refresh de todos) e `asyncio.gather` (linhas 105, 173) sem `return_exceptions=True`.
  - `diagnostics/service.py:153` (`reauthenticate`) retorna `None`, logo `_operation_complete` (`main_window.py:311`) não atualiza estado nem dispara `refresh()` após o usuário fazer login!
  - `main_window.py:508-518` (`authenticate`) não verifica `self.busy`, permitindo corrida entre `authenticate` e `refresh`.
  - `main_window.py:82-92,533,552-571`: `Bridge.shutdown()` bloqueia a thread Qt até 10s sem cancelar tarefas pendentes (podendo encerrar `HistoryStore` durante escrita em andamento); `export()` e `ThermalExperimentStore` executam SQLite/arquivo na thread Qt; `QTimer.singleShot(100, self.startup)` não é cancelável ao fechar rápido.
- **Passos mínimos de reprodução seguros:** Inspecionar `MonitorService.reauthenticate`/`refresh` e `MainWindow.authenticate`/`closeEvent`/`export` e testar erro de senha em 1 de 2 roteadores em `refresh()`.
- **Resultado esperado:** Falha de login em um roteador não derruba os outros; senha errada não sobrescreve senha válida anterior; login bem-sucedido atualiza a UI imediatamente; encerramento e exportação não travam nem disputam o SQLite.
- **Resultado observado:** Aborto em cascata, UI desatualizada pós-login, corrida de `busy` e I/O síncrono na GUI.
- **Hipótese de causa:** Falta de controle de estado concorrente e separação de ciclo de vida entre GUI e worker.
- **Recomendação:** Persistir `self._passwords[ip]` somente após sucesso de `authenticate()`; usar `return_exceptions=True` por roteador; disparar `refresh()` após login bem-sucedido; proteger `authenticate` com fila/`busy`; mover export/A-B para o `Bridge` e cancelar tarefas antes de fechar `store`.
- **Arquivos/linhas e símbolos:** `diagnostics/service.py:105,153-181`, `xiaomi_mesh_monitor/ui/main_window.py:82-92,117,309-316,508-571`.
- **Correção aplicada:** `self._passwords[ip]` salvo só após sucesso, isolamento por roteador com `return_exceptions=True`, fila `_run_or_queue`/`_drain_queued_action` para cliques com `busy`, refresh imediato pós-login, e drenagem `wait_futures` + cancelamento no `Bridge.shutdown()`. Validado em `tests/test_lifecycle_hardening.py`, `tests/test_service_shutdown.py`, `tests/test_antigravity_fixes.py` e 3 ciclos de EXE (`0` erros de shutdown).
- **Status:** `FIXED (PENDING CODEX VERIFICATION)`

### `AG-015` — Lacunas de sanitização de segredos em texto livre e graves contradições na documentação / proveniência do EXE
- **Severidade:** `P1`
- **Requisito(s) afetado(s):** `R-010`, `R-026`, `R-029`, `R-030`, `R-033`
- **Evidência atual:**
  - `storage/database.py:16-20`: `_STOK_IN_TEXT` só mascara `[;/]stok=...`, deixando intactos `?stok=`, `&stok=`, `stok=`, `Cookie: sysauth=...`, `Authorization: Bearer ...` e `password=...` em strings (reproduzido localmente em 2026-12-14T00:32). `_SENSITIVE_KEY` também omite `passphrase`, `sysauth`, `nonce`, `wifipwd` e chaves de identificação definidas em `docs/endpoint-catalog.json`.
  - Antes do rebuild desta auditoria, `dist/XiaomiMeshMonitor.exe` tinha `72.820.813` bytes (`2026-12-14 00:20`, `SHA-256 DCC5D92D...`, resíduo da branch não mesclada `fix/thermal-cpu-normalization` `5ed6169`), divergindo do registrado em `docs/IMPLEMENTATION_REPORT.md:166-171` (`70.456.981` bytes, `2026-09-18 22:02`, `0551D413...`), e após rebuild em `main` passou a `70.793.139` bytes (`DE1F5A05...`).
  - `docs/REQUIREMENTS_EVIDENCE_MATRIX.md` marca `PASS` falso em `R-017` (SSH morto), `R-020` (sem Internet/gateway), `R-025` (sem fallback manual na UI) e `R-028` (3 logs vazios), e `docs/runtime-smoke.json` não contém `jitter_ms`, `http_response_ms` nem Internet.
- **Passos mínimos de reprodução seguros:** Executar `sanitize("Cookie: sysauth=ABC; password=123; ?stok=XYZ")`; comparar `docs/REQUIREMENTS_EVIDENCE_MATRIX.md` e `docs/IMPLEMENTATION_REPORT.md` com o código em `main`.
- **Resultado esperado:** Sanitização abrangente de segredos e documentação fiel ao código/binário atual.
- **Resultado observado:** Vazamentos de padrões comuns de segredo em strings e documentação em desacordo direto com o código de `main`.
- **Impacto:** Risco de exposição de segredos em exports e indução de aprovação falsa baseada em documentação desatualizada.
- **Hipótese de causa:** Desenvolvimento continuou em branch paralela (`fix/thermal-cpu-normalization`) sem atualização ou mesclagem coerente na `main`.
- **Recomendação:** Ampliar `_SENSITIVE_KEY` e regexes de redação em `storage/database.py`, sincronizar/mesclar correções em `main` e regenerar documentação e matriz somente após evidência real.
- **Arquivos/linhas e símbolos:** `storage/database.py:16-40`, `docs/IMPLEMENTATION_REPORT.md:156-190`, `docs/REQUIREMENTS_EVIDENCE_MATRIX.md:9-40`, `docs/runtime-smoke.json`.
- **Correção aplicada:** Expandido `_SENSITIVE_KEY` e regexes de `sanitize()` para `?stok=`, `sysauth=`, `Authorization: Bearer`, `Cookie:`, `password=`; mesclada branch paralela, reconstruído EXE (`SHA-256 75E0C266...`) e alinhados `IMPLEMENTATION_REPORT.md`, `REQUIREMENTS_EVIDENCE_MATRIX.md` e `runtime-smoke.json`.
- **Status:** `FIXED (PENDING CODEX VERIFICATION)`

---

## P2 — Médio

### `AG-016` — Arquivos de log `discovery.log`, `api.log` e `thermal.log` ficam vazios (0 bytes) e bibliotecas de terceiros poluem `application.log`
- **Severidade:** `P2`
- **Requisito(s) afetado(s):** `R-027`
- **Evidência atual:** `xiaomi_mesh_monitor/app/logging_setup.py:8,40` cria loggers `xiaomi_mesh_monitor.{discovery,api,thermal}`, mas nenhum módulo de `discovery/`, `collectors/`, `miwifi/`, `ssh/`, `thermal/` ou `diagnostics/` instancia `logging.getLogger()`. Teste isolado em diretório temporário provou `api.log: 0`, `discovery.log: 0`, `thermal.log: 0`. Além disso, `root.setLevel(logging.INFO)` sem silenciar `httpx`/`httpcore` permite que `httpx` registre URLs `INFO` no root logger.
- **Passos mínimos de reprodução seguros:** Chamar `configure_logging()` em diretório temporário, executar descoberta/coleta/análise térmica e inspecionar os 4 arquivos de log.
- **Resultado esperado:** Logs estruturados e contextuais em `application.log`, `discovery.log`, `api.log` e `thermal.log`, sem segredos e sem ruído de URLs `httpx`.
- **Resultado observado:** Apenas `application.log` recebe mensagens de exceção da UI; os outros 3 permanecem em 0 bytes na branch `main`.
- **Impacto:** Dificulta diagnóstico em campo e contradiz `README.md:48` e `R-028` (`REQUIREMENTS_EVIDENCE_MATRIX.md:36`).
- **Hipótese de causa:** Infraestrutura de logging configurada sem instrumentação nos módulos de backend.
- **Recomendação:** Instrumentar os módulos sob os loggers nomeados (`xiaomi_mesh_monitor.discovery`, `.api`, `.thermal`) e elevar o nível de `httpx`/`httpcore` para `WARNING`.
- **Arquivos/linhas e símbolos:** `xiaomi_mesh_monitor/app/logging_setup.py:8,21-43`, `discovery/`, `collectors/`, `miwifi/`, `thermal/`.
- **Correção aplicada:** Loggers dedicados instrumentados na mesclagem (`discovery`, `api`, `thermal`) e `httpx`/`httpcore` ajustados para `WARNING` em `configure_logging()`. Validado em `tests/test_antigravity_fixes.py` e execução real do EXE (`discovery.log` populado).
- **Status:** `FIXED (PENDING CODEX VERIFICATION)`

### `AG-017` — Subprocessos Windows sem `CREATE_NO_WINDOW`, vazamento de `ping.exe`, codepage OEM PT-BR e `route -n` inválido
- **Severidade:** `P2`
- **Requisito(s) afetado(s):** `R-001`, `R-018`, `R-030`
- **Evidência atual:**
  - `collectors/external.py:51` e `discovery/network.py:22` não passam `creationflags=subprocess.CREATE_NO_WINDOW` no Windows, causando flashes de janela console quando o executável roda com `console=False` (`XiaomiMeshMonitor.spec:37`).
  - `collectors/external.py:54-58` não chama `process.kill()`/`await process.wait()` quando `asyncio.wait_for` dispara `TimeoutError`, deixando processos `ping.exe` órfãos.
  - `collectors/external.py:59` e `discovery/network.py:26` decodificam saída Windows OEM (CP850/CP437) como UTF-8 (`errors="replace"`), corrompendo acentos em adaptadores PT-BR; `external.py:18` faz fallback para texto não-TTL caso não haja linha `TTL=`.
  - `discovery/network.py:100` tenta `["route", "-n"]` no Windows (inválido; seria `route print -4`).
- **Passos mínimos de reprodução seguros:** Executar `ExternalMetricsCollector(timeout=0.05)._ping("192.0.2.1")` ou `discover_network()` em Windows PT-BR sem PowerShell.
- **Resultado esperado:** Execução silenciosa sem flash de CMD, limpeza de subprocesso em timeout, encoding correto no Windows e fallback válido.
- **Resultado observado:** Flashes de console em GUI empacotada e subprocesso órfão em timeout.
- **Hipótese de causa:** Omissão de flags específicas de Windows em `subprocess` e `asyncio.create_subprocess_exec`.
- **Recomendação:** Passar `CREATE_NO_WINDOW` no Windows, encerrar/aguardar processo em `TimeoutError`, forçar UTF-8 no PowerShell (`[Console]::OutputEncoding`) ou usar `device_encoding`/`mbcs` no `ping`, remover fallback de `timing_text` sem `TTL=` e corrigir fallback de rota no Windows.
- **Arquivos/linhas e símbolos:** `collectors/external.py:15-37,45-60`, `discovery/network.py:21-30,78-109`.
- **Correção aplicada:** `CREATE_NO_WINDOW` em `network.py` e `external.py`, `process.kill()`/`wait()` em `TimeoutError`, UTF-8 no PowerShell + OEM no `ping`, `route print -4` no fallback Windows e remoção de fallback sem `TTL=` em `parse_ping_output()`. Validado em `tests/test_antigravity_fixes.py`.
- **Status:** `FIXED (PENDING CODEX VERIFICATION)`

### `AG-018` — Ações externas (`OPEN WEB UI`, `SSH`, `TELNET`) sem validação de IP, risco de argumento `wt.exe`/`telnet` e `http://` fixo
- **Severidade:** `P2`
- **Requisito(s) afetado(s):** `R-022`
- **Evidência atual:**
  - `xiaomi_mesh_monitor/ui/main_window.py:472-489` passa `ip` sem `ipaddress.ip_address()` para `webbrowser.open(f"http://{ip}")`, `["wt.exe", "new-tab", "ssh", f"root@{ip}"]` (onde `;` em `wt.exe` atua como separador de subcomandos) e `["telnet", ip]`.
  - `open_web` força `http://` mesmo quando só `443` (`OPEN`) estiver disponível, e `RouterCard` (`widgets.py:94-107`) mantém `OPEN WEB UI` habilitado mesmo com portas 80 e 443 não abertas ou `ip == ""`.
  - `_open_terminal` depende de `wt.exe` sem fallback (`cmd.exe`/`powershell.exe`) e `telnet` não existe nativamente no Windows 11.
- **Passos mínimos de reprodução seguros:** Inspecionar `MainWindow.open_web`/`open_ssh`/`open_telnet`/`_open_terminal` e `RouterCard.__init__`.
- **Resultado esperado:** Validar `ipaddress.IPv4Address(ip)` privado antes de qualquer ação externa, escolher `https://` quando adequado, desabilitar `OPEN WEB UI` sem 80/443 abertos e prover fallback seguro de terminal.
- **Resultado observado:** Sem validação de IP e sem fallback de terminal ou seleção de esquema HTTPS.
- **Impacto:** Risco de injeção de subcomando/argumento caso IP não confiável chegue ao card e falha silenciosa de ações em sistemas sem `wt.exe`/`telnet`.
- **Hipótese de causa:** Implementação mínima das ações sem camada de validação nem checagem de disponibilidade de cliente no Windows.
- **Recomendação:** Validar `ipaddress.IPv4Address` privado em cada handler, escolher esquema pela porta aberta (80/443), desabilitar `OPEN WEB UI` se nem 80 nem 443 forem `OPEN` e checar `shutil.which` antes de abrir terminal.
- **Arquivos/linhas e símbolos:** `xiaomi_mesh_monitor/ui/main_window.py:472-490`, `xiaomi_mesh_monitor/ui/widgets.py:93-108`.
- **Correção aplicada:** Validação `_validated_private_ip()`, detecção `https://` quando 443 aberta sem 80, gating de `Open web UI` em `RouterCard`, checagem de `shutil.which("telnet")` e fallback `cmd.exe` quando `wt.exe` ausente.
- **Status:** `FIXED (PENDING CODEX VERIFICATION)`

### `AG-019` — Fragilidades no protocolo MiWiFi/descoberta: regex `key`, `_is_xiaomi_info` permissivo, TLS `verify=False` silencioso, sem limite de corpo/recursão
- **Severidade:** `P2`
- **Requisito(s) afetado(s):** `R-004`, `R-005`, `R-009`, `R-010`, `R-011`
- **Evidência atual:**
  - `miwifi/auth.py:83` casa `accesskey="1"` antes de `var key = "real_key"` (reproduzido: extraiu `'1'`).
  - `miwifi/auth.py:55-58` e `ssh/collector.py:34-39`: `AuthResult.stok` e `SshCredentials.password` não têm `repr=False`.
  - `miwifi/client.py:88-89` não limpa `self._stok = None` se `_reauthenticate()` falhar, mantendo `authenticated == True` com token vencido.
  - `discovery/routers.py:106-118` aceita qualquer JSON com `"model"`, `"hardware"` ou `"displayName"` sem exigir `code == 0` ou campos específicos Xiaomi; `httpx` não limita tamanho de resposta nem trata `RecursionError` em JSON profundamente aninhado.
  - `discovery/routers.py:231`, `miwifi/auth.py:80,120`, `miwifi/client.py:34` usam `verify=False` sem qualquer indicação/aviso ao usuário, e `miwifi/` não fixa `follow_redirects=False` nas chamadas HTTP.
- **Passos mínimos de reprodução seguros:** Passar HTML contendo `<a accesskey="1">` para `MiWifiAuthenticator._challenge()`; chamar `repr(AuthResult("tok", AuthAlgorithm.SHA256))`.
- **Resultado esperado:** Regex ancorada com `\b`, `repr=False` em credenciais/tokens, limpeza de `_stok` na falha, limite de payload e sinalização explícita de HTTPS não verificado.
- **Resultado observado:** Extração corrompida por `accesskey`, tokens visíveis em `repr()` e `verify=False` opaco.
- **Hipótese de causa:** Falta de endurecimento de parsing HTTP/HTML e rastreio de estado TLS.
- **Recomendação:** Ancorar `\bkey\b`, exigir combinação de campos Xiaomi + `code == 0` (quando presente), limitar tamanho de resposta, passar `follow_redirects=False` explícito, usar `repr=False` em `AuthResult.stok`/`SshCredentials.password` e expor estado TLS não verificado na UI.
- **Arquivos/linhas e símbolos:** `miwifi/auth.py:55-58,80-152`, `miwifi/client.py:34,78-97`, `discovery/routers.py:106-148,231`, `ssh/collector.py:34-39`.
- **Correção aplicada:** Lookbehind em `\bkey\b`, `repr=False` em `AuthResult.stok` e `SshCredentials.password`, limpeza de `_stok` ao falhar reauth, `code == 0` em `_is_xiaomi_info`, limite de payload (1–2 MB), `RecursionError` e `follow_redirects=False` explícito.
- **Status:** `FIXED (PENDING CODEX VERIFICATION)`

### `AG-020` — UX e resiliência da UI: métricas velhas quando offline, destruição de cards a cada 5s, tabelas editáveis e alertas apagados
- **Severidade:** `P2`
- **Requisito(s) afetado(s):** `R-013`, `R-019`, `R-021`
- **Evidência atual:**
  - `diagnostics/service.py:185-194` copia `previous.metrics`, mantendo dados velhos (`mesh_topology`, `devices`, etc.) quando o roteador cai (`online=False`).
  - `xiaomi_mesh_monitor/ui/main_window.py:344-361` destrói e recria todos os `RouterCard` a cada 5s (`deleteLater()`), perdendo foco de teclado/scroll.
  - `widgets.py:60-77` nunca renderiza `online`, `last_seen` nem `errors` no card.
  - `main_window.py:211-216` deixa `network_table` e `router_table` editáveis (`EditTriggers` padrão); editar a célula IP altera o alvo usado por `_reauthenticate_selected()`.
  - `main_window.py:307,397,470` apaga alertas da barra de status após 5s, sobrescreve erros de `_operation_failed` em `diagnostics_text`, dispara warning+critical juntos para temperatura crítica e não valida `warning <= critical`.
- **Passos mínimos de reprodução seguros:** Observar `MainWindow` com roteador offline (`online=False`, `errors=("timeout",)`) e duplo-clique em célula da `router_table`.
- **Resultado esperado:** Cards atualizam in-place mantendo foco, exibem estado offline/último contato/erros, tabelas diagnósticas são somente leitura e alertas persistem/são logados sem sobrescrita silenciosa.
- **Resultado observado:** Cards não distinguem offline de online visualmente, foco é destruído a cada 5s e tabelas são editáveis.
- **Hipótese de causa:** Renderização simplificada por reconstrução completa e ausência de painel dedicado de alertas/erros.
- **Recomendação:** Atualizar `RouterCard` in-place por IP, exibir badges de `ONLINE/OFFLINE`, `last_seen` e erros, configurar `NoEditTriggers` nas tabelas, limpar/marcar métricas antigas quando offline e separar log de alertas da barra de status transitória.
- **Arquivos/linhas e símbolos:** `diagnostics/service.py:185-209`, `xiaomi_mesh_monitor/ui/main_window.py:211-216,317-370,397,441-470`, `xiaomi_mesh_monitor/ui/widgets.py:53-109`.
- **Correção aplicada:** Badges `ONLINE/OFFLINE` e contagem de erros no `RouterCard`, `NoEditTriggers` nas tabelas diagnósticas, preservação de `_recent_failures`, unwrapping de enum e validação de temperatura crítica vs warning nos alertas.
- **Status:** `FIXED (PENDING CODEX VERIFICATION)`

### `AG-021` — Bugs no `HistoryStore` (timezone em `prune`, CSV, lock/corrupção), `ThermalExperimentStore` e `scripts/live_smoke.py`
- **Severidade:** `P2`
- **Requisito(s) afetado(s):** `R-020`, `R-025`, `R-026`, `R-028`
- **Evidência atual:**
  - `storage/database.py:95` (`prune`) omite `.astimezone(UTC)` no `cutoff`, gerando comparação lexicográfica errada se `now` tiver offset diferente de UTC (enquanto `observed_at` e `rows(since=...)` usam UTC).
  - `storage/database.py:136-149` omite a coluna `errors` do CSV e não neutraliza prefixos de fórmula (`=`, `+`, `-`, `@`) — confirmado localmente (`csv has errors col: False`, `csv formula unescaped: True`). TXT gera NDJSON em vez de relatório legível. Falta `PRAGMA busy_timeout` e recuperação se SQLite estiver corrompido.
  - `xiaomi_mesh_monitor/app/thermal_experiments.py:15-17` não cria diretório pai (`mkdir`), não usa WAL/lock nem política de retenção.
  - `scripts/live_smoke.py:11` falha com `ModuleNotFoundError: No module named 'diagnostics'` ao ser invocado como script (`python scripts/live_smoke.py`).
- **Passos mínimos de reprodução seguros:** Exportar métrica `=CMD|...` para CSV; executar `.venv312\Scripts\python.exe scripts\live_smoke.py --help`.
- **Resultado esperado:** `prune()` converte para UTC; CSV escapa fórmulas e inclui `errors`; `ThermalExperimentStore` cria diretório pai com segurança; `live_smoke.py` roda tanto via `-m` quanto direto.
- **Resultado observado:** CSV sem escape nem `errors`, `prune()` sensível a fuso horário e `live_smoke.py` falha fora de `-m`.
- **Hipótese de causa:** Casos de borda não cobertos pelos testes atuais.
- **Recomendação:** Normalizar `cutoff` em `.astimezone(UTC)`, neutralizar células iniciadas por `=+-@\t\r` no CSV, adicionar `busy_timeout`/tratamento de DB corrompido e ajustar `sys.path` ou documentação de invocação em `scripts/live_smoke.py`.
- **Arquivos/linhas e símbolos:** `storage/database.py:44-152`, `xiaomi_mesh_monitor/app/thermal_experiments.py:15-30`, `scripts/live_smoke.py:1-12`.
- **Correção aplicada:** `prune()` com `.astimezone(UTC)`, `PRAGMA busy_timeout=5000` + recuperação de DB corrompido, coluna `errors` + `_csv_safe` contra formula injection no CSV, `mkdir`/retenção em `ThermalExperimentStore` e ajuste de `sys.path` em `scripts/live_smoke.py`. Validado em `tests/test_antigravity_fixes.py`.
- **Status:** `FIXED (PENDING CODEX VERIFICATION)`

### `AG-022` — Supply chain sem lock determinístico, `.venv312` contaminado, `build.bat` incompatível com Python 3.14 e testes fracos/enganosos
- **Severidade:** `P2`
- **Requisito(s) afetado(s):** `R-028`, `R-029`, `R-033`
- **Evidência atual:**
  - `requirements.txt:2-6` e `requirements-dev.txt:2-6` usam apenas `>=` (exceto `PySide6==6.8.3`), permitindo drift (`paramiko` instalou `5.0.0`, `pyqtgraph` `0.14.0`, `numpy` `2.5.3`).
  - `pyproject.toml:10` exige `>=3.12`, mas `.venv` em Python `3.14.2` tem `PySide6 6.11.2` porque `PySide6==6.8.3` falha em 3.14 — logo `build.bat` quebra em máquinas limpas com Python 3.14 padrão.
  - `.venv312` contém pacotes não declarados (`PySide6-Fluent-Widgets==1.11.3`, `PySideSix-Frameless-Window==0.8.2`, `darkdetect==0.8.0`, `pywin32==312`), `build.bat` executa `pip install --upgrade pip` online a cada build e não limpa `dist/XiaomiMeshMonitorDir/` (obsoleto de `2026-09-18`).
  - Os 18 testes em `tests/` não cobrem `MonitorService`, `ssh`, `discovery.network`, `discovery.ports`, `ExternalMetricsCollector`, `logging_setup`, `prune`/`csv`/`txt`, e `tests/test_ui_smoke.py` tem `FakeService.reauthenticate` incompatível com o real e não verifica `"N/A"`.
- **Passos mínimos de reprodução seguros:** Comparar `requirements*.txt` com `.venv312\Scripts\python.exe -m pip list` e ler `tests/test_ui_smoke.py`, `tests/test_thermal_experiments.py` e `tests/test_core.py`.
- **Resultado esperado:** Dependências fixadas/lockfile reproduzível, `requires-python` compatível com `PySide6==6.8.3` (`<3.14` ou upgrade coordenado), build limpo sem internet obrigatória e suíte de testes que cubra contratos reais.
- **Resultado observado:** Drift de versões, ambiente `.venv312` com sobras de outra branch e testes com falsos negativos.
- **Hipótese de causa:** Falta de lockfile (`uv.lock`/`requirements.lock`), compartilhamento de `.venv312` entre branches e cobertura de testes construída em cima de mocks divergentes.
- **Recomendação:** Gerar lockfile fixo com hashes ou pins exatos, restringir `requires-python` (ex.: `>=3.12,<3.14`) coerente com `PySide6==6.8.3`, limpar `dist/` no `build.bat` e adicionar testes reais de contrato para `MonitorService`, UI, `ssh`, `ports`, `network` e `prune`/`csv`/`txt`.
- **Arquivos/linhas e símbolos:** `requirements.txt`, `requirements-dev.txt`, `pyproject.toml`, `build.bat`, `XiaomiMeshMonitor.spec`, `tests/*`.
- **Correção aplicada:** Dependências fixadas em `requirements*.txt` e `pyproject.toml` (`requires-python = ">=3.12,<3.14"`), limpeza de `dist\XiaomiMeshMonitorDir` no `build.bat` e ampliação da suíte para `91` testes (`tests/test_antigravity_fixes.py` + testes da branch mesclada).
- **Status:** `FIXED (PENDING CODEX VERIFICATION)`

---

## P3 — Baixo

### `AG-023` — Higiene menor de código, empacotamento e UI
- **Severidade:** `P3`
- **Requisito(s) afetado(s):** `R-019`, `R-028`, `R-030`
- **Evidência atual:**
  - `isinstance(value, (int, float))` aceita `bool` em `main_window.py:411,463` e `thermal_experiments.py:76`.
  - Ausência de ícone da janela/EXE (`app/main.py`, `XiaomiMeshMonitor.spec`) e de metadados de versão (`version_file`) no executável.
  - `QFileDialog.getSaveFileName` (`main_window.py:528`) sem filtro de extensão.
  - Nome do app diverge entre `QApplication.setApplicationName("Xiaomi Mesh Monitor")` e `QSettings("Gui1Kk", "XiaomiMeshMonitor")`.
  - Funções mortas não utilizadas: `_deep_value` (`diagnostics/service.py:26-39`) e `is_frozen` (`xiaomi_mesh_monitor/app/paths.py:31-32`).
  - `pyproject.toml:21` define script `xiaomi-mesh-monitor = "xiaomi_mesh_monitor.__main__:main"`, enquanto `launcher.py` importa `xiaomi_mesh_monitor.app.main:main`.
- **Passos mínimos de reprodução seguros:** Inspecionar os arquivos citados e propriedades do executável `dist/XiaomiMeshMonitor.exe`.
- **Resultado esperado:** Exclusão de `bool` em verificações numéricas, ícone e metadados no EXE, filtros em diálogos e remoção de código morto.
- **Resultado observado:** Detalhes ausentes ou inconsistentes sem bloquear funcionamento essencial.
- **Impacto:** Cosmético / dívida técnica menor.
- **Hipótese de causa:** Polimento pendente da entrega inicial.
- **Recomendação:** Endereçar após correção dos itens P0–P2.
- **Arquivos/linhas e símbolos:** `xiaomi_mesh_monitor/ui/main_window.py:107,411,463,528`, `xiaomi_mesh_monitor/app/thermal_experiments.py:76`, `XiaomiMeshMonitor.spec`, `diagnostics/service.py:26-39`, `xiaomi_mesh_monitor/app/paths.py:31-32`, `pyproject.toml:21`.
- **Correção aplicada:** Exclusão de `bool` nos checks numéricos da UI, criação de `assets/app_icon.ico` + `setWindowIcon` + `.spec`, filtros de extensão em `QFileDialog`, remoção de `_deep_value` morto e uso de `is_frozen()` em `resource_path()`.
- **Status:** `FIXED (PENDING CODEX VERIFICATION)`

### `AG-024` — Endereços MAC reais da LAN e IPv4 de VPN em artefatos históricos + normalização parcial de `newEncryptMode`
- **Severidade:** `P3`
- **Requisito(s) afetado(s):** `R-009`, `R-033`
- **Evidência atual:**
  - Scan de segredos em `docs/live-network-evidence.json` (linhas 50, 56, 62, 71, 103) e `docs/live-network-report.md` (linhas 21, 22, 44–46) detectou endereços MAC reais da LAN e IPv4 do adaptador `Radmin VPN` sem mascaramento, embora `docs/endpoint-catalog.json` classifique `mac` para redação.
  - `miwifi/auth.py:37` (`expected_algorithm`) aceita `(1, "1", True, "true")`, mas não normaliza `"True"`/`" 1 "`.
- **Passos mínimos de reprodução seguros:** Executar varredura de regex de MAC em `docs/live-network-*` e chamar `expected_algorithm({"newEncryptMode": "True"})`.
- **Resultado esperado:** Redigir/mascarar identificadores desnecessários em relatórios públicos e normalizar string `newEncryptMode` com `.strip().lower()`.
- **Resultado observado:** MACs expostos na doc histórica e `"True"` cai para SHA1 antes do fallback.
- **Impacto:** Exposição menor de identificadores de hardware no histórico git e 1 fallback extra evitável em string atípica.
- **Hipótese de causa:** Captura histórica colada sem redação completa de MACs.
- **Recomendação:** Mascarar MACs/IP de VPN nos docs históricos se forem mantidos no repositório e normalizar `str(value).strip().lower()` em `expected_algorithm`.
- **Arquivos/linhas e símbolos:** `docs/live-network-evidence.json`, `docs/live-network-report.md`, `miwifi/auth.py:33-37`.
- **Correção aplicada:** Redigidos os MACs reais e o IPv4 de VPN em `docs/live-network-evidence.json` e `docs/live-network-report.md` (além do DNS EUI-64 em `docs/runtime-smoke.json`), e normalizada string em `expected_algorithm()`.
- **Status:** `FIXED (PENDING CODEX VERIFICATION)`
