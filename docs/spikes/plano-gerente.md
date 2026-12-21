# Fizzit · Gerente da loja por conversa

Proposta de produto complementar ao [plano técnico](../plano.md). Referência da análise
`941e025`, durante a F0. As fases e os [critérios do piloto](../equipes/criterios-piloto.md)
continuam vigentes. Este plano orienta ensaios e decisões futuras, sem liberar cartões ou efeitos reais.

**O dono fala, confere a mudança e decide. O Fizzit acompanha o resultado e volta a chamar
quando há algo a resolver.** Começar pela rotina de uma loja do segmento alimentício. Medir
tempo poupado, faltas, perdas por vencimento e margem das vendas registradas.

## A primeira experiência

> **Gerente** · “A torta pequena foi pra treze e cinquenta e acabou a grande.
> Me lembra de comprar na segunda.”
>
> **Fizzit** · Loja Norte · Torta P de R$ 12,50 para R$ 13,50. Torta G esgotada.
> Lembrete de compra na segunda às 8h, no horário da loja.
>
> **Confirmar** · **Corrigir** · **Cancelar**

A loja e o horário vêm do contexto autorizado e das preferências salvas. Se houver duas lojas
possíveis, perguntar apenas qual delas. Se o valor estiver ambíguo, pedir o preço. Mostrar antes
e depois, inclusive o que o consumidor verá. Uma confirmação cobre apenas as mudanças exibidas
que a pessoa pode autorizar. Uma compra ou um pagamento exige sua própria revisão.

- **Entrada inicial.** Google Sheets para muitos itens. Áudio ou texto no WhatsApp da equipe
  para criar e corrigir itens no dia a dia. Comparar variações, unidade, preço e disponibilidade.
  Uma linha inválida preserva a carga anterior inteira. Ausência na lista não exclui produto.
  Se uma planilha antiga trouxer de volta a torta esgotada por voz, destacar o conflito e
  manter a versão vigente até a pessoa autorizada resolver a diferença.
- **Poucos toques.** Resolver o caso simples na conversa. Para listas, conflitos ou detalhes
  privados, propor uma página móvel autenticada. Testar uma PWA se houver uso recorrente.
  ChatGPT ou outro assistente pode ser uma entrada opcional. Integrações de terceiros via MCP
  ficam fora do processo e depois do Gate Plataforma (ADR-23, ADR-86).
- **Memória da equipe.** Falta confirmada abre um acompanhamento por loja, item e episódio.
  Lembrar no dia de compras ou agora se crítico. “Comprei” troca o aviso por uma conferência
  no dia seguinte. Só o recebimento confirmado repõe o saldo. Permitir adiar, encerrar e avisar
  que voltou. Cancelar avisos superados, inclusive os que ainda aguardam envio.

## Onde cabe no plano

| Etapa | Base prevista | O que acrescentar ou avaliar |
| --- | --- | --- |
| F0 em curso | Entrada, isolamento, efeitos duráveis e recuperação | Só exemplos fictícios, protótipos locais e simulações sem rede. Preservar o caminho do piloto. |
| F1a e F1b | Catálogo, disponibilidade, planilha, transcrição, nota privada do copiloto e observação supervisionada | Medir correções, tempo e ambiguidades. A transcrição do copiloto por si só não autoriza editar o catálogo por voz. |
| F2 | Revisão, reserva, autorização da equipe, aceite da loja e Pix do consumidor | Aproveitar esses padrões para propor comandos administrativos e lembretes. Definir permissões e contratos próprios antes de ligar qualquer comando novo. |
| F4 | Eventos, consentimento, jornadas, experimentos e relatório | Resumo semanal por função, campanhas fixas e medição com grupo de controle. Validar os canais e destinatários antes do envio. |
| F5 | Recomendação de ofertas e recompra, cada método condicionado ao seu Gate de Dados | Identificar ciclos semanais, testar momento e oferta. Previsão de demanda por produto precisa de histórico e avaliação próprios. |
| Trilha Plataforma | Importação assistida de cardápio por foto, PDF ou link | Aproveitar a revisão móvel. A leitura de lotes no recebimento é outro caso de uso. |
| Extensões a decidir | Inventário por lote, compras de fornecedores e contas a pagar | Validar demanda, cobertura dos dados, custo e responsáveis. Sem data ou fase atribuída. |

A entrega da F3 e o pack de clínica da F6 mantêm seus escopos. A adoção de um canal novo
depende de demanda e operação estável. O piloto segue sem console completo, aplicativo nativo,
integração com PDV ou controle de receitas por insumo.

## Trabalho que pode avançar em paralelo

Ordem recomendada para a equipe Codex. Cada ensaio termina em um resultado verificável com
dados fictícios. Os três primeiros aproveitam a preparação local de catálogo, revisão e reposição.
Esses exemplos ainda estão em branches separadas. Nenhum formato de ensaio vira contrato por padrão.

