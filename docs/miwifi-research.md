# Pesquisa MiWiFi para Xiaomi Monitor

**Data de corte:** 2026-09-18
**Escopo:** API HTTP local e estritamente de leitura para Xiaomi BE3600/BE5000, com atenção às revisões RD15, RD16 e RD18.
**Não realizado:** nenhuma conexão ao roteador do usuário, varredura da LAN, autenticação real ou alteração de rede.

## Convenções de evidência

- **CONFIRMADO:** a fonte citada demonstra diretamente a afirmação, mas somente para o modelo/firmware indicado.
- **INFERÊNCIA:** a conclusão é plausível a partir de firmware MiWiFi semelhante, mas não foi observada no modelo-alvo.
- **INCERTO:** as fontes são insuficientes, ambíguas ou divergem.

As APIs abaixo não são uma interface pública e estável da Xiaomi. A Xiaomi confirma o gerenciamento local via `miwifi.com`/`192.168.31.1` e o suporte a Mesh no BE3600, mas não publica um contrato HTTP versionado para estes endpoints. Portanto, o aplicativo deve fazer detecção de capacidade em tempo de execução e falhar de forma fechada, sem presumir que dois aparelhos com o mesmo nome comercial tenham o mesmo backend. Fontes oficiais: [configuração via interface web](https://www.mi.com/global/support/faq/details/KA-501966/) e [Mesh do BE3600](https://www.mi.com/global/support/faq/details/KA-501987/).

## Resultado executivo

1. **RD18 / BE5000 é o alvo com melhor evidência.** Há implementação declaradamente testada no BE5000 RD18, firmware `1.0.53`, usando `SHA256(SHA256(...))`, `stok` e endpoints de status/dispositivos. Isso confirma uma combinação, não todas as versões futuras do RD18. [Fonte testada](https://github.com/ucxn/miwifi_router_ha/blob/4ed9e3df0fd8d9899c978761af4b897b193bb980/custom_components/miwifi_router/api.py#L86-L111) e [rotas declaradas para RD18 1.0.53](https://github.com/ucxn/miwifi_router_ha/blob/4ed9e3df0fd8d9899c978761af4b897b193bb980/custom_components/miwifi_router/const.py#L16-L31).
2. **RD15 é BE3600 2.5G; RD16 pertence à família BE3600, mas as variantes precisam ser tratadas separadamente.** O catálogo XMiR associa `RN06`/`RD15` ao BE3600 2.5G internacional e registra `RD16B`, `RD16BB` e `RD16BW` como uma nova variante Airoha. Um repositório de firmware extraído identifica RD16 como BE3600. Não há, nas fontes revisadas, prova suficiente de que RD15, RD16 e RD16B exponham exatamente o mesmo conjunto HTTP. [Mapa de modelos](https://github.com/openwrt-xiaomi/xmir-patcher/blob/16a46e350e3de2cb3415ab2cb652df53783998dc/xqmodel.py#L703-L731), [firmware RD16](https://github.com/bakabtw/miwifi_rd16_firmware) e [manual RD15 espelhado](https://teamplush.by/wp-content/uploads/2026/02/a333a0b05ad5ca1b7b2e395c50fc0733583def746ea06374e615d9613c01977b_optim_cropped.pdf).
3. **Existem pelo menos duas famílias de nomes de endpoint.** Exemplos observados: `misystem/devicelist` versus `xqsystem/device_list`, e `misystem/topo_graph` versus `xqnetwork/topo_graph`. Escolher uma rota só pelo nome comercial do aparelho não é robusto.
4. **GET não significa “baixo risco”.** `status`, `devicelist` e topologia expõem MACs, IPs, nomes de dispositivos, uso e SSIDs. `newstatus` e `wifi_detail_all` podem devolver senha Wi-Fi em algumas gerações. O `stok` viaja no caminho da URL e deve ser considerado segredo.
5. **A aplicação deve ser read-only por construção.** Use somente uma allowlist de endpoints listados neste documento. Não ofereça um método genérico de chamada e rejeite qualquer rota que contenha verbos como `set`, `add`, `remove`, `reboot`, `reset`, `upgrade`, `scan` ou equivalentes, mesmo quando o firmware aceite `GET` para uma mutação.

## Modelos e nível de confiança

| Revisão | Nome comercial | Evidência | Compatibilidade da API proposta |
|---|---|---|---|
| RD18 | Xiaomi Router BE5000 | **CONFIRMADO** por implementação testada no firmware 1.0.53; a Xiaomi mantém página oficial do [BE5000](https://www.mi.com/xiaomi-routers/be-5000) | **CONFIRMADO** apenas para login SHA256 e rotas documentadas/testadas em 1.0.53; outros firmwares exigem probe |
| RD15 | Xiaomi Router BE3600 2.5G | **CONFIRMADO** pelo catálogo XMiR e pelo manual do produto | **INCERTO**; não foi localizada prova direta de todos os endpoints no RD15 stock |
| RD16 | Xiaomi Router BE3600 | **CONFIRMADO** como família pelo repositório de firmware; detalhes de revisão são **INCERTOS** | **INCERTO**; não herdar automaticamente o perfil RD18 |
| RD16B/BB/BW | Xiaomi Router BE3600, plataforma Airoha | **CONFIRMADO** no catálogo XMiR; `RD16B` é diferente de `RD16` nas strings de modelo | **INCERTO**; tratar como variante própria, não como alias silencioso |

Observação: a página oficial global do BE3600 descreve MiWiFi ROM, acesso web e porta 2.5 GbE, mas não informa o código interno no HTML pesquisável. Ela sustenta o produto, não a equivalência entre todas as revisões: [especificações oficiais](https://www.mi.com/es/product/xiaomi-router-be3600/specs/).

## Descoberta inicial (`init_info`)

Tentar, nesta ordem, com `GET`, sem credenciais e sem redirecionamento para outro host:

1. `http://<roteador>/api/xqsystem/init_info` — variante nova observada em BE5000.
2. `http://<roteador>/cgi-bin/luci/api/xqsystem/init_info` — variante LuCI tradicional.

**CONFIRMADO:** a integração MiWiFi Router tenta as duas rotas, usa `newEncryptMode == 1` como indicação de SHA256 e, se ausente/diferente, prefere SHA1. [Implementação e comportamento](https://github.com/tiejiang29/miwifi_router/blob/436b39bb577248d82986ce96d4d18661bd5d0dc3/custom_components/miwifi_router/api.py#L360-L446). Uma coleção recente mostra no retorno campos como `hardware`, `romversion`, `model`, `routerId`, `mesh_nodes` e `newEncryptMode`. [Resposta de referência](https://github.com/RACErace/MiWiFi-API/blob/cd300dc272235fa60df15fdc9b317b9164c876ea/README.md#L192-L323).

**Limitações importantes:**

- No RD18, `hardware` pode ser um objeto (`platform`, `version`, `displayName`, `sn`, `mac`); em firmware mais antigo pode ser uma string. O parser deve aceitar ambos.
- `init_info` sem login é útil para selecionar o algoritmo, mas pode expor identificadores persistentes (`routerId`, `miioDid`, serial, MAC). Não registrar o JSON bruto.
- HTTP 200 não prova compatibilidade: validar `Content-Type`, JSON, `code == 0` e uma identidade coerente.
- Não seguir redirect para fora do mesmo IP/host. Uma tela HTML de login com status 200 não é uma resposta válida.

## Login: SHA1, SHA256 e `newEncryptMode`

O fluxo observado usa:

```text
nonce = "0_<MAC-do-cliente>_<Unix-seconds>_<aleatorio>"
inner = HASH(password + publicKey)
passwordField = HASH(nonce + inner)
```

O mesmo `HASH` é empregado nas duas etapas: SHA1 em firmware antigo ou SHA256 em firmware novo. Essa fórmula é mostrada na documentação reversa e em implementações independentes. [Fórmula e nonce](https://github.com/RACErace/MiWiFi-API/blob/cd300dc272235fa60df15fdc9b317b9164c876ea/README.md#L368-L400), [cliente Apache-2.0 com SHA selecionável](https://github.com/dmamontov/hass-miwifi/blob/8442d608a423f3d1c9063b931eb07106b957fefc/custom_components/miwifi/luci.py) e [cliente MIT com autodetecção](https://github.com/tiejiang29/miwifi_router/blob/436b39bb577248d82986ce96d4d18661bd5d0dc3/custom_components/miwifi_router/api.py#L182-L316).

Política recomendada:

1. Se `newEncryptMode == 1`, tentar SHA256 uma única vez.
2. Se o campo estiver ausente ou tiver outro valor, tentar SHA1 uma única vez.
3. Apenas se a primeira tentativa falhar por autenticação, tentar o outro algoritmo uma única vez; não repetir indefinidamente.
4. Se `code == 1582`/`Invalid nonce`, gerar novo nonce de quatro partes após curto atraso; não trocar o algoritmo por esse motivo.
5. Não usar fallback de senha, não testar senhas e não contornar bloqueio anti-bruteforce.

O login é `POST /cgi-bin/luci/api/xqsystem/login` com `username=admin`, `password`, `logtype=2` e `nonce`. Em sucesso, a resposta contém `token` e/ou URL com `;stok=<token>`. O `stok` passa a compor as rotas autenticadas: `/cgi-bin/luci/;stok=<token>/api/...`.

**Segurança:** a senha não trafega em claro, mas o transporte costuma ser HTTP sem TLS. O hash não deve ser tratado como substituto de um canal seguro; um atacante na LAN ainda pode observar ou interferir na sessão. Nunca registrar senha, hash, nonce completo, `stok`, cookies ou corpos brutos de login. Guardar a senha usando o cofre de credenciais do sistema operacional e manter `stok` apenas em memória.

## Catálogo read-only e variantes

Legenda de sensibilidade: **Baixa**, **Moderada**, **Alta**, **Crítica**. “Read-only” descreve o efeito esperado segundo as fontes, não uma garantia oficial da Xiaomi.

| Finalidade | Rota(s) observada(s) | Auth | Evidência/modelo | Sensibilidade e cuidados |
|---|---|---:|---|---|
| Identidade/capacidades | `/api/xqsystem/init_info`; `/cgi-bin/luci/api/xqsystem/init_info` | geralmente não | **CONFIRMADO** em integrações; variante nova associada a BE5000 | **Moderada**: firmware, modelo e identificadores persistentes. Redigir IDs/MAC/serial |
| Login | `/cgi-bin/luci/api/xqsystem/login` (`POST`) | não | **CONFIRMADO** | **Crítica**: valida segredo e cria sessão. Limitar tentativas; nunca logar request/response bruto |
| Status principal | `/cgi-bin/luci/;stok=<stok>/api/misystem/status` | sim | **CONFIRMADO** em MiWiFi antigo e usado no perfil RD18 | **Alta**: CPU/memória/WAN e lista de dispositivos com MAC, nomes, uso e velocidades |
| Status alternativo | `.../api/xqsystem/status` | sim | **CONFIRMADO** como fallback no cliente RD18; esquema variável | **Alta**: WAN e contagens; validar campos em runtime |
| Status estendido | `.../api/misystem/newstatus` | sim | **CONFIRMADO** em integrações | **Crítica**: uma fixture real contém SSIDs e senha Wi-Fi. Evitar por padrão; se necessário, descartar campos de credencial antes de qualquer persistência. [Evidência](https://github.com/dmamontov/hass-miwifi/blob/8442d608a423f3d1c9063b931eb07106b957fefc/tests/fixtures/new_status_data.json) |
| Inventário de clientes, família tradicional | `.../api/misystem/devicelist` | sim | **CONFIRMADO** em cliente antigo e coleção recente | **Alta**: MAC, IP, hostname, sinal, tráfego, flags de autoridade. Parâmetro `mlo` aparece em firmware novo |
| Inventário de clientes, RD18 | `.../api/xqsystem/device_list` | sim | **CONFIRMADO** no cliente testado em RD18 1.0.53 | **Alta**: mesmos riscos; o formato pode ser `list`, `dev` ou mapa de listas |
| Topologia Mesh, família tradicional | `/cgi-bin/luci/api/misystem/topo_graph` | **não** na implementação antiga | **CONFIRMADO** em integração/fixtures antigas, não nos alvos | **Alta**: pode expor SSID, IPs, cômodos/nomes e nós mesmo sem login. [Cliente](https://github.com/dmamontov/hass-miwifi/blob/8442d608a423f3d1c9063b931eb07106b957fefc/custom_components/miwifi/luci.py) e [fixture](https://github.com/dmamontov/hass-miwifi/blob/8442d608a423f3d1c9063b931eb07106b957fefc/tests/fixtures/topo_graph_data.json) |
| Topologia, variante nova documentada | `.../api/xqnetwork/topo_graph` | sim | **CONFIRMADO** em coleção com amostra RD08; **INFERÊNCIA** para RD15/RD16/RD18 | **Alta**: SSID, IP, localização/nome e contagem; tentar somente após rota tradicional falhar |
| Modo de operação | `.../api/xqnetwork/mode`; variante observada `/api/xqnetwork/get_netmode` | sim | `mode` **CONFIRMADO** em integração; `get_netmode` em outro firmware | **Baixa/Moderada**: roteador/AP/repetidor/Mesh. Não assumir enum estável |
| WAN | `.../api/xqnetwork/wan_info` | sim | **CONFIRMADO** em integração antiga | **Alta**: IP, gateway, MAC, tipo e estado do link |
| Detalhes Wi-Fi | `.../api/xqnetwork/wifi_detail_all` | sim | **CONFIRMADO** em várias fontes | **Crítica**: respostas documentadas podem incluir senha Wi-Fi. Não usar no MVP de monitoramento |
| Contagem e hardware | campos de `misystem/status` ou `misystem/newstatus` | sim | **CONFIRMADO**, esquema variável | Preferir `status`; usar `newstatus` somente com redator de segredo obrigatório |

Referências cruzadas dos endpoints: [checklist do hass-miwifi](https://github.com/dmamontov/hass-miwifi/blob/8442d608a423f3d1c9063b931eb07106b957fefc/custom_components/miwifi/self_check.py#L15-L37), [coleção MiWiFi-API](https://github.com/RACErace/MiWiFi-API/blob/cd300dc272235fa60df15fdc9b317b9164c876ea/README.md), e [engenharia reversa de outro firmware mostrando rotas ausentes](https://github.com/taciturn2021/xiaomi-ax1800-ra67-api-reverse-engineering/blob/a26afa1f7b98a76ad6ffd5075d504d4a3a116283/03-useful-http-endpoints.md#L190-L297).

## Mesh sem alteração de rede

Para monitorar Mesh, usar somente:

- flags `isSupportMesh`, `child_router` e `mesh_nodes` do `init_info`;
- a topologia por `misystem/topo_graph` ou, como alternativa detectada, `xqnetwork/topo_graph`;
- contagens Mesh presentes em `status`, quando existirem.

Não usar em monitoramento:

- `add_mesh_node`: altera a topologia;
- `scan_mesh_node`: embora pareça leitura, dispara uma varredura de rádio e pode causar carga/interferência;
- `get_addnode_status`: leitura, mas só tem sentido durante um fluxo mutante de adição;
- qualquer rota `set_*`, `remove_*`, `restart`, `reboot`, `reset`, `upgrade_*` ou `flash_*`.

A coleção de APIs documenta essas operações próximas umas das outras, o que reforça que um cliente genérico é perigoso. [Seção Mesh](https://github.com/RACErace/MiWiFi-API/blob/cd300dc272235fa60df15fdc9b317b9164c876ea/README.md#L1122-L1300).

## Algoritmo de negociação recomendado

```text
1. Validar que o destino é IP privado/local explicitamente configurado.
2. GET init_info nas duas variantes, sem seguir redirect fora da origem.
3. Normalizar hardware string/objeto e registrar apenas modelo + versão redigidos.
4. Selecionar SHA256 se newEncryptMode == 1; senão SHA1.
5. Fazer no máximo uma tentativa por algoritmo e guardar stok somente em memória.
6. Testar a allowlist de leitura por grupos:
   status: misystem/status -> xqsystem/status
   devices: xqsystem/device_list -> misystem/devicelist
   topology: misystem/topo_graph -> xqnetwork/topo_graph
7. Fixar a variante que retornou JSON válido durante a sessão; não sondar a cada ciclo.
8. Em 401/403 ou code 401, apagar stok da memória e reautenticar uma vez.
9. Se a resposta mudar de esquema, marcar endpoint como indisponível; nunca inferir zero.
```

É essencial distinguir **zero real** de **campo ausente/endpoint incompatível**. Um endpoint que responde 404, HTML, JSON sem `code`, JSON com `code != 0` ou campos críticos de tipo inesperado deve virar `unsupported`/`unavailable`, não “0 dispositivos” ou “0 bit/s”.

## Frequência de polling e limites operacionais

Uma integração atual relata camadas de polling de 10 s para métricas em tempo real, 30 s para dispositivos e 5 min para dados estáticos. Isso é evidência de uma implementação, não limite oficial do roteador. [Estratégia de polling](https://github.com/tiejiang29/miwifi_router/blob/436b39bb577248d82986ce96d4d18661bd5d0dc3/README.md#L234-L241).

Para um executável desktop conservador:

- `init_info`: no início e depois a cada 30–60 min, ou após reconexão/alteração de firmware;
- `status`: padrão de 10–15 s, configurável até 60 s;
- lista de dispositivos: 30–60 s e imediatamente quando a contagem online mudar;
- topologia Mesh: 60–300 s ou sob demanda;
- backoff exponencial com jitter em timeout/5xx; pausar após falhas repetidas;
- apenas uma requisição concorrente por roteador;
- timeout curto (5 s descoberta, 10–15 s autenticado) e limite de tamanho da resposta.

Não há rate limit oficial publicado. Login repetido pode acionar proteção anti-bruteforce, e algumas implementações observaram conflitos/nonce inválido. Reutilizar o `stok` até rejeição é mais seguro que autenticar em todo polling.

## Requisitos de segurança para a aplicação

- **Allowlist fixa:** método + caminho exatos; nenhuma caixa “endpoint personalizado” no build distribuído.
- **Destino restrito:** aceitar apenas IP literal privado/link-local configurado pelo usuário; bloquear loopback, multicast, broadcast, IP público, credenciais em URL e portas não aprovadas. Revalidar após resolução DNS se nomes forem aceitos.
- **Sem redirect cruzado:** não seguir redirects para outro host, esquema ou porta.
- **Segredos:** senha no gerenciador de credenciais do SO; `stok` apenas em memória; redator para chaves `password`, `passwd`, `pwd`, `pssswd`, `token`, `stok`, `sn`, `routerId`, `miioDid`, `mac`, `ip`, `ssid` e cookies.
- **Logs:** nunca armazenar corpo bruto de login, `init_info`, lista de dispositivos, topologia, `newstatus` ou detalhes Wi-Fi.
- **Exportação/telemetria:** desligadas por padrão; uma exportação explícita deve pseudonimizar MAC/IP/nomes e remover credenciais.
- **HTTP local:** mostrar ao usuário que o firmware usa HTTP sem TLS; não promover acesso remoto, port-forward, proxy público ou túnel automático. A própria Xiaomi informa que o backend do BE3600 não suporta acesso externo. [FAQ oficial](https://www.mi.com/mx/support/faq/details/KA-718572/).
- **Falha fechada:** qualquer rota desconhecida ou resposta com campos secretos inesperados é descartada e reportada como incompatível.

## Lacunas que só teste local controlado pode fechar

- Quais das variantes de rota existem em cada firmware específico de RD15, RD16/RD16B e RD18.
- Se `topo_graph` é autenticado no firmware-alvo. Em firmware antigo há evidência de acesso sem `stok`; em coleção nova há rota autenticada e namespace diferente.
- Se `newEncryptMode` está sempre presente no RD15/RD16 ou se o fallback SHA1 é necessário.
- Esquema exato de `hardware`, `count`, `dev/list`, unidades de tráfego e semântica de `online`.
- Tempo de vida real do `stok` e limites de polling/login.
- Se uma atualização de firmware troca algoritmo, rota ou esquema sem alterar o nome comercial.

Esses pontos devem ser validados depois com um diagnóstico explicitamente autorizado, somente leitura e redigido. Até lá, o estado correto é **INCERTO**, não “suportado”.

## Fontes revisadas e licença

| Fonte | Uso nesta pesquisa | Licença observada | Regra de reutilização |
|---|---|---|---|
| [Xiaomi Support BE3600](https://www.mi.com/global/support/faq/details/KA-501966/) | acesso web local e comportamento oficial do produto | conteúdo proprietário | citar fatos; não copiar conteúdo |
| [tiejiang29/miwifi_router](https://github.com/tiejiang29/miwifi_router/tree/436b39bb577248d82986ce96d4d18661bd5d0dc3) | autodetecção SHA1/SHA256, nonce, polling e compatibilidade RD18 | MIT | ideias e eventual código somente com aviso/licença preservados |
| [ucxn/miwifi_router_ha](https://github.com/ucxn/miwifi_router_ha/tree/4ed9e3df0fd8d9899c978761af4b897b193bb980) | confirmação RD18 1.0.53 e variantes de endpoint | MIT | idem |
| [dmamontov/hass-miwifi](https://github.com/dmamontov/hass-miwifi/tree/8442d608a423f3d1c9063b931eb07106b957fefc) | API tradicional, fixtures e topologia | Apache-2.0 | não transplantar código sem cumprir Apache-2.0/NOTICE |
| [RACErace/MiWiFi-API](https://github.com/RACErace/MiWiFi-API/tree/cd300dc272235fa60df15fdc9b317b9164c876ea) | catálogo e respostas de firmware recente | MIT | fatos usados; nenhum código copiado aqui |
| [openwrt-xiaomi/xmir-patcher](https://github.com/openwrt-xiaomi/xmir-patcher/tree/16a46e350e3de2cb3415ab2cb652df53783998dc) | mapa de revisões RD15/RD16B | sem licença identificada no GitHub | somente fatos/citação; não copiar código |
| [engenharia reversa RA67](https://github.com/taciturn2021/xiaomi-ax1800-ra67-api-reverse-engineering/tree/a26afa1f7b98a76ad6ffd5075d504d4a3a116283) | prova negativa de que endpoints variam entre firmwares | sem licença identificada no GitHub | somente fatos/citação; não copiar código |

Nenhum código dessas fontes foi copiado para este repositório por esta pesquisa.
