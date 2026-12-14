# Xiaomi-Monitor — Xiaomi Mesh Monitor

Aplicação desktop Windows, em Python/PySide6, para descoberta e monitoramento **somente leitura** de roteadores Xiaomi/MiWiFi em uma rede Mesh. O foco inicial é distinguir o gateway BE3600 de nós como o BE5000 e reunir evidência suficiente para investigar degradação térmica sem confundir temperatura alta com throttling confirmado.

## Estado observado nesta rede

Levantamento feito em 2026-09-18, sem autenticação e sem modificar os roteadores:

| Equipamento | IP | Revisão | Firmware | Papel comprovado |
|---|---:|---:|---:|---|
| Xiaomi BE3600 2.5G | `192.168.31.1` | RD15 | 1.0.87 | Gateway IPv4 efetivo; papel de controller Mesh ainda não confirmado |
| Xiaomi BE5000 | `192.168.31.238` | RD18 | 1.0.87 | Não é o gateway; papel de node é consistente com a topologia informada, mas ainda não confirmado pela API autenticada |

Nos dois aparelhos, `/cgi-bin/luci/api/xqsystem/init_info` respondeu; `/api/xqsystem/init_info` retornou 404. Portas 80/443 estão abertas. Portas 22/23 não responderam dentro do timeout e são exibidas como `FILTERED/UNKNOWN`, não como fechadas. A evidência completa está em [`docs/live-network-report.md`](docs/live-network-report.md).

## O que a aplicação faz

- descobre interface, IPv4, prefixo, subnet, gateway, DNS, rotas e vizinhos no Windows;
- prioriza gateway e cache de vizinhos, com fallback pequeno — não faz ping sweep indiscriminado;
- testa HTTP/HTTPS e as duas variantes conhecidas de `init_info`;
- identifica modelo, revisão e firmware a partir da resposta real;
- mantém papéis Mesh como `UNKNOWN` quando não há evidência suficiente;
- mede disponibilidade, ping, perda, jitter e tempo HTTP separadamente para
  roteadores e Internet, sem transformar ausência em zero;
- testa passivamente 22/23/80/443;
- suporta login MiWiFi SHA1/SHA256 com seleção por `newEncryptMode` e um único fallback;
- mantém senha e `stok` somente em memória e renova sessão uma vez quando necessário;
- coleta endpoints independentes: falha em uma API não encerra os demais coletores;
- reidrata histórico limitado do SQLite no startup e exporta JSON, CSV ou TXT
  sanitizados com contexto de rede, identidade, portas, métricas e histórico;
- mostra dashboard, diagnóstico, gráficos de 5 min a 24 h e teste térmico A/B passivo;
- oferece fallback manual restrito a IPv4 privado e teste explícito da allowlist
  read-only;
- abre o painel correto no navegador e habilita SSH/Telnet somente quando a
  porta foi observada aberta; o collector SSH exige aprovação do fingerprint
  SHA-256 e mantém credenciais apenas em memória.

## Segurança

O programa não reinicia, reconfigura, atualiza, explora ou escreve nos roteadores. Ele não chama `scan_mesh_node`, não faz brute force e não possui um cliente de API genérico. Endpoints capazes de revelar credenciais, como `wifi_detail_all`/`newstatus`, não são consultados por padrão. O catálogo pesquisado está em [`docs/endpoint-catalog.json`](docs/endpoint-catalog.json).

A senha administrativa é solicitada pela interface e mantida apenas em memória. Senha, hash, nonce, cookies e `stok` não são gravados no SQLite, nos exports ou nos logs. Como o firmware local pode usar HTTP ou certificado próprio, autentique apenas em uma LAN confiável.

## Executar em desenvolvimento

Requer Python 3.12 ou superior.

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\run.bat
```

Dados, histórico e logs ficam em diretórios por usuário retornados pelo Windows, não ao lado do executável. Os logs são rotacionados em `application.log`, `discovery.log`, `api.log` e `thermal.log`.

## Build do executável

```powershell
.\build.bat
```

O script instala as dependências de desenvolvimento, roda a suíte e só então empacota a aplicação com PyInstaller. Saída esperada:

```text
dist\XiaomiMeshMonitor.exe
```

## Estrutura

```text
collectors/          coletores de API e métricas externas
diagnostics/         fachada MonitorService usada pela interface
discovery/           rede, candidatos, init_info e portas
miwifi/              autenticação e cliente de API
ssh/                 coleta OpenWrt/Linux estritamente read-only
storage/             SQLite, retenção, sanitização e export
thermal/             análise térmica conservadora
xiaomi_mesh_monitor/ aplicação, caminhos, logs e UI PySide6
tests/               testes unitários, assíncronos e smoke da interface
docs/                evidência da rede, pesquisa, QA e handoff
```

## Interpretação térmica

`HOT` não significa throttling. O motor só pode elevar o diagnóstico quando combina temperatura/trip point, carga, relação entre frequência atual e máxima, cooling state e eventos térmicos. Sem telemetria interna suficiente, o resultado correto é `UNKNOWN / INSUFFICIENT DATA`.

Nesta rede, temperatura, frequência, RAM, thermal zones e cooling devices ainda não foram observados porque as APIs correspondentes exigem autenticação e SSH não estava disponível. Isso é uma limitação medida, não um valor zero.

## Documentação e revisão externa

- [`docs/miwifi-research.md`](docs/miwifi-research.md): pesquisa, compatibilidade e fontes.
- [`docs/live-network-report.md`](docs/live-network-report.md): descoberta real e limites.
- `docs/IMPLEMENTATION_REPORT.md`: relatório de implementação/build/QA (gerado ao final).
- `docs/REQUIREMENTS_EVIDENCE_MATRIX.md`: estado de cada requisito (gerado ao final).
- [`docs/ANTIGRAVITY_EXTREME_REVIEW_PROMPT.md`](docs/ANTIGRAVITY_EXTREME_REVIEW_PROMPT.md): missão independente de RED TEAM/QA/REVIEW/TEST.
