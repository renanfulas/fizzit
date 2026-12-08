# Plano técnico do Fizzit

O plano completo é um documento interno com duas abas: o plano e a revisão de arquitetura.
Este resumo é a versão pública.

## Em uma página

- **Produto:** agente de atendimento e vendas multicanal, WhatsApp primeiro, que instalamos e
  operamos (estilo FDE). Piloto previsto: empresa XXXX, segmento alimentício (identificação genérica
  neste repositório). Outros canais,
  plataforma de agências e pack clínica avançam conforme demanda, capacidade e evidência do piloto.
- **Forma:** monólito modular, com banco de dados da aplicação compartilhado e RLS por conta;
  plano de controle em banco próprio. Core, packs, conectores e configuração versionada compõem o
  produto. Empresas, marcas, lojas e locais de estoque pertencem à conta. Começa com uma célula;
  mecanismos de plataforma são entregues conforme os gates, sem criar infraestrutura extra por cliente.
- **Coração:** o modelo propõe, o kernel decide. Confirmação atômica da revisão do rascunho,
  registro durável das operações, outbox e reconciliação de efeitos externos com resultado
  desconhecido. Registro de decisão por turno.
- **Primeiro fluxo pago:** cliente confirma a revisão, o kernel reserva com prazo, a loja aceita
  aquela revisão e só então o Pix é emitido. Pagamento verificado gera notificação com a ação
  autenticada `Iniciar preparo`; a transição idempotente confere revisão, versão e estado atuais,
  aceite e pagamento e disputa atomicamente com cancelamento (ADR-90). Rejeição ou
  silêncio até o prazo encerram a solicitação sem cobrança; pagamento descoberto após cancelamento
  segue reconciliação e compensação, nunca preparo automático (ADR-67 a ADR-69).
- **Consultas e transações:** o agente recebe Protocols de leitura segregados de comandos,
  injetados pelo `bootstrap/`. Contexto e consultas usam transações curtas; o modelo roda fora de
  qualquer transação, e a escrita revalida versões, estado e autorização antes de gravar a outbox
  (ADR-88, ADR-89).
- **Equipes:** Claude (core, contratos, integração) e Codex (conectores, packs, aprendizado), com
  donos de pasta verificados no CI. Ver `docs/equipes/`.
- **Decisões de arquitetura:** `docs/decisoes.md`; contagem e propostas atuais em `docs/MAPA.md`.

## Roadmap por evidência (1 dev + agentes)

As cerca de 22 semanas do plano original são uma hipótese inicial. O caminho crítico e as
dependências externas serão reestimados ao fechar a F0 e depois da observação do copiloto. As
estimativas abaixo não são datas de compromisso nem autorizam pular um gate (ADR-70).

| Fase | Estimativa de referência | Entrega | Gate de saída |
| --- | --- | --- | --- |
| F0 · Fundação | Referência de 4 semanas; reestimar pelo caminho crítico | Dados em fatias, ingress e outbox duráveis, limites antes do tenant, RLS, captura de mídia, spike Chatwoot, PITR e restore suspenso; vínculos fixos | Isolamento, recuperação e conversa ponta a ponta; metas e orçamento do piloto registrados |
| F1a · Construção do copiloto | Referência de 2 semanas após a F0 | Agente, `Catalog`, sync de planilha, pack restaurante v0 e copiloto utilizável | Evals sem preço inventado; versão estável e instrumentada liberada para observação |
| F1b · Observação do copiloto | Pelo menos 14 dias após a versão utilizável | Uso supervisionado e amostra representativa, com baseline e custos | Critérios de qualidade e valor registrados e atendidos; ampliar a janela se a amostra for insuficiente |
| F2 · Pedido e Pix | Referência de 4 semanas após os gates anteriores | Aceite antes do Pix, reservas, precondições da outbox, revisão comercial e revalidação operacional, modo sem LLM, templates e compensação | Pedido pago ponta a ponta; falhas ensaiadas, carga de uma loja e limites do piloto atendidos |
| F3 · Entrega | Referência de 2 semanas; após estabilizar o piloto | Um provedor escolhido entre Uber Direct e iFood, gatilho de despacho e plano B | Entrega real rastreada, plano B testado e capacidade de suporte preservada |
| F4 · Eventos e jornadas | Referência de 3 semanas; conforme demanda e capacidade | Eventos, experimentos com holdout, opt-in, jornadas e relatório | Opt-in auditado, holdout, qualidade de atribuição e custo conhecidos |
| F5 · Aprendizado | Sem semana automática de início; depende do gate de dados de cada método | Bandit e recompra com backtest | Upsell com exposições/conversões e controle; recompra com ciclos e backtest; operação monitorada |
| F6 · Pack clínica | Referência de 6 semanas; só com demanda e capacidade confirmadas | Agendamento, lembrete D-1 e regras de dado de saúde | Restaurante estável, revisão jurídica e evals clínicas; nenhum `if pack` no core |

