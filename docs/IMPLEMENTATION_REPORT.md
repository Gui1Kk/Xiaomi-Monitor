# Xiaomi Mesh Monitor — relatório de implementação

Data desta consolidação: 2026-09-18, fuso `America/Cuiaba`.

Este documento registra o que foi implementado no repositório, o que foi
exercitado e o que continua limitado pelo firmware/ambiente. Ele não substitui
a auditoria independente do AntiGravity; serve como evidência de handoff para
essa auditoria.

## Escopo e limites

O produto é um monitor desktop Windows, escrito em Python/PySide6, para
descoberta e diagnóstico **somente leitura** de roteadores Xiaomi/MiWiFi. Não
há reinício, reset, alteração de firmware, alteração de Wi-Fi/Mesh, habilitação
de SSH/Telnet, brute force, varredura ampla ou teste de carga destrutivo.

A senha administrativa é recebida somente pelo campo de login da interface e
permanece em memória durante a sessão. Senha, hash, nonce, cookie e `stok` não
são gravados no SQLite, nos exports, nos relatórios ou nos logs. O valor
fornecido pelo usuário não foi inserido em nenhum arquivo ou comando de shell.

## Entregas por fase

### Orquestração e agentes

O trabalho foi dividido em quatro trilhas independentes:

1. descoberta real da LAN, sem autenticação e sem alteração de roteadores;
2. pesquisa MiWiFi/BE3600/BE5000, autenticação e catálogo de endpoints;
3. núcleo de backend, collectors, armazenamento, térmica e testes;
4. handoff do prompt mestre para AntiGravity.

O prompt independente está em
[`ANTIGRAVITY_EXTREME_REVIEW_PROMPT.md`](ANTIGRAVITY_EXTREME_REVIEW_PROMPT.md).
Ele exige Gemini Flash 3.8 High quando disponível, goal, reflexão, agentes com
proprietários isolados, RED TEAM, QA, code review, testes extremos, registro
obrigatório em `docs/antigravity/` e gate `APPROVED`/`RETURN_TO_CODEX`.

### Descoberta de rede

- interface, IPv4, prefixo, subnet, gateway, DNS, rotas e vizinhos são
  descobertos pelo Windows;
- gateway e vizinhos têm prioridade; o fallback é limitado e não executa um
  ping sweep indiscriminado;
- candidatos são filtrados para unicast privado da subnet, excluindo o próprio
  computador, multicast, broadcast, link-local e endereços fora da subnet;
- são testadas as duas variantes conhecidas de `init_info`, em HTTP e HTTPS,
  sem seguir redirect para outro host;
- portas TCP 22, 23, 80 e 443 são classificadas como `OPEN`, `CLOSED` ou
  `FILTERED/UNKNOWN`.

### Identidade e topologia

O parser aceita respostas Xiaomi com campos escalares e estruturas aninhadas,
normalizando modelo, revisão/hardware, firmware e nome. `child_router=0` é
tratado como ambíguo: gateway, ordem de descoberta, proximidade física,
hostname ou MAC não promovem automaticamente um equipamento a `MAIN`.

O papel só pode evoluir para `MAIN/CONTROLLER` ou `MESH NODE` com evidência
explícita da topologia autenticada. Isso evita afirmar uma relação que o
firmware observado ainda não comprovou.

### MiWiFi e sessão

- algoritmo preferido é selecionado por `newEncryptMode`;
- SHA-1 e SHA-256 usam a fórmula esperada pelo firmware (`nonce` + hash
  interno), com no máximo um fallback controlado;
- o login usa a rota LuCI conhecida e não aceita `stok` manual do usuário;
- uma resposta 401 pode renovar a sessão uma única vez;
- falha de timeout, endpoint ausente e rejeição de autenticação são estados
  distintos;
- a correção mais recente consulta `/cgi-bin/luci/web` depois da raiz quando a
  raiz contém apenas o redirect JavaScript. Esse é o formato observado no
  firmware 1.0.87 durante o QA.

### Collectors e cadência

Os collectors de sistema, WAN, Mesh e dispositivos são independentes. Falha
de um endpoint não descarta os demais. Dado ausente permanece `None`/N/A e
zero legítimo é preservado.

Cadência definida no serviço:

| Grupo | Intervalo |
|---|---:|
| sistema/WAN | 5 s |
| Mesh | 10 s |
| dispositivos | 30 s |

`wifi_detail_all` e rotas equivalentes potencialmente capazes de revelar
credenciais não fazem parte dos collectors padrão.

### Métricas externas, térmica e SSH

- ping, perda, jitter aproximado e tempo HTTP são medidos separadamente para
  roteadores e Internet;
- o parser suporta saída Windows em português e inglês;
- a análise térmica exige sinais combinados (temperatura, trip point, carga,
  frequência, cooling state e eventos) para afirmar throttling;
- temperatura alta isolada nunca vira `THERMAL THROTTLING CONFIRMED`;
- SSH/Paramiko existe como collector read-only, mas só é habilitado quando a
  porta estiver realmente disponível e houver credencial válida fornecida pelo
  usuário;
