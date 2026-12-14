# Política operacional do GOAL

Atualizada por instrução do usuário em 2026-09-20 (America/Cuiaba).
Complementa o prompt mestre original e os critérios de entrega; não os substitui.
Objetivo: concluir Xiaomi Mesh Monitor, build EXE, QA real, documentação e entrega Git,
seguida da auditoria externa AntiGravity, com confiabilidade e consumo proporcional.

## Modelos e escalonamento

| Papel | Modelo | Esforço padrão |
|---|---|---|
| Principal/orquestrador | gpt-6-astra | low |
| Exploração, inventário, evidência, mudanças mecânicas, testes repetitivos | gpt-5.6-luna | medium; high quando necessário |
| Implementação comum, Python, Web/API/UI, refatorações | gpt-5.6-terra | high; medium para tarefas simples |
| Arquitetura, Rust crítico, concorrência, async, state machines, integração, segurança | gpt-5.6-sol | high; medium quando suficiente |
| Auditoria adversarial independente de gate | gpt-6-astra | low |

Uma falha simples: permaneça no modelo. Duas falhas independentes: escale um nível
ou reformule a estratégia. Concorrência, segurança ou invariante financeira: Sol
imediatamente. Astra medium ou superior exige evidência concreta de insuficiência
de low. Nunca use Astra para mudança mecânica salvo justificativa explícita.
O principal pode integrar os arquivos de configuração desta política como bootstrap;
isso não é justificativa para delegar futuras alterações mecânicas ao Astra.

## Delegação e evidência

Forneça somente objetivo, arquivos/símbolos/testes relevantes, restrições e critérios
de aceite. Defina proprietário exclusivo dos arquivos, dependências e saída esperada.
Paralelize apenas tarefas independentes sem duplicação relevante. Use modelos e
esforços explícitos ao criar agentes; não presuma que TOML muda agentes já ativos.
Respeite os slots disponíveis. Não repita testes verdes sem mudança ou risco novo.
O implementador não pode ser a única autoridade de aprovação.
Antes de fechar qualquer gate, um auditor Astra independente tenta reprová-lo e
registra evidência, limitações e APPROVED ou RETURN_TO_CODEX no relatório do gate.
Revisão Sol auxilia problemas complexos, mas não substitui esse fechamento.

## Gates e retomada

1. Correção funcional: resolver achados, reproduzir falhas e validar correções.
2. Integração: testes relevantes, suíte, lint e revisão adversarial do diff atual.
3. Artefato: reconstruir EXE após última mudança, hash e abrir/fechar/reabrir.
4. QA real: descoberta, login manual seguro, MAIN/NODE e métricas disponíveis;
   dado ausente deve permanecer desconhecido, com motivo técnico demonstrado.
5. Entrega: documentação atual, revisão Git, commit/push autorizado preservando histórico.
6. AntiGravity: auditoria externa real, relatórios obrigatórios no repositório,
   retorno ao Codex se necessário; só aprovação externa permite concluir objetivo global.

Continue entre fases até satisfazer o gate ou encontrar bloqueio real. Preserve
limites de uso do produto; esta política não reativa um GOAL limitado automaticamente.
Não invente execução, altere credenciais ou simule aprovação externa.
Para reverter esta configuração, remova somente os novos perfis e documentos desta
mudança após revisar o diff; nunca descarte alterações preexistentes do aplicativo.

## Estado conhecido na adoção desta política

Consulta do GOAL em 2026-09-20 retornou `usageLimited`. A ferramenta `update_goal`
disponível altera apenas status complete/blocked/paused: não edita o objetivo nem
reativa limites. Esta política fica persistida no projeto e na conversa, sem alegar
alteração do texto interno ou da configuração da thread principal.

Evidência anterior: 51 testes passaram antes das últimas alterações; não representa
a suíte atual. Um teste de login concorrente foi adicionado e falhou como esperado,
sem correção confirmada. EXE anterior ao último ajuste de descoberta está desatualizado.
Último smoke registrado encontrou RD15 e RD18, firmware 1.0.87, papéis UNKNOWN.

Pendências da auditoria anterior, a verificar no código atual antes de implementar:
- expansão Mesh usando clientes comuns e repetindo probes negativos;
- métricas antigas reutilizadas como atuais após falha de collector;
- CPU em razão versus porcentagem no A/B;
- logs térmicos benignos contados como evento e ausência de retenção A/B;
- login concorrente na UI e limpeza incompleta em falhas de encerramento;
- validação insuficiente de manual_hosts no backend;
- build final, QA real autenticado, documentação e auditoria AntiGravity.

Prioridade de retomada: Sol para concorrência/segurança/shutdown, Terra para
térmica/retenção, Luna para evidências e testes delimitados; Astra independente
após integração. O prompt mestre AntiGravity permanece reservado ao Sol.

Referência do formato de agentes: https://developers.openai.com/pt-BR/docs/agent-configuration/subagents

## Uso do JEV — instrução adicional de 2026-09-21

Usar a skill `typesafe-ai` e as ferramentas Jev disponíveis para classificação,
busca semântica, confronto de alegações/evidências e revisão delimitada de patches.
Agrupar perguntas independentes, enviar só trechos necessários sanitizados e
reutilizar resultados enquanto a evidência não mudar. Não chamar modelo para
contagens, checks de sintaxe ou comparações exatas resolvidas por código.
Jev retorna julgamentos tipados; não escreve código nem executa testes. Sua
confiança não prova correção. Resultados incertos, contradições ou `escalate`
exigem inspeção/testes ou modelo de raciocínio adequado. A revisão Astra
independente antes do fechamento de gate continua obrigatória.
Não adicionar dependência cloud ao aplicativo de monitoramento por causa deste
fluxo de desenvolvimento. Nunca enviar senhas, tokens ou payloads brutos privados.
Medir consumo por chamada quando a ferramenta informar; não prometer economia
percentual sem baseline comparável.

Na retomada: pytest registrou 70 passes e 1 falha térmica; Jev conferiu 3
alegações em lote (1240 tokens de entrada/274 saída). Revisão de discovery
recebeu `escalate` (9930 entrada/79 saída), encaminhada a auditor Astra Low.
São evidências de triagem, não aprovação funcional nem resultado da suíte final.
