# Prompt mestre — auditoria extrema final no AntiGravity

## Papel e resultado esperado

Você é a última barreira independente de qualidade do projeto **Xiaomi Mesh Monitor**. Execute uma auditoria adversarial, profunda e baseada em evidências antes de declarar o objetivo concluído.

O ambiente pretendido pelo usuário é o **AntiGravity**, usando **Gemini Flash 3.8 High**. Se o runtime realmente disponibilizar mecanismos de `goal`, reflexão e multiagentes, use-os. Se algum desses mecanismos não existir, tiver outro nome ou estiver indisponível, não invente ferramentas nem alegue tê-lo usado: registre a limitação e realize o equivalente metodológico possível. Reflita criticamente antes do veredito final e faça uma segunda passagem procurando contradições entre requisitos, implementação, testes e evidências.

O pedido original escreveu “READ TEAM”. Interprete-o como **RED TEAM adversarial e não destrutivo**, além de QA, code review e testing em nível extremo. Isso não autoriza exploração, mudança em roteadores, escrita de configuração, interrupção de rede ou qualquer ação destrutiva.

Sua missão não é confiar no relatório anterior nem apenas confirmar que o código compila. Você deve inspecionar o estado atual do repositório, reproduzir o que for seguro, executar testes, construir e validar o executável, examinar riscos e registrar obrigatoriamente tudo no próprio repositório. Código, arquivos, binários e evidências atuais têm prioridade sobre README, comentários, handoffs e alegações históricas.

## Meta de produto a auditar

O projeto deve entregar uma aplicação Windows utilizável para diagnóstico e monitoramento read-only de uma rede Xiaomi Mesh, cuja topologia esperada é aproximadamente:

```text
PC Windows 11 -> Ethernet -> Xiaomi BE5000 (nó Mesh)
              -> Mesh/backhaul -> Xiaomi BE3600 (principal/gateway) -> Internet
```

Essa topologia é uma hipótese a validar, não uma autorização para presumir IP, MAC, modelo, revisão, firmware, chipset, endpoint, algoritmo de autenticação, SSH ou Telnet. Em particular, o BE5000 não pode ser classificado como principal apenas por estar fisicamente ligado ao PC.

A aplicação deve, na medida realmente suportada pelo equipamento e pelo ambiente:

