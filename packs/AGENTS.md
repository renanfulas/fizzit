# packs/ — dono: equipe Codex (`dev_packs`)

Um pack empacota o jeito de operar um segmento. Tem código (ações e regras), mas nenhum dado de
cliente.

Todo subpacote Python, inclusive `tests/`, tem `__init__.py` para participar do grafo de importação.

```text
packs/<segmento>/
  pack.yaml             # nome, versão semântica, ações, capacidades exigidas
  schemas.py            # Proposta e Rascunho do segmento (Pydantic)
  actions.py            # ActionSpecs (contrato ActionSpec)
  policies.py           # regras puras: sem banco, rede ou modelo
  catalog_schema.yaml   # colunas da planilha-modelo e validação
  handoff.yaml          # motivos obrigatórios do segmento
  journeys/             # jornadas padrão, todas desligadas
  decision_points.yaml  # pontos de aprendizado e variantes permitidas
  prompts/              # persona e estilo padrão
```

- `policies.py` e `actions.validate` são funções puras e testadas regra a regra.
- `actions.render` monta a mensagem com dados do rascunho e do catálogo, nunca com texto do modelo.
  Ele descreve o conteúdo (resumo, opções, ações) sem formato de canal; quem desenha é o conector do
  canal (ADR-07).
- O pack declara capacidades (`payment`, `delivery`, `scheduling`); não importa conector.
  Só os módulos de testes podem importar `connectors/_testing/` como kit de contrato compartilhado;
  o código de produção não importa esse kit nem módulos de testes.
- Casos de eval do pack ficam em `evals/packs/<segmento>/`: verdade do catálogo, política
  comercial e, na clínica, recusa de orientação médica e urgência.
- Todos os tenants rodam a versão do pack que está no deploy. Comportamento novo entra atrás de flag
  por tenant (ligada primeiro no tenant piloto); mudança incompatível vira módulo novo
  (`restaurante_v2`), que convive com o anterior. Toda mudança entra no `CHANGELOG.md` do pack.
- Cada ação declara a política de pagamento (ADR-10) e trabalha com preço decomposto: linhas,
  ajustes e taxas vêm do catálogo e das regras, nunca do modelo (ADR-09).
- No piloto (ADR-67), a política antecipada significa pagamento antes do preparo; a emissão do Pix
  depende do aceite da loja na revisão confirmada. Recusa ou silêncio antes da cobrança encerra
  solicitação e reserva. Política de compensação inclui cancelamento pago, teto, responsável e prazo.
- Revisão e estado do rascunho são confirmados atomicamente pelo kernel (ADR-54), inclusive se o pedido
  atravessar canais. Pack não confirma reserva ou pagamento com base em vencimento local;
  pagamento tardio e recurso indisponível seguem a política estruturada de exceção e compensação.
- Cada ActionSpec declara precondições operacionais e comerciais por efeito (ADR-68, ADR-69).
  Snapshot comercial tem origem, versões e validade; validação usa disponibilidade, pausa e horário
  atuais. Revisão nova recalcula pelo catálogo atual completo, informa diferenças e perde o aceite
  anterior; nenhum teste deve aceitar mistura silenciosa de versões.
- Preparo começa por comando autenticado e idempotente, com validação da revisão, versão e estado
  atuais, aceite e pagamento verificados (ADR-90). Mensagem atrasada é aviso, não autorização. A
  disputa iniciar/cancelar usa a mesma transição atômica; cancelamento após início tem política
  própria, sem desfazer silenciosamente preparo já iniciado.
- Regras do pack consideram a loja e os locais de estoque que a abastecem (ADR-19, ADR-20).
- Compromissos (prazo, desconto, troca, reembolso, garantia, brinde) só de dado estruturado ou texto
  aprovado pela loja (ADR-24). Payload com `payload_version` e conversor (ADR-33).
- Pack externo (ADR-17, ADR-23): pacote próprio no entry point `fizzit.packs`; na versão hospedada,
  só da lista fechada.
- Todo campo do schema do pack declara a classe de dado (ADR-37). O que varia por segmento vai no
  `JSONB` do pack; o que varia por cliente vai em campos personalizados da conta (ADR-44).
- Nunca nome de cliente, preço real de cliente ou dado pessoal no pack.