F1a e F1b são subetapas da F1: rótulos continuam `fase:F1` e branches usam `codex/f1-*` ou
`claude/f1-*`. A divisão não cria fases ou rótulos novos.

API genérica, descoberta de plugins, site e Instagram mantêm os contratos genéricos, mas sua
implementação entra quando houver consumidor ou demanda validada. Não são requisitos automáticos
para aprovar o copiloto do piloto. Preparar acessos, sandbox, spike e submissão de templates começa
cedo; habilitar efeitos reais continua dependente dos gates.

## Gates

- **Gate Copiloto (F1b):** construção concluída antes de iniciar os 14 dias de observação. Medir
  aproveitamento correto, tempo poupado, intervenção, abandono e custo contra uma baseline; janela
  cumprida sem amostra representativa não aprova o gate.
- **Antes do primeiro Pix real:** ensaios sandbox, perfil de pico de uma loja, limites de latência,
  RPO/RTO e orçamento preenchidos e atendidos conforme
  [`criterios-piloto.md`](equipes/criterios-piloto.md). Inclui rejeição/silêncio da loja, cancelamento
  com efeito na fila, preço preservado com estoque/pausa atuais, pagamento tardio e recuperação.
  Inclui iniciar preparo contra cancelamento e aviso atrasado, comando do número compartilhado
  com conta assinada e crachá atual, e link encaminhado/revogado sem acesso a dados (ADR-90 a ADR-92).
- **Gate Piloto (fim da F2):** pedido aceito, pago e liberado ponta a ponta, com evidência dos
  requisitos anteriores. A ocorrência de um pedido pago não aprova, sozinha, valor ou custo da operação.
- **Gate Operação Estável:** observar um ciclo operacional representativo definido antes do piloto,
  incluindo pico, com metas, alertas, custo técnico e esforço FDE/suporte medidos. É pré-requisito de
  ampliar canais, delivery, plataforma ou segmento; cada frente exige demanda e capacidade disponíveis.
- **Gate Plataforma (antes da primeira agência externa):** validade de rota por célula e troca de vínculo ensaiadas, console por API com papéis de agência,
  publicação de configuração com simulação, importação de cardápio, verificação de agências, Tech
  Provider aprovado, licença decidida, economia unitária medida, restauração por conta ensaiada,
  teste de carga do pico simultâneo e uma segunda pessoa de plantão. Restore e migração têm ensaios
  próprios com reconciliação; revogação remota de acesso ao inbox tem confirmação e janela medida.
- **Gate de Dados (antes da F5):** fatos comerciais instrumentados desde o primeiro fluxo pertinente,
  atribuição, janela e amostra declaradas por hipótese. Upsell exige exposições/conversões suficientes;
  recompra exige também ciclos observáveis e backtest. Cada método passa por seu próprio aceite;
  enquanto insuficiente, manter ofertas fixas e experimentos simples com controle.

O modelo de dados nasce para muitas contas, marcas e lojas; a implementação segue só o que o piloto
precisa (ADR-36).

As metas iniciais são propostas de engenharia, não SLA nem resultado medido. A C0.13 compara bancos
lógicos no mesmo serviço e instalações separadas, com custo mensal, conexões, domínio de falha,
PITR e função da réplica (alta disponibilidade ou leitura). A topologia só é escolhida dentro do
orçamento declarado; o detalhamento e o estado de cada critério ficam no documento do piloto.

A execução por agentes exige pacote com regras obrigatórias e decisões vigentes das dependências;
se faltar uma delas ou o orçamento não comportar o conteúdo obrigatório, a tarefa permanece
bloqueada, com motivo explícito (ADR-93). Essas correções não implementam o runtime do core.

## Pré-requisitos da F0

- [x] Nome do produto: **Fizzit**
- [x] Autorização para reaproveitar o código do projeto base e publicar o Fizzit como open source
- [ ] Instância de teste do Chatwoot e número de teste na Meta Cloud API
- [ ] Licença decidida antes de tornar o repositório público (ADR-30)
- [ ] Empresa piloto (empresa XXXX, segmento alimentício) de acordo com o copiloto
- [ ] Portfólio do Fizzit verificado na Meta, número do Fizzit para o canal da equipe e pedido de
      Tech Provider iniciado (ADR-72)
- [ ] Acesso ao número da marca piloto pelo portfólio da empresa dona (ADR-72)
- [ ] Commit inicial (bootstrap) aprovado na `main`, com identidade de commit genérica (ADR-77)
