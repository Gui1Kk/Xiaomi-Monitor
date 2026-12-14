# Relatorio de descoberta da rede real

## Escopo e seguranca

- Janela de observacao: **2026-09-18 16:27:01 a 16:30:15 (UTC-04:00)**.
- Operacao estritamente **READ-ONLY**: nenhuma configuracao, firmware, registro, servico, rota ou estado de roteador foi alterado.
- Nenhuma senha, cookie, `stok`, credencial SSH/Telnet ou tentativa de login foi usada.
- Foram feitos apenas GETs HTTP(S), conexoes TCP curtas e ICMP de baixo volume.
- Nao foi executado sweep da `/24`: gateway + cache de vizinhos + APIs publicas identificaram os dois modelos esperados. Varrer outros 251 enderecos nao teria justificativa proporcional.
- O endpoint `scan_mesh_node` nao foi chamado porque pode iniciar uma varredura no equipamento e nao era necessario para a descoberta passiva.

## Resultado executivo

| Evidencia observada | Resultado |
|---|---|
| Interface LAN efetiva | `Ethernet 2` (indice 15), Realtek Gaming 2.5GbE Family Controller #2, link negociado em 1 Gbps |
| IPv4 do PC | `192.168.31.100/24` |
| Subnet | `192.168.31.0/24` (mascara `255.255.255.0`) |
| Gateway efetivo | `192.168.31.1`, via Ethernet 2, metrica combinada 281 |
| DNS configurado na LAN | `1.1.1.1`, `1.0.0.1` |
| Xiaomi BE3600 | Detectado em `192.168.31.1`, MAC `50-4F-3B-xx-xx-xx` (redigido), hardware `RD15`, modelo `xiaomi.router.rd15`, firmware `1.0.87` |
| Xiaomi BE5000 | Detectado em `192.168.31.238`, MAC `A4-BA-70-xx-xx-xx` (redigido), hardware `RD18`, modelo `xiaomi.router.rd18`, firmware `1.0.87` |
| API publica funcional | `/cgi-bin/luci/api/xqsystem/init_info`, HTTP e HTTPS nos dois Xiaomi |
| Caminho curto | `/api/xqsystem/init_info` retorna HTTP 404 nos dois Xiaomi |
| Topologia protegida | Endpoints testados existem, mas respondem HTTP 200 com JSON `code: 401, msg: Invalid token` sem autenticacao |
| SSH/Telnet | Portas 22/23: `FILTERED/UNKNOWN` por timeout nos dois Xiaomi; nao e correto chamar de `CLOSED` |
| Web UI | Portas 80 e 443 `OPEN` nos dois Xiaomi |
| HTTPS | Funciona com `curl -k`; validacao normal falha com `SEC_E_UNTRUSTED_ROOT` |

## Rede, rotas e vizinhos

`Get-NetIPConfiguration`, `Get-NetRoute -AddressFamily IPv4`, `Get-NetNeighbor -AddressFamily IPv4`, `arp -a` e `ping` foram executados localmente.

Ha outras interfaces ativas, mas elas nao sao a LAN Xiaomi:

- `vEthernet (Default Switch)`: `172.23.64.1/20`, sem gateway.
- `Radmin VPN`: `26.x.x.x/8` (mascarado), gateway `26.0.0.1`, rota default com metrica combinada 9257.
- A rota default da Ethernet 2 tem metrica combinada 281 e, portanto, e a rota efetiva observada.

Vizinhos unicast da Ethernet 2 observados:

| IP | MAC | Estado em 16:30:15 | Evidencia adicional |
|---|---|---|---|
| `192.168.31.1` | `50-4F-3B-xx-xx-xx` | Reachable | Ping, web e API Xiaomi responderam |
| `192.168.31.212` | `44-D8-78-xx-xx-xx` | Stale | 5/5 pings perdidos; 22/23/80/443 e HTTP(S) expiraram; nao identificado |
| `192.168.31.238` | `A4-BA-70-xx-xx-xx` | Stale apos as sondagens | Ping, web e API Xiaomi responderam |