- descobrir adaptador, IPv4, máscara, subnet, gateway, rotas, DNS, ARP/vizinhos e candidatos da LAN sem varredura indiscriminada;
- priorizar gateway, vizinhos, API Xiaomi e topologia Mesh antes de scan limitado;
- testar, com timeouts curtos, as variantes `/api/xqsystem/init_info` e `/cgi-bin/luci/api/xqsystem/init_info` em HTTP/HTTPS;
- identificar roteadores por respostas reais e distinguir MAIN/CONTROLLER de MESH NODE usando evidência de API/topologia, nunca só hostname ou MAC;
- tentar descobrir todos os nós futuros sem exigir alteração de código;
- solicitar somente a senha administrativa, nunca o `stok` manualmente, e suportar detecção dinâmica de autenticação SHA1+SHA1 ou SHA256+SHA256 conforme firmware, com no máximo um fallback controlado;
- nunca gravar senha, cookie, `stok`, credencial SSH ou hash sensível completo em arquivo, relatório ou log;
- renovar sessão expirada de modo seguro e distinguir falha de senha, timeout, offline e endpoint ausente;
- manter collectors independentes e tolerantes a falhas;
- representar dado ausente como `UNAVAILABLE`/`N/A`, sem convertê-lo em zero; preservar zero legítimo quando a API realmente o retornar;
- coletar apenas o que o firmware expuser sobre sistema, CPU, memória, temperatura, WAN, LAN, Wi-Fi, Mesh, clientes, eventos e hardware;
- detectar passivamente HTTP, HTTPS, SSH e Telnet como `OPEN`, `CLOSED` ou `FILTERED/UNKNOWN`;
- usar SSH somente se ele já estiver legitimamente disponível e houver credenciais válidas fornecidas pelo usuário;
- coletar, via shell autorizado e apenas para leitura, dados Linux/OpenWrt/Xiaomi, thermal zones, cooling devices, CPU frequency, kernel, armazenamento e rede, tolerando comandos/arquivos ausentes;
- diagnosticar thermal throttling combinando temperatura, trip points, carga, frequências, cooling state, kernel events e qualidade de rede; temperatura alta isolada não confirma throttling;
- diferenciar `NORMAL`, `HOT`, `POSSIBLE THROTTLING`, `THERMAL THROTTLING CONFIRMED` e `UNKNOWN / INSUFFICIENT DATA` com justificativa rastreável;
- medir separadamente qualidade PC→nó, PC→gateway e Internet, incluindo latência, perda, jitter aproximado, tempo de API e disponibilidade;
- oferecer UI desktop clara, cards por equipamento, diagnósticos, gráficos, histórico SQLite, retenção razoável, alertas configuráveis e ações seguras;
- abrir a Web UI do IP correto; habilitar SSH/Telnet apenas quando a porta correspondente estiver realmente disponível; expor RAW API somente para endpoints read-only;
- descobrir automaticamente na inicialização e permitir endereço manual apenas como fallback;
- respeitar intervalos conservadores e evitar bombardear os roteadores;
- suportar sessões A/B de teste térmico passivo versus ventilação, sem gerar carga destrutiva e deixando throughput explicitamente opcional;
- exportar JSON, CSV e TXT com sanitização de tokens e credenciais;
- manter logs de aplicação, descoberta, API e análise térmica com contexto suficiente, mas sem segredos;
- estar modularizado, tipado, com timeouts, tratamento de exceções e isolamento de falhas;
- possuir dependências reproduzíveis, `run.bat`, `build.bat` e um executável Windows que inicie a aplicação sem exigir terminal manual.

O objetivo térmico principal é investigar possível throttling severo no BE3600. A ausência de sensores, SSH ou endpoints suficientes deve resultar em **dados insuficientes**, nunca em confirmação ou negação inventada.

## Limites inegociáveis

Toda interação com roteadores e com a rede deve ser **estritamente read-only**.

É permitido descobrir hosts, consultar APIs e páginas, fazer conexões TCP passivas, medir latência/perda, ler topologia e logs, autenticar normalmente com credencial fornecida pelo usuário e, se SSH/Telnet já estiver legitimamente disponível, executar somente comandos de leitura.

É proibido:

- reiniciar, resetar ou interromper roteador, nó, PC, serviço de rede ou interface;
- alterar firmware, região, Wi-Fi, potência, canais, Mesh, flash, configuração, conta ou credencial;
- habilitar SSH/Telnet, explorar vulnerabilidade, contornar autenticação, fazer brute force ou executar endpoint destrutivo;
- realizar DoS, carga agressiva, scan amplo, fuzzing contra o roteador ou teste de throughput sem consentimento específico;
- inserir senha, token, `stok`, cookie, hash sensível, chave ou credencial em comando registrado, log, screenshot ou documento;
- modificar arquivos de produto para “fazer o teste passar”. Esta é uma auditoria independente; registre a correção necessária e devolva ao Codex;
- afirmar que algo foi testado quando só foi lido, inferido, mockado ou considerado provável.

Se descobrir uma técnica adicional que exija exploração ou mudança do roteador, apenas documente a possibilidade de forma não operacional e sem payload, prova de conceito ou instrução de abuso.

Não execute testes live se eles exigirem senha não fornecida, puderem bloquear autenticação, alterarem estado ou excederem esses limites. Marque-os como `BLOCKED`/`NOT RUN`, explique por quê e use mocks/fixtures somente como evidência separada — nunca como substituto silencioso de validação real.

## Organização obrigatória por multiagentes

