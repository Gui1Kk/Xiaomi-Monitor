# Evidência de topologia pública — 2026-09-20

Coleta read-only pelo agente principal; sem autenticação, alteração de roteadores
ou gravação de payload bruto. HTTP GET com timeout 3s, trust_env=False e sem redirects.

Endpoint consultado em ambos: `/cgi-bin/luci/api/misystem/topo_graph`.
Ambos retornaram HTTP 200, `Content-Type: text/html; charset=utf-8`, mas o corpo
foi decodificado como JSON objeto com `code=0` e chaves `show`, `graph`, `code`.
O tipo MIME sozinho não deve excluir um corpo JSON válido.

Projeção mínima dos campos estruturais observados:

```json
{
  "192.168.31.1": {
    "graph": {
      "ip": "192.168.31.1",
      "hardware": "RD15",
      "mode": 0,
      "renumber": 1,
      "leafs": [
        {"ip": "192.168.31.238", "hardware": "RD18", "mode": 1, "onlines": 0}
      ],
      "onlines": "6"
    }
  },
  "192.168.31.238": {
    "graph": {"ip": "192.168.31.238", "hardware": "RD18", "mode": 3}
  }
}
```

A árvore retornada pelo equipamento .1 é evidência estrutural da relação
raiz .1 → filho .238. Os valores numéricos `mode` e `onlines` não foram
interpretados isoladamente como papel, disponibilidade ou qualidade do backhaul.
SSID, nomes, locale e demais campos não necessários foram omitidos.

O parser existente retornou UNKNOWN para os dois equipamentos nesta coleta,
pois exigia identificadores routerId/MAC ausentes nesta estrutura. A integração
do formato root/leaf e da consulta pública foi encaminhada aos agentes Sol.
Este documento prova a resposta observada, não a correção já integrada, login
bem-sucedido, telemetria autenticada ou aprovação de qualquer gate.