`192.168.31.212` permanece apenas um registro de vizinho antigo/indisponivel. Nao ha base para classifica-lo como roteador ou Xiaomi.

## Identificacao factual dos Xiaomi

### 192.168.31.1

Campos selecionados retornados por `init_info`:

```json
{
  "isSupportMesh": 1,
  "child_router": "0",
  "mesh_nodes": [],
  "hardware": "RD15",
  "romversion": "1.0.87",
  "countrycode": "CN",
  "routername": "BE3600 (Gateway)",
  "displayName": "Xiaomi路由器BE3600 2.5G版",
  "model": "xiaomi.router.rd15",
  "wifi_ap": 1,
  "newEncryptMode": 1
}
```

Conclusao sustentada: e o **gateway IPv4 efetivo da LAN** e a API o identifica como BE3600/RD15. Isso comprova a funcao L3 `MAIN/GATEWAY`. `isSupportMesh=1` comprova suporte a Mesh, mas nao comprova sozinho o papel de controlador.

### 192.168.31.238

Campos selecionados retornados por `init_info`:

```json
{
  "isSupportMesh": 1,
  "child_router": "0",
  "mesh_nodes_present": false,
  "hardware": "RD18",
  "romversion": "1.0.87",
  "countrycode": "CN",
  "routername": "BE5000 (Mesh)",
  "displayName": "Xiaomi路由器BE5000",
  "model": "xiaomi.router.rd18",
  "wifi_ap": 1,
  "newEncryptMode": 1
}
```

Conclusao sustentada: e um Xiaomi BE5000/RD18 na mesma LAN e **nao e o gateway default**. O nome configurado contem `Mesh`, mas nome nao basta para provar membresia. A relacao formal `NODE -> CONTROLLER` ficou **nao confirmada sem autenticacao**, porque os endpoints de topologia exigem token e `child_router` retornou `"0"` nos dois aparelhos. Isso evita classificar o BE5000 apenas por hostname ou MAC.

Os identificadores unicos adicionais presentes na resposta (`routerId`, ID/serial e MiIO ID) foram deliberadamente omitidos deste relatorio por minimizacao de dados; nao sao necessarios para identificar modelo, firmware ou papel de rede.

## APIs testadas

Resultados HTTP e HTTPS foram equivalentes nos dois Xiaomi:

| Caminho | Resultado |
|---|---|
| `/` | HTTP 200, pagina Xiaomi Router |
| `/api/xqsystem/init_info` | HTTP 404 |
| `/cgi-bin/luci/api/xqsystem/init_info` | HTTP 200, JSON `code=0` |
| `/cgi-bin/luci/api/xqnetwork/topo_graph` | Transporte HTTP 200; aplicacao `code=401` |
| `/cgi-bin/luci/api/misystem/devicelist` | Transporte HTTP 200; aplicacao `code=401` |
| `/cgi-bin/luci/api/xqsystem/mesh_nodes` | Transporte HTTP 200; aplicacao `code=401` |
| `/cgi-bin/luci/api/xqnetwork/mesh_nodes` | Transporte HTTP 200; aplicacao `code=401` |
| `/cgi-bin/luci/api/xqsystem/status` | Transporte HTTP 200; aplicacao `code=401` |
| `/cgi-bin/luci/api/xqsystem/router_name` | Transporte HTTP 200; aplicacao `code=401` |

O `newEncryptMode=1` foi observado nos dois equipamentos. Isso e apenas um sinal de negociacao para o cliente de autenticacao; nenhum algoritmo foi presumido ou testado e nenhuma tentativa de senha ocorreu nesta fase.

Tempos representativos do `init_info`:

- BE3600 HTTP: 222 ms; HTTPS: 302 ms.
- BE5000 HTTP: 198 ms; HTTPS: 378 ms.

O HTTPS respondeu em ambos, mas o certificado apresentado nao encadeia ate uma autoridade confiavel no Windows. A aplicacao deve tratar esse caso de modo localizado por dispositivo; nao deve desabilitar verificacao TLS globalmente.

## Portas passivas