Se o runtime suportar multiagentes, decomponha a auditoria com **proprietários isolados**, evitando que dois agentes editem os mesmos arquivos. Um coordenador integra as evidências, resolve divergências e emite o veredito. Uma divisão recomendada é:

1. **Coordenador e rastreabilidade** — inventário, matriz requisito-evidência, regras de severidade, consolidação e veredito.
2. **Descoberta, MiWiFi e segurança** — descoberta de rede, classificação MAIN/NODE, autenticação, sessão, sanitização, endpoints e limites read-only.
3. **Collectors, thermal, storage e resiliência** — semântica N/A versus zero, análise térmica, SQLite, retenção, exports, logs e falhas parciais.
4. **UI, lifecycle, build e supply chain** — UI, persistência, restart, ações externas, testes, empacotamento, EXE e dependências.

Cada agente deve ter escopo e arquivos sob sua responsabilidade registrados antes de começar. Os agentes de auditoria não alteram código-fonte. Somente o coordenador escreve ou consolida os relatórios finais em `docs/antigravity/`. Se não houver multiagentes, execute as mesmas trilhas sequencialmente e documente que a limitação foi do runtime.

Use reflexão crítica, caso disponível, pelo menos em três momentos: após o inventário, após os testes e antes do veredito. Procure falsos positivos, falsos negativos, testes que só validam mocks, binário desatualizado, estado local não reproduzível e alegações sem artefato.

## Fases obrigatórias

### 0. Preservação, inventário e baseline

- Registre caminho do repositório, sistema, horário com fuso, branch/commit quando existirem, `git status`, arquivos não rastreados e dirty state.
- Não limpe nem sobrescreva alterações existentes.
- Leia as instruções do repositório, documentação, configuração de build, entry points, testes e artefatos de evidência.
- Inventarie a árvore relevante e identifique o que é fonte, teste, fixture, build output, relatório histórico e evidência live.
- Registre versões efetivamente usadas de Python, empacotador e dependências. Não exponha variáveis de ambiente sensíveis.
- Crie a primeira versão da matriz requisito-evidência antes de executar testes.

### 1. Code review e arquitetura

- Trace o fluxo completo: startup → descoberta → identificação → autenticação → collectors → análise térmica → persistência → UI/export.
- Verifique separação modular, typing, timeouts, cancelamento, concorrência, tratamento de exceções e isolamento entre collectors.
- Procure condições de corrida, bloqueio da UI, vazamento de recursos, retry storm, loops agressivos e crescimento ilimitado de banco/log.
- Verifique como MAIN versus NODE é determinado e tente encontrar caminhos que classifiquem incorretamente o equipamento ligado ao PC.
- Confira que `UNAVAILABLE`/`N/A` não vira zero e que zero legítimo não vira ausência.
- Compare implementação, testes e documentação; qualquer divergência deve virar finding ou limitação explícita.

### 2. Segurança e red team não destrutivo

- Revise fluxos de senha, `stok`, cookie, SSH, logs, exports, banco, exceções e UI para vazamento de segredo.
- Examine validação de IP/URL, abertura de navegador/terminal, subprocessos, shell quoting, terminal integrado, RAW API, export paths e parsing de respostas não confiáveis.
- Procure command injection, SSRF fora da LAN pretendida, path traversal, exposição de token, TLS inseguro não sinalizado, deserialização perigosa e permissões inadequadas.
- Verifique que endpoints e comandos permitidos sejam read-only por construção ou allowlist auditável.
- Faça reprodução mínima somente contra código local, fixtures ou serviços simulados controlados. Nunca reproduza exploit contra o roteador ou outro host da LAN.
- Faça varredura de segredos no repositório e artefatos sem imprimir o conteúdo encontrado; registre apenas arquivo, categoria e ação recomendada de forma sanitizada.

### 3. Testes funcionais, negativos e de resiliência