- comandos e arquivos Linux/OpenWrt ausentes resultam em dados insuficientes.

### UI e persistência

A interface PySide6 contém dashboard por roteador, cards de estado, abas de
histórico, gráficos nos intervalos de 5 min/30 min/1 h/6 h/24 h, diagnóstico,
alertas, teste térmico A/B passivo, exportação e ações externas condicionadas
às portas observadas. O loop assíncrono dos collectors fica em thread própria
para manter o `AsyncClient` no loop correto e o fechamento aguarda os recursos.

O histórico usa SQLite com retenção limitada. JSON, CSV e TXT são exportados
com sanitização de tokens, cookies e credenciais. Os logs separados de
aplicação, descoberta, API e térmica passam por filtro de dados sensíveis.

## Evidência live registrada

O relatório completo está em [`live-network-report.md`](live-network-report.md)
e o resultado sanitizado do serviço em [`runtime-smoke.json`](runtime-smoke.json).
Em 2026-09-18, sem autenticação:

| Equipamento | Identidade observada | Papel | Rede |
|---|---|---|---|
| BE3600 | RD15, firmware 1.0.87, `192.168.31.1` | Gateway IPv4 efetivo; Mesh ainda não comprovado | HTTP/HTTPS abertos; 22/23 `FILTERED/UNKNOWN` |
| BE5000 | RD18, firmware 1.0.87, `192.168.31.238` | Não é gateway; node consistente com a topologia informada, mas não confirmado pela API | HTTP/HTTPS abertos; 22/23 `FILTERED/UNKNOWN` |

Ambos responderam somente à variante LuCI de `init_info`. A coleta externa
registrou perda de pacotes de 0% no ciclo observado. Temperatura, frequência,
RAM, armazenamento, thermal zones e cooling devices não foram observados
porque exigem autenticação/SSH que não estava disponível; o resultado correto é
`UNKNOWN / INSUFFICIENT DATA`.

## Validação automatizada disponível

Rodada final registrada em 2026-09-18, fuso `America/Cuiaba`:

- `cmd /c build.bat`: **exit code 0**;
- `\.venv312\Scripts\python.exe -m pytest -q`: **18 passed**;
- `\.venv312\Scripts\python.exe -m ruff check .`: **All checks passed**;
- `\.venv312\Scripts\python.exe -m compileall -q ...`: **pass**;
- `git diff --check`: **pass**;
- `\.venv312\Scripts\python.exe -m scripts.live_smoke --output docs\\runtime-smoke.json`:
  **pass**, encontrou os dois roteadores na LAN;
- smoke GUI do EXE: janela “Xiaomi Mesh Monitor” responsiva por 15 s e
  encerramento normal: **pass**;
- regressão de autenticação: raiz sem desafio → `/cgi-bin/luci/web` → POST de
  login, sem persistir segredo;
- testes de SHA-1/SHA-256, fallback único, renovação após 401, timeout/offline,
  collectors independentes, missing versus zero, parser PT-BR, térmica,
  SQLite/exportação, cadência e UI smoke;
- `compileall` e `git diff --check`: executados sem erro reportado;
- lint do entry point `launcher.py` foi corrigido e a rodada final passou.

## Build e executável

O build usa Python 3.12.14, PySide6 6.8.3 e PyInstaller 6.22.3 no ambiente
`.venv312`. O `build.bat` escolhe esse ambiente, executa a suíte antes do
PyInstaller e restringe o `PATH` durante o empacotamento para evitar que DLLs
nativas de ferramentas externas contaminem o bundle.

O EXE final em `dist/XiaomiMeshMonitor.exe` foi reconstruído depois da correção
do desafio LuCI e passou o smoke/lifecycle. Evidência do artefato:

| Campo | Valor |
|---|---|
| Caminho | `C:\\Users\\guiga\\Documents\\Xiaomi-Monitor\\dist\\XiaomiMeshMonitor.exe` |
| Tamanho | 70.456.981 bytes |
| Timestamp do arquivo | 2026-09-18 22:02:43 |
| SHA-256 | `0551D413A5FF32DD41574F0DBD4779DF6200D2F5999164BA6623BB1157864488` |
| Assinatura Authenticode | não assinada; risco residual explícito |

## Estado de entrega

Implementação, pesquisa, descoberta live, UI e um executável funcional de
desenvolvimento/build estão presentes. Antes do gate de entrega ainda devem ser
concluídos:

1. auditoria independente do AntiGravity, com os seis relatórios em
   `docs/antigravity/` e veredito explícito.

O repositório foi publicado em `git@github.com:Gui1Kk/Xiaomi-Monitor.git` na
branch `main`. O histórico remoto inicial, que continha apenas um README, foi
preservado por merge; o commit de implementação e o merge final foram enviados
com sucesso. O estado da auditoria AntiGravity continua separado desse push.

Até a autenticação real ser exercitada pela UI, topologia formal e telemetria
interna permanecem não confirmadas. Essa limitação não invalida a descoberta
read-only nem os testes simulados, mas impede declarar cobertura live completa.