| Prioridade | Ensaio independente | Como saber que funciona | Dependência para integrar |
| --- | --- | --- | --- |
| 1 | Unir a revisão do cardápio e a agenda de reposição com exemplos de texto e áudio já transcrito | A frase acima exibe três mudanças. Cancelar ou repetir não gera aviso extra. “Comprei” não torna o produto disponível. | Catálogo e carga, transcrição, evento confirmado de falta ou retorno e agendamento. |
| 2 | Central de aprovações no celular, com dados simulados | Exibir uma decisão por vez com loja, origem, diferença, prazo e consequência. Recusar, corrigir ou aprovar. Bloquear revisão antiga e permissão revogada. | Ações tipadas e autorização de cada domínio, consulta de estado e recibo pelo servidor. |
| 3 | Simular risco por lote e sugestão de compra | Reproduzir a conta abaixo, inclusive com dois lotes, venda parcial, atraso, reserva e compra a caminho. Sinalizar saldo incerto. | Fonte de estoque por local, movimentos, validade, custo, cobertura das vendas e prazo do fornecedor. |
| 4 | Montar um resumo semanal a partir de fatos fictícios | Repetir a semana sem duplicar vendas. Separar item parado de item esgotado. Cada papel vê apenas sua loja e seus indicadores. | Eventos deduplicados, período local, permissões, política de envio e conectores. |

O [plano da F1](../equipes/plano-f1-corda.md) propõe C1.1 antes de X1.1 (planilha), C1.1 e
C1.2 antes de X1.2 (restaurante), C1.5 para publicação e C1.8 para transcrição. Conferir a liberação
da fase e gerar o contexto completo de cada cartão antes de executar. Os ensaios podem usar
`evals/packs/` com entradas e saídas locais, sem importar o core ou criar uma API paralela.

## Como evitar perdas e comprar melhor

1. **Receber.** Começar por pedido, nota do fornecedor, planilha ou fala. Conferir item,
   local, lote, validade, quantidade por embalagem, custo e divergências. Cinco caixas de
   doze são 60 unidades se o cadastro confirmar a conversão. Separar validades diferentes
   e impedir que a nota e a câmera deem entrada duas vezes na mesma entrega.
2. **Contar.** Mais adiante, testar no Pro uma câmera que leia código, lote e data impressa,
   além de sugerir a contagem visível. Começar por embalagem, depois avaliar vídeo. Pedir
   outra foto ou confirmação para caixas ocultas, rótulos ilegíveis, datas ambíguas ou
   possível repetição. Medir erros por campo, tempo de conferência e custo por recebimento.
3. **Girar.** Destinar primeiro o lote que vence antes (FEFO), respeitando reservas e a data
   limite de venda. Distribuir a demanda uma única vez entre os lotes. Bloquear vencidos.
   Sem saldo confiável ou com vendas de balcão ausentes, indicar cobertura e pedir contagem.
4. **Repor.** Projetar o saldo ao longo do prazo de entrega e até a compra seguinte. Descontar
   saídas e vencimentos, considerar entregas previstas no período e estoque de segurança.
   Limitar a compra ao que pode girar durante a validade. Se o mínimo do fornecedor
   passar desse limite, sugerir fracionar, negociar ou adiar. Mostrar custo total e impacto no caixa.
5. **Agir.** Antecipar o aviso quando o ritmo de venda for insuficiente. Priorizar o lote,
   rever a próxima compra e só então simular combo ou desconto dentro da margem aprovada.
   Recalcular depois de cada movimento e suspender a oferta quando o risco desaparecer.

**Caso de teste.** Um lote tem 120 unidades livres, custo de R$ 3,20 cada e 30 dias de venda.
Com duas saídas por dia e cobertura completa, a projeção é de 60 vendidas e 60 em risco,
ou R$ 192,00 a custo. A quatro por dia, o risco projetado zera. Registrar perdas efetivas
separadamente. A projeção por si só não comprova economia.

## O que chega ao dono

**Toda semana**, enviar automaticamente a donos, gerentes e demais destinatários autorizados
um resumo por e-mail, WhatsApp da equipe ou ambos, conforme preferência e escopo. Mostrar período,
loja, fontes, vendas registradas, comparação com semana equivalente, produtos com e sem saída,
dias de indisponibilidade, lotes em risco, contas próximas e decisões pendentes. Destacar a ação
mais útil. Indicar lacunas e mandar o mínimo no canal, com detalhes em sessão autenticada.
Oferecer leitura em áudio se houver demanda.

> **Loja Norte · segunda-feira**
> Dos produtos que acompanho, dois ficaram sem venda. Um passou a semana esgotado.
> O outro tem 60 unidades em risco de vencer. Sugiro adiar a reposição desse item e
> testar um combo. Há também uma conta vencendo amanhã.
> **Revisar combo** · **Ver conta** · **Ouvir resumo**

