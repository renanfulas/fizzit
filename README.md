# Fizzit

### O bot de atendimento que não consegue inventar preço.

O cliente conversa com a IA. Quem monta o pedido, confere o preço e executa é o código.

Atendimento e vendas para pequenos negócios no WhatsApp, no site, no Instagram e em qualquer canal
que fale por API. Open source, feito para quem instala e opera bot para clientes de verdade.

[Como funciona](#o-modelo-só-propõe) · [Canais](#um-cliente-vários-canais) · [O que já existe](#status) · [Contribuir](#contribua)

> **Status:** em construção, fase F0 de 7. Ainda não atende cliente. Abaixo estão o desenho e as
> regras que o código segue desde a primeira linha; a tabela de [status](#status) mostra o que já
> existe.

---

## Uma sexta-feira qualquer

21h40, pico de pedidos. O bot de uma pizzaria confirma uma pizza grande por R$ 19,90, o preço da
broto na tabela do ano passado. O cliente paga. A cozinha descobre na hora de montar.

Se você já explicou para o dono de uma loja por que o bot prometeu um desconto que não existe, sabe
que trocar o prompt não resolve. A falha está no desenho: na maioria dos bots com IA, o mesmo modelo
que conversa também escreve o preço, confirma o pedido e decide quando chamar alguém.

## O modelo só propõe

No Fizzit, o modelo entende a mensagem e devolve uma proposta com IDs do catálogo. Um kernel
determinístico confere essa proposta contra o banco, monta o resumo e espera o cliente confirmar
aquela versão. A confirmação congela a revisão numa operação atômica; os efeitos externos usam
operações duráveis, idempotência e reconciliação quando a resposta do provedor se perde.

```text
Cliente: quero uma pizza grande de calabresa e uma coca 2 litros

Fizzit:  Seu pedido (revisão 1)
         1x Pizza grande calabresa ............. R$ 54,90
         1x Refrigerante 2 L ................... R$ 14,00
         Entrega (zona 2) ...................... R$  7,00
         Total ................................. R$ 75,90

         [Confirmar]   [Alterar]   [Falar com atendente]
```

Cada número dessa mensagem saiu da planilha da loja. O modelo entendeu o pedido e devolveu dois
IDs. Se o cliente escreve "troca a coca por guaraná", o resumo vira revisão 2 e o botão da revisão 1
deixa de valer. O clique em **Confirmar** vai direto para o kernel, sem passar pelo modelo.

```mermaid
flowchart LR
    M[Mensagem no WhatsApp] --> I[Ingress grava e responde]
    I --> A[Modelo propõe IDs]
    A --> K[Kernel confere no banco]
    K --> R[Resumo da revisão N]
    R -->|cliente confirma| E[Registra operação e executa]
    E --> L[Loja aceita a revisão]
    L --> P[Emite Pix]
    P -->|pagamento verificado| N[Notifica a equipe]
    N -->|Iniciar preparo autenticado| V[Valida estado e versão atuais]
    V --> C[Registra início do preparo]
```

## O que muda na operação

- **Preço, horário e estoque vêm da planilha da loja.** Uma planilha com linha inválida é descartada
  inteira, e o cardápio anterior continua valendo.
- **Clique duplo e retry apontam para a mesma operação.** A revisão é confirmada atomicamente;
  efeitos com resultado desconhecido são reconciliados antes de repetir a chamada.
- **Pix só conta depois de conferido.** O Fizzit consulta o provedor e confere valor e referência
  antes de oferecer a ação de início do preparo. Cobrança pendente de uma revisão antiga é encerrada; pagamento já
  realizado segue a política de exceção e devolução. Vencimento local nunca prova ausência de pagamento.
- **A loja aceita antes de emitir Pix no piloto.** O cliente confirma o resumo e a loja tem prazo
  para aceitar a mesma revisão. Recusa ou falta de resposta encerra a solicitação sem cobrar.
  Cancelamento depois do pagamento segue um caminho rastreável de devolução.
- **Aviso atrasado não autoriza preparar.** A equipe usa a ação autenticada **Iniciar preparo**;
  o servidor confere a revisão, a versão e o estado atual do pedido. Clique repetido não inicia
  duas vezes; pedido cancelado não ganha autorização nova por uma mensagem antiga.
- **Quando precisa de gente, chama gente.** Reclamação, alergia ou um pedido explícito do cliente
  levam a conversa ao atendente, com o histórico, e o bot fica quieto até ela voltar.
- **Provedor de IA fora do ar não para as vendas.** O pedido continua por botões e listas.
- **Upsell e recompra são medidos contra um grupo de controle.** A oferta que fica é a que vende
  mais do que não oferecer nada.
- **Áudio vira pedido.** Mensagem de voz é transcrita e entra no mesmo fluxo do texto. Print de
  comprovante nunca libera pedido: quem confirma o pagamento é o provedor.
- **Rede com várias unidades.** Cada unidade tem o próprio cardápio, horário, área de entrega e
  número; o cliente fala com a unidade certa.
- **O pedido chega no seu sistema.** Pedido criado, pago ou agendamento confirmado saem como eventos
  por webhook assinado, para o PDV ou ERP da loja consumir.
- **Uma loja não derruba as outras.** Cada uma tem cota de processamento, teto de gasto com IA e
  dados isolados no banco.

## Um cliente, vários canais

O mesmo pedido pode começar no Instagram e terminar no WhatsApp. No Fizzit, canal é uma peça que se
encaixa: cada um declara o que sabe fazer (botões, listas, mídia, mensagem fora da janela), e o
resumo do pedido é desenhado do jeito que aquele canal mostra. Catálogo, kernel, Pix e entrega não
sabem por onde a mensagem chegou.

| Canal | Estado |
| --- | --- |
| WhatsApp | Primeiro canal, em construção (F0 a F2) |
| Canal genérico por API | Planejado conforme demanda; entra na F1 somente se houver consumidor do piloto |
| Site | Planejado (F3) |
| Instagram | Planejado, depois da revisão de app na Meta |

A mesma pessoa em dois canais continua sendo um cliente só: as identidades se unem quando ela
confirma que é ela, e o histórico e a recompra seguem juntos.

## Para quem é

Para quem instala e opera atendimento digital para pequenos negócios: agência, freelancer ou
time interno. O Fizzit separa o que é igual em todo negócio do que muda de um para outro:

| Peça | O que é |
| --- | --- |
| **Core** | Conversa, kernel de pedidos, handoff, jornadas e leitura das decisões de aprendizado. Igual para todos. |
| **Pack de segmento** | O jeito de operar um segmento: restaurante primeiro, clínica depois. |
| **Conectores** | Canais (WhatsApp, site, Instagram, API genérica), Chatwoot, Pix via Mercado Pago, entrega, agenda, planilha. |
| **Tenant** | Cada cliente, com suas unidades e a configuração versionada no banco da instalação. Nenhum dado de cliente entra neste repositório. |

Cliente novo é configuração, não código novo: você liga um pack, escolhe os conectores, aponta a
planilha e passa por um período de copiloto antes de o bot responder sozinho.

## Status

| Fase | Entrega | Estado |
| --- | --- | --- |
| F0 · Fundação | Estrutura, regras de fronteira no CI, entrada durável de mensagens, isolamento entre lojas | Em construção |
| F1 · Catálogo e copiloto | Construção da versão utilizável, seguida de pelo menos 14 dias de observação | Planejado |
| F2 · Pedido e Pix | Kernel de pedidos, confirmação por botão, modo sem IA, Pix | Planejado |
| F3 · Entrega | Cotação e despacho de entregador | Planejado |
| F4 · Jornadas | Recompra, carrinho abandonado, opt-in | Planejado |
| F5 · Aprendizado | Upsell que aprende, previsão de recompra | Planejado |
| F6 · Clínicas | Agendamento, lembrete, regras de dado de saúde | Planejado |

O que já existe: os contratos de canal, domínio, privacidade e rotas; no core, as contas isoladas
por RLS forçada, a cifra por conta, a entrada durável com quarentena, o worker por conversa, o
controle bot/humano, a outbox com reconciliação e a observabilidade mínima. Nada disso está ligado
ainda: a primeira conversa ponta a ponta espera o conector do Chatwoot. O estado detalhado está no
[mapa](docs/MAPA.md).

O CI bloqueia todo PR que falhe em lint, tipos, fronteiras de importação, módulos e camadas do core,
docs vivos, donos de pasta, pacote, título do PR e nas proteções contra vazamento. A varredura de
dados sensíveis procura padrões conhecidos e termos da lista local; não substitui revisão das
fixtures. A guarda de higiene barra `.env` real, caches, logs, backups, bancos locais, fixtures
brutas e conflitos de merge, inclusive quando forçados no Git. Os aceites de preparo, comandos e
links autenticados descrevem o comportamento exigido na F2 e ainda não têm implementação.

O calendário é uma hipótese reestimada após a fundação. A liberação do piloto depende das
[metas de carga, recuperação, custo e qualidade](docs/equipes/criterios-piloto.md); as metas
iniciais de engenharia ainda precisam de ensaio e não são resultados medidos nem SLA comercial.

## Contribua

O Fizzit é construído por duas equipes de agentes de IA (Claude Code e Codex) e por quem mais
quiser entrar, cada uma dona das próprias pastas. Para começar:

1. Abra os docs mestres: [`docs/MAPA.md`](docs/MAPA.md) mostra o que existe hoje e onde fica;
   [`docs/decisoes.md`](docs/decisoes.md) explica por que é assim;
   [`docs/arquitetura/README.md`](docs/arquitetura/README.md) mostra como o sistema funciona, com o
   system design, e onde cada mudança entra.
2. Leia o [`AGENTS.md`](AGENTS.md): o princípio, as fronteiras e as regras de código.
3. Veja o que está aberto na fase atual em [`docs/equipes/divisao-por-fase.md`](docs/equipes/divisao-por-fase.md).
4. Siga o [protocolo](docs/equipes/protocolo.md): contrato antes de código, um cenário por PR,
   revisão cruzada.

Documentação viva: todo PR que muda código atualiza os docs no mesmo PR, e o CI reprova quem não
atualiza. Antes de abrir o PR, rode `python scripts/check_docs.py --write` e depois
`python scripts/check_docs.py`. O título do PR cita o ID da tarefa, por exemplo `(C0.4a)`, ou
`(sem-tarefa)`.

Pack de segmento ou conector novo também pode viver fora deste repositório: publicado como pacote
Python, ele é descoberto como plugin e precisa passar nas mesmas suítes de contrato.

Uma regra vale para todo mundo: nomes genéricos. Nada de cliente, pessoa ou dado real; nos exemplos,
"empresa XXXX, segmento alimentício".

Mais contexto: [`docs/plano.md`](docs/plano.md) (plano e roadmap).

## Desenvolvimento

Requer Python 3.12.

```bash
python -m venv .venv
. .venv/Scripts/activate        # Windows (Git Bash); no Linux/macOS: . .venv/bin/activate
pip install -e ".[dev]"
pytest
ruff check .
ruff format --check .
mypy
lint-imports
```

## Licença

[MIT](LICENSE) por enquanto. A licença definitiva (MIT ou AGPL-3.0 com termo de contribuição) é
decidida antes de o repositório ir a público ([ADR-30](docs/decisoes.md), ainda proposta).
