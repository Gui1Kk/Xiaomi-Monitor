# Arquitetura

## Princípios

1. **Read-only por construção:** apenas uma superfície pequena de descoberta/coleta é exposta; não há método de mutação genérico.
2. **Evidência antes da classificação:** modelo e função vêm de `init_info`/topologia, nunca da ordem de descoberta, hostname ou proximidade física.
3. **Ausente é `None`:** uma métrica não suportada não vira zero.
4. **Falha isolada:** endpoints, hosts e coletores têm timeout e retornam erro contextual sem derrubar a aplicação.
5. **Segredos efêmeros:** `stok` fica em memória; a senha também, salvo se o usuário marcar "Lembrar senha" (Gerenciador de Credenciais do Windows, presa ao MAC do roteador); persistência e export passam por sanitização.
6. **Diagnóstico conservador:** temperatura alta isolada não confirma thermal throttling.

## Fluxo

```text
Windows network context
  -> bounded candidate list (gateway, valid LAN neighbors, small fallback)
  -> HTTP/HTTPS init_info probes
  -> identity + evidence-based role
  -> passive port/external metrics
  -> optional user-initiated authentication
  -> independent allowlisted API collectors
  -> optional read-only SSH collector when port/credentials are available
  -> thermal analyzer
  -> sanitized bounded SQLite history
  -> PySide6 dashboard / diagnostics / export / A-B report
```

## Concorrência

A UI possui um event loop `asyncio` persistente em uma thread dedicada. Isso mantém o `httpx.AsyncClient` no mesmo loop entre autenticação, refresh e renovação de sessão. As operações são submetidas sequencialmente, impedindo duas coletas completas simultâneas. A thread da interface nunca executa I/O de rede bloqueante.

## Persistência

O histórico normal e as sessões A/B usam bancos separados. A retenção do histórico é limitada. A exportação é feita a partir das linhas sanitizadas, não do estado bruto de autenticação. Arquivos mutáveis ficam no diretório de dados do usuário, inclusive no executável empacotado.

## Papel Mesh

`MAIN` e `NODE` requerem evidência explícita. Ser o gateway pode ser registrado como evidência L3, mas não deve, sozinho, provar controller Mesh. Da mesma forma, um equipamento não ser gateway não prova que ele é node. Enquanto a topologia autenticada não puder ser consultada, `UNKNOWN` é um resultado válido.

## Extensão segura

Novos endpoints devem ser adicionados como coletores nomeados, com campos esperados, timeout, sensibilidade e teste. Rotas que podem revelar senha/configuração ou alterar estado ficam desabilitadas. A pesquisa em `docs/endpoint-catalog.json` não é carregada cegamente como permissão de execução.