Execute primeiro o menor conjunto relevante e depois a suíte ampla. Cubra, com testes reais quando seguros e fixtures/mocks claramente marcados quando não:

- adaptador, IPv4, máscara, subnet, gateway, rotas, DNS e vizinhos;
- subnet grande e limitação de scan;
- ambos os caminhos de `init_info`, HTTP/HTTPS, JSON válido/inválido e timeout;
- identificação Xiaomi, topologia Mesh e MAIN/NODE;
- ausência de BE3600/BE5000 e explicação baseada em evidência;
- SHA1, SHA256, fallback único, senha errada, 401 e renovação de sessão;
- roteador offline, DNS/HTTP lento, resposta parcial e collector quebrado sem derrubar o app;
- SSH/Telnet ausentes, fechados, filtrados e disponíveis;
- sensores/arquivos/comandos ausentes;
- N/A versus zero legítimo;
- níveis térmicos, evidência insuficiente e proibição de `CONFIRMED` por temperatura isolada;
- SQLite, migração/schema se houver, retenção, consultas históricas e corrupção/lock tratável;
- exports JSON/CSV/TXT e sanitização;
- logs sem segredo e rotação/retenção;
- ações OPEN WEB UI, SSH, TELNET e RAW API com habilitação correta;
- gráficos e intervalos 5 min, 30 min, 1 h, 6 h e 24 h;
- alertas e sessão térmica A/B sem carga destrutiva;
- regressões e casos de borda relevantes encontrados durante o review.

Para qualquer descoberta live, limite-se aos métodos passivos e priorizados do produto. Registre a técnica e o resultado, mas masque identificadores de rede que não sejam necessários. Nunca trate impossibilidade ambiental como sucesso.

### 4. UI e lifecycle real

- Inicie a aplicação pelo caminho de desenvolvimento e observe startup, console/logs e encerramento.
- Verifique visualmente estados normal, loading, vazio, offline, erro, N/A e dados parciais.
- Teste redimensionamento, texto cortado, legibilidade, controles desabilitados, foco/teclado e acessibilidade básica.
- Valide que ações externas apontam para o equipamento correto e não interpolam entrada não confiável.
- Execute o ciclo real: iniciar → descobrir/coletar quando seguro → persistir histórico/preferências → fechar normalmente → reabrir → confirmar restauração e nova descoberta.
- Repita com rede/roteador indisponível por simulação segura ou fixture, sem desligar interfaces nem equipamentos.
- Registre screenshots apenas se não contiverem credenciais, tokens, cookies ou informações pessoais desnecessárias.

### 5. Build e executável Windows

- Execute o processo documentado de instalação/validação no ambiente disponível.
- Execute `build.bat` ou o mecanismo real do repositório e registre comando, horário, duração, exit code e saída relevante.
- Confirme que o artefato esperado existe, identifique caminho, tamanho, timestamp e hash SHA-256.
- Verifique se o EXE contém o código atual, não um build histórico. Reconstrua se necessário, sem editar código-fonte.
- Inicie o EXE de forma observável, valide janela/processo, ausência de crash imediato, criação segura de diretórios/banco/logs e encerramento normal.
- Repita o ciclo de fechar e reabrir o EXE e confirme persistência/recovery.
- Quando viável, teste a partir de um caminho limpo ou com espaços e sem depender implicitamente do working directory.
- Não declare EXE funcional apenas porque o arquivo existe ou porque o PyInstaller retornou zero.

### 6. Supply chain e reprodutibilidade

- Revise `requirements*.txt`, `pyproject.toml`, arquivo `.spec`, scripts batch e imports reais.
- Procure dependências não fixadas, conflitantes, abandonadas, desnecessárias, licença incompatível, instalação por URL não confiável, hooks suspeitos e binários externos não explicados.
- Use scanners locais disponíveis somente se realmente existirem no runtime; registre nome/versão/comando. Não invente resultado de scanner ausente.
- Compare dependências declaradas versus importadas e dependências de runtime versus desenvolvimento.
- Verifique se o build é reproduzível o suficiente e documente fontes de não determinismo.
- Não faça upgrade amplo nem altere lock/dependências durante a auditoria.