**Campanhas.** Distinguir a sugestão durante a compra da reativação de quem costuma pedir
toda semana. Para contato proativo, verificar consentimento vigente, descadastro, frequência,
canal, público, limite de gasto, margem e estoque até o envio. O responsável revisa a campanha.
Começar com oferta fixa e grupo de controle. Medir margem adicional após desconto e custo de
envio, evitando premiar compras que já ocorreriam. Aprendizado em segundo plano, com validação
histórica e retorno à opção de controle (ADR-05, ADR-70).

**Contas e fornecedores.** Primeiro organizar documentos, responsáveis e lembretes. Responder
“quando fecha a fatura?” com a fonte e distinguir fechamento de vencimento. Depois, preparar
cotação e pedido para aprovação. Pagar é uma extensão separada do Pix recebido na F2.
Antes de habilitar, decidir o domínio responsável, limites, provedor,
revisão jurídica e de segurança, autenticação adicional e reconciliação. Simular com dados fictícios.

- Conferir obrigação, fornecedor, beneficiário, destino, vencimento e total atualizado na fonte
  autorizada, inclusive encargos de boleto atrasado. Mudança exige nova aprovação. Distinguir
  aprovação, agendamento, liquidação e falha. Resultado incerto exige consulta e alerta.
- Avaliar cartão empresarial virtual limitado por fornecedor, sob controle do emissor, usando
  referência opaca. Sem custódia pelo Fizzit, senha, número de cartão ou código de segurança
  no chat, no modelo ou no armazenamento. O índice cego pesquisa identificadores e o saneador
  remove dados de cartão do texto. Nenhum dos dois oferece uma carteira (ADR-25, ADR-95).

## Como ligar sem refazer o produto

Manter o monólito modular. A mesma revisão pode aparecer na conversa e na página móvel.
O estado e as regras de cada decisão permanecem no módulo responsável.

| Situação na base consultada | Evidência e limite |
| --- | --- |
| Já há código | [Organização](../../core/organizacao/api.py) relaciona lojas, fusos e locais. [Autorização](../../core/autorizacao/api.py) verifica permissões. [Efeitos](../../core/efeitos/api.py) registra operações, deduplicação e alertas. |
| Há contrato ou desenho parcial | [Mídia](../../contracts/midia.py) representa uma referência. [Catálogo](../../core/catalogo/api.py), [recursos](../../core/recursos/api.py), [kernel](../../core/kernel/api.py) e [pagamentos](../../core/pagamentos/api.py) têm interfaces ainda sem essas operações. |
| Exige decisão nova | Comandos administrativos, controle de lote, recebimento, compras, contas a pagar e conectores de saída. Definir fonte da verdade por local e resolver conflitos entre planilha e edição por voz antes da escrita. |

- **Entrada e revisão.** Separar atendimento ao consumidor do canal autenticado da equipe.
  Transcrição e documento são entradas não confiáveis. O modelo propõe
  intenção e IDs. O servidor extrai e valida o valor explicitamente informado,
  usa centavos inteiros com moeda, consulta o banco e monta o resumo. Preservar a revisão comercial
  já apresentada ao consumidor dentro da validade e revalidar a disponibilidade (ADR-64, ADR-69).
- **Execução.** Confirmação direta ao kernel. Conferir conta, loja, destinatário, crachá,
  revisão e estado atuais. Referência assinada e sessão autenticada nos links. Gravar decisão
  e intenção de efeito na mesma transação curta. Rede e modelo ficam fora dela. Revalidar na
  saída e reconciliar antes de repetir (ADR-50, ADR-68, ADR-89, ADR-91, ADR-92).
- **Fronteiras.** A equipe Claude define contratos, autorização, módulos e montagem. A equipe
  Codex prepara conectores, packs, avaliações e aprendizado. A montagem em `bootstrap/` liga
  os adaptadores pelos contratos. O agendador chama a API do responsável. O pack declara
  capacidades. Dados pessoais ficam fora de logs e eventos
  de aprendizado. Aplicar limites por conta para mídia e mensagens.
- **Ativação.** Testar em modo de sugestão com uma loja. Comparar com um grupo de controle,
  testar a mesma chave em duas contas, correção simultânea, clique repetido e resposta perdida.
  Acompanhar erros, fila, custo, intervenções e alertas ignorados. Se o saldo divergir ou houver
  ação indevida, suspender os efeitos da função, reconciliar os pendentes e voltar à revisão manual.

**Hipótese comercial para validar.** Essencial com conversa, cadastro, lembretes e resumo.
Pro com lotes, câmera, prevenção de perdas e campanhas. Premium com previsão avançada,
compras e pagamentos sujeitos a aprovação. Validar economia, custo de suporte e disposição
a pagar antes de fechar os planos.

Consultar o [mapa](../MAPA.md), o [guia de arquitetura](../arquitetura/README.md),
as [decisões vigentes](../decisoes.md) e a [divisão por fase](../equipes/divisao-por-fase.md)
para converter uma proposta validada em trabalho das equipes.
