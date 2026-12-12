# connectors/ — dono: equipe Codex (`dev_conectores`, `testador_contratos`)

Um conector por pasta (`connectors/mercadopago/`, `connectors/chatwoot/` …). Cada um implementa
um contrato de `contracts/` e mais nada.

Todo subpacote Python, inclusive `tests/`, tem `__init__.py` para participar do grafo de importação.

## As nove regras de todo conector

1. Chave de idempotência em toda chamada com efeito.
2. Timeout curto; retry só via outbox, nunca dentro do turno; circuit breaker por provedor e
   por tenant (ADR-06). Timeout após submissão pode ter efeito confirmado no provedor: devolver
   resultado desconhecido com referência de consulta, sem emitir operação nova. Propague o id de
   correlação recebido em toda chamada e log.
3. Modo sandbox obrigatório, usado pelas evals e pelo staging.
4. Webhook autenticado (assinatura do provedor; onde não houver, token secreto e rede privada) e
   entrada idempotente.
   Entrada sem tenant também precisa de autenticação, limite de tamanho e cotas por origem/célula
   antes da quarentena (ADR-71). Sobrecarga antes de persistir recebe rejeição explícita; segredo,
   conteúdo pessoal e payload bruto não entram em log ou alerta.
5. Webhook é aviso, não verdade: consulte o recurso na API do provedor antes de mudar estado.
6. Estados do provedor só avançam; evento fora de ordem é gravado sem fazer o estado voltar.
7. Testes de contrato com fixtures gravadas, sem rede no CI, contra o fake e contra o conector.
8. Desligamento por tenant sem redeploy.
9. Credenciais do escopo dono (empresa, marca ou loja; ADR-45), vindas do cofre de segredos; nunca no
   código, na configuração ou em log.

## Conectores de canal (ADR-07)

Um conector de canal (`connectors/whatsapp/`, `connectors/site/`, `connectors/instagram/`,
`connectors/api_generica/` …) implementa `ChannelTransport` e mais:

- Declara as capacidades do canal: botões e quantos, listas e quantas linhas, mídia, templates,
  envio proativo, janela de resposta e o que acontece fora dela.
- Desenha a mensagem descrita pelo pack (resumo, opções, ações) dentro desses limites, com
  alternativa em texto numerado quando o canal não tem botão.
- Entrega a identidade do contato no formato do canal; nunca une identidades por conta própria.
- No canal compartilhado da equipe (ADR-91), autentica o evento e preserva a referência assinada
  da ação; não deduz tenant pelo número do operador nem aceita tenant cru do payload como prova.
  A resolução validada e a autorização atual pertencem ao servidor, antes do efeito.
- Respeita a política de envio do canal (janela, templates, tags) e recusa o envio fora dela com erro
  explícito, para o core escolher outro canal ou abrir handoff.

## Mais regras que valem para conectores

- Canal com mídia (ADR-14, ADR-41, ADR-55): o webhook grava envelope e tarefa durável de captura e confirma
  depois do commit, sem baixar arquivo. Worker prioritário usa o conector para buscar a mídia,
  cifrá-la e atualizar a referência para pronta ou falhou. Captura tem prazo, limites de tamanho e
  alternativa; o turno nunca recebe bytes nem processa mídia ainda pendente.
- Pagamento (ADR-10): o conector de pagamento implementa as políticas que o provedor suporta
  (antecipado, sinal, na entrega, estorno parcial) e declara as que não suporta.
  Emissão é solicitada pelo kernel após o aceite da revisão no piloto (ADR-67). Cancelar um pedido
  não garante cancelar um efeito em trânsito: consulta e compensação usam a operação original.
  Reconciliar estorno feito no painel do provedor também é parte do contrato.
- Credenciais e dados pessoais do provedor são cifrados com a chave do tenant (ADR-11).
- Conector externo (ADR-17, ADR-23): pode ser publicado como pacote próprio, no entry point
  `fizzit.connectors`, e passar na suíte de contrato. Na versão hospedada, só entra no processo se
  estiver na lista fechada; senão, roda fora, por HTTP e webhook.
- Conector de canal informa o status de entrega de cada mensagem (enviada, entregue, lida, falhou;
  ADR-32).
- Ordem de submissão não é promessa de ordem de visualização. Aviso de pagamento traz ação
  `Iniciar preparo` (ADR-90); o clique segue ao kernel autenticado e idempotente com revisão e versão,
  nunca libera preparo apenas por ter chegado a mensagem. Uma resposta repetida deve mostrar o
  estado atual junto do recibo, sem reapresentar uma permissão antiga como vigente.
- Link para dados pessoais exige sessão autenticada e crachá revalidado antes de consumir token
  e exibir conteúdo (ADR-92). Preview/GET não consome; consumo é ação autenticada. Tokens e URLs
  assinadas são redigidos em logs, traces e métricas; não há promessa de impedir cópia no aparelho.
- A ADR-96 recusou a ADR-01: Chatwoot é o transporte por `ChannelTransport`, sem espelho paralelo
  nem `HumanInbox`. X0.4 espera R3 e as demais dependências do cartão; o kit original X0.3 concluído
  não encerra a evolução X0.3b nem o gate R3.
- Interpretador de canal usa `InterpretadorDeEvento`/`MensagemRecebida` publicados em `contracts/`.
  Seu teste consome `casos_de_contrato` e `AmostrasDoProvedor` de `contracts.fakes.interpretacao`
  pelo executor `connectors/_testing/`, sem duplicar monitor/limites. As amostras do conector são
  sintéticas, com oráculo independente. O monitor detecta os efeitos observáveis documentados e
  mede tempo após o retorno; não interrompe loop nem prova ausência de todo I/O. Verificar os
  limites no contrato antes de interpretar o resultado. X0.4 e a ligação do core têm gates próprios.
- Remoção de membro no inbox (ADR-56) é operação durável, confirmada no destino e reconciliada após falha;
  revogação do core não prova revogação no provedor. A janela de propagação tem limite, métrica e
  alerta. Garantia de corte imediato exige acesso remoto atravessando barreira de autorização própria.
- Testes podem consumir `connectors/_testing/`; código de produção não importa esse kit nem outro
  conector. Execute a coleta padrão do projeto além dos testes específicos antes da entrega.

## Estrutura de um conector

```text
connectors/<nome>/
  __init__.py        # build_<nome>(tenant_config, secrets) -> implementação do contrato
  client.py          # chamadas HTTP ao provedor
  webhook.py         # parse + autenticação do webhook
  fixtures/          # respostas gravadas (sem dados pessoais reais)
  tests/             # testes de contrato e de casos de borda
  README.md          # o que cobre, limites do provedor, como gravar fixtures
```

## Não faça

- Importar `core/`, `packs/` ou outro conector.
- Decidir regra de negócio (área de entrega, preço, prazo): isso é do pack ou do kernel.
- Gravar fixture com telefone, nome ou endereço reais.