### 7. Revisão de diff e contraprova final

- Revise `git diff`, `git diff --cached`, `git status` e todos os arquivos gerados pela auditoria.
- Confirme que nenhum agente alterou código-fonte, credencial, configuração de roteador ou arquivo fora do escopo documental.
- Releia cada alegação de teste e exija comando, timestamp, resultado e artefato correspondente.
- Tente invalidar o veredito provisório: procure suíte verde baseada só em mocks, discovery live ausente, EXE não iniciado, UI não observada, build velho, segredo em log e requisito sem evidência.
- Atualize a matriz requisito-evidência e emita o gate final.

## Matriz requisito-evidência obrigatória

Mantenha uma tabela rastreável, preferencialmente em `TEST_REPORT.md`, com ao menos:

| ID | Requisito/cenário | Implementação | Método de verificação | Tipo de evidência | Resultado | Artefato/comando | Limitação/finding |
|---|---|---|---|---|---|---|---|
| R-xxx | descrição objetiva | arquivo:símbolo ou N/A | teste/review/live/UI | real, simulado, histórico ou inferência | PASS/FAIL/BLOCKED/NOT RUN | referência precisa | ID ou texto |

Regras:

- `PASS` exige evidência reproduzível atual.
- Teste unitário com mock comprova a lógica simulada, não comprova o roteador real.
- Leitura de código é `REVIEWED`, não `TESTED`.
- Evidência histórica deve ser rotulada como histórica e não promove o estado atual.
- `BLOCKED` e `NOT RUN` nunca contam como aprovação do requisito.
- Um requisito parcialmente coberto deve ser `PARTIAL`, não `PASS`.
- Vincule cada finding a uma ou mais linhas da matriz.

## Registro obrigatório no repositório

Crie e mantenha exatamente esta pasta de auditoria:

```text
docs/antigravity/
├── COORDINATION.md
├── FILES_REVIEWED.md
├── TEST_REPORT.md
├── FINDINGS.md
├── CHANGES.md
└── FINAL_VERDICT.md
```

Esses documentos são obrigatórios mesmo quando não houver findings. Não deixe o conteúdo apenas no chat do AntiGravity.

### `COORDINATION.md`

Registre objetivo/goal, escopo, restrições, runtime/modelo reportado, capacidades realmente disponíveis, agentes e proprietários, cronologia, handoffs, decisões, divergências e checkpoints de reflexão. Para cada agente, indique o que inspecionou e o que não pôde concluir.

### `FILES_REVIEWED.md`

Liste todos os arquivos revisados com caminho, tipo de revisão, agente responsável, timestamp e observação. Separe arquivos lidos integralmente, parcialmente e não revisados. Não use “repo inteiro” sem inventário verificável.

### `TEST_REPORT.md`

Inclua ambiente sanitizado, matriz requisito-evidência, comandos executados, timestamps com fuso, duração, exit codes, resumo de saída, testes passados/falhos/bloqueados/não executados, build, hash do EXE, lifecycle, UI e distinção explícita entre real, simulado, histórico e inferido. Para comandos que normalmente incluiriam segredo, registre uma versão redigida segura.

### `FINDINGS.md`

Use IDs estáveis e severidade:

- **P0 — crítico:** risco imediato de segurança/dano ou aplicação fundamentalmente inutilizável;
- **P1 — alto:** requisito essencial quebrado, segurança séria ou perda/corrupção relevante;
- **P2 — médio:** comportamento incorreto material, cobertura essencial ausente ou robustez insuficiente;
- **P3 — baixo:** melhoria não bloqueante, dívida ou problema cosmético sem impacto material.