Timeout por conexao: 1,5 s.

| IP | 22/SSH | 23/Telnet | 80/HTTP | 443/HTTPS |
|---|---|---|---|---|
| `192.168.31.1` | FILTERED/UNKNOWN | FILTERED/UNKNOWN | OPEN (6 ms) | OPEN (8 ms) |
| `192.168.31.238` | FILTERED/UNKNOWN | FILTERED/UNKNOWN | OPEN (<1 ms) | OPEN (<1 ms) |
| `192.168.31.212` | FILTERED/UNKNOWN | FILTERED/UNKNOWN | FILTERED/UNKNOWN | FILTERED/UNKNOWN |

Nao houve banner grab, autenticacao, brute force ou tentativa de habilitar servico. Um timeout nao distingue firewall, filtro ou servico silencioso; por isso `FILTERED/UNKNOWN` e a unica classificacao factual.

## Metricas externas do PC

Sondagem curta, 10 ICMP por alvo em paralelo, 32 bytes, timeout de 1 s e pausa de 200 ms entre rodadas:

| Alvo | Enviados/recebidos | Perda | Min/Media/Max | Jitter aproximado (media do delta absoluto) |
|---|---:|---:|---:|---:|
| BE3600 `192.168.31.1` | 10/10 | 0% | 2 / 3,1 / 5 ms | 1,22 ms |
| BE5000 `192.168.31.238` | 10/10 | 0% | 0 / 0 / 0 ms* | 0 ms* |
| Internet `1.1.1.1` | 10/10 | 0% | 31 / 32 / 33 ms | 0,89 ms |

\* O contador ICMP do Windows tem resolucao inteira em milissegundos; `0 ms` significa **menor que 1 ms**, nao latencia fisicamente nula.

Conectividade externa foi validada separadamente:

- Resolucao DNS de `example.com`: sucesso via DNS configurado.
- HTTPS para `https://example.com/`: HTTP 200, DNS 43 ms, TCP 81 ms, TLS 412 ms, total 450 ms.

Essa amostra curta mostra LAN e Internet saudaveis no instante medido, mas nao serve como prova de estabilidade prolongada ou ausencia de degradacao termica.

## Comandos e metodo reproduzivel

Principais comandos usados (saidas estruturadas foram reduzidas no relatorio):

```powershell
Get-NetIPConfiguration
Get-NetRoute -AddressFamily IPv4
Get-NetNeighbor -AddressFamily IPv4
arp.exe -a -N 192.168.31.100
ping.exe -n 5 -w 1000 <ip>
```

As portas foram testadas com `System.Net.Sockets.TcpClient.ConnectAsync`, cancelamento apos 1,5 s. As APIs usaram `HttpClient` com timeout de 3 s e, para confirmar o HTTPS com certificado local nao confiavel, `curl.exe -k --connect-timeout 2 --max-time 4`. A latencia agregada usou `System.Net.NetworkInformation.Ping.SendPingAsync`.

## Limites e riscos residuais

- A topologia Mesh autenticada nao foi lida; `topo_graph`, `devicelist`, `mesh_nodes`, `status` e `router_name` exigem token.
- O papel de `192.168.31.1` como gateway e comprovado. O papel de controlador Mesh e a membresia do BE5000 permanecem pendentes de uma sessao autenticada legitima solicitada pelo aplicativo ao usuario.
- A amostra ICMP e pequena e pontual; nao diagnostica thermal throttling.
- Temperatura, CPU, frequencia, RAM, thermal zones e cooling devices nao foram expostos pelas APIs publicas testadas e permanecem `UNAVAILABLE`, nao zero.
- SSH e Telnet nao foram provados ausentes: apenas nao responderam dentro do timeout.
- O certificado HTTPS nao e confiavel para a loja do Windows. Ignorar validacao indiscriminadamente criaria risco de MITM na LAN.
- Nenhum scan completo da subnet foi realizado; hosts fora da cache de vizinhos podem existir. Essa limitacao foi escolhida porque os dois modelos esperados ja foram descobertos por evidencias prioritarias.