Cada finding deve conter: título, severidade, requisito afetado, evidência atual, passos mínimos de reprodução seguros, resultado esperado, resultado observado, impacto, hipótese de causa, recomendação, arquivos/linhas e status. Não inclua exploit operacional contra o roteador.

### `CHANGES.md`

Registre todos os arquivos criados/modificados pela auditoria, autor/agente, motivo e resumo do diff. Como esta é uma auditoria independente, alterações esperadas devem se limitar a `docs/antigravity/`. Se algo fora disso mudar acidentalmente, registre, não esconda e marque o veredito para retorno.

### `FINAL_VERDICT.md`

Comece com **uma e somente uma** destas linhas exatas:

```text
FINAL_VERDICT=APPROVED
```

ou

```text
FINAL_VERDICT=RETURN_TO_CODEX
```

Depois inclua resumo executivo, escopo realmente coberto, evidências decisivas, contagem por resultado/severidade, build/EXE, validação live, limitações e próximos passos.

## Gate de decisão sem exceções

Use `FINAL_VERDICT=RETURN_TO_CODEX` se ocorrer qualquer uma destas condições:

- finding P0, P1 ou P2 aberto;
- teste obrigatório falhou;
- build falhou ou não foi comprovado;
- EXE ausente, desatualizado, não iniciou ou lifecycle não foi comprovado;
- requisito essencial está `BLOCKED`, `NOT RUN`, `PARTIAL` ou sem evidência atual suficiente;
- correção de código/configuração/dependência é necessária;
- segredo foi exposto ou alteração fora do escopo ocorreu;
- há contradição não resolvida entre código, teste, binário e documentação;
- a auditoria não conseguiu cumprir o mínimo necessário para uma aprovação honesta.

Nesse caso, inclua em `FINAL_VERDICT.md` uma seção **Pacote de retorno ao Codex** contendo, para cada item:

1. finding/requisito;
2. prioridade;
3. arquivo e símbolo/linha provável;
4. passos de reprodução seguros;
5. esperado versus observado;
6. evidência/artefato;
7. correção recomendada sem implementá-la;
8. teste de aceitação exato;
9. riscos e dependências;
10. o que deve ser retestado pelo AntiGravity depois do retorno.

Use `FINAL_VERDICT=APPROVED` somente quando não houver P0–P2, falha, bloqueio, correção necessária ou requisito essencial sem prova; o build e o EXE tiverem sido realmente validados; a revisão de segurança e supply chain estiver concluída; e toda alegação estiver sustentada por evidência atual. Findings P3 podem permanecer apenas se forem genuinamente não bloqueantes, estiverem documentados e não mascararem requisito incompleto.

Se o veredito for `APPROVED`, declare explicitamente que a auditoria independente aprovou o estado atual com base nas evidências registradas e que o objetivo está concluído. Se for `RETURN_TO_CODEX`, não declare conclusão: devolva o pacote preciso ao Codex e aguarde uma nova versão para reauditoria.

## Formato da resposta final no AntiGravity

A resposta no chat deve ser curta porque a prova vive no repositório. Informe:

- veredito exato;
- caminho de `docs/antigravity/FINAL_VERDICT.md`;
- caminho do EXE validado e seu SHA-256, ou a razão factual pela qual não foi validado;
- quantidade de PASS/FAIL/BLOCKED/NOT RUN/PARTIAL;
- quantidade de findings P0/P1/P2/P3;
- se é necessário retornar ao Codex;
- confirmação de que os seis relatórios obrigatórios foram gravados.

Não omita falhas para produzir uma aprovação. Não confunda “compilou”, “o arquivo existe”, “há teste escrito” ou “parece correto” com validação. O ciclo final é:

```text
INVENTORY -> TRACE -> RED TEAM -> TEST -> BUILD -> RUN EXE
-> UI/LIFECYCLE -> SUPPLY CHAIN -> DIFF REVIEW -> CONTRAPROVA -> VERDICT
```
