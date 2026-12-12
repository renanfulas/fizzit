<!--
ARQUIVO: procedimento de encaminhamento e reconciliação F0/F1.
AUTORIDADE: orientação de trabalho; não é fonte de status, plano de tarefas ou autorização.
Use junto de [protocolo.md](protocolo.md) e [AGENTS.md](../../AGENTS.md).
-->

# Procedimento de passagem e reconciliação F0/F1

Este documento orienta a preparação de encaminhamentos. Não atribui trabalho à outra equipe,
duplica tarefas nem registra o estado atual do projeto.

## Fontes de autoridade

- O issue de sincronia F0 [#16](https://github.com/renanfulas/fizzit/issues/16) é o índice de
  status e gates entre equipes.
- O corpo atual de cada issue de tarefa define seu escopo e aceite. Comentários antigos e resumos
  em outros documentos não substituem esse corpo.
- O cartão em [tarefas/](tarefas/) fornece dependências, arquivos permitidos e critérios para
  contexto. O pacote gerado por [contexto.py](../../scripts/contexto.py) determina se a tarefa pode
  ser executada.
- [estado-tarefas.yaml](estado-tarefas.yaml) registra conclusões por equipe; não substitui gates
  operacionais.
- PRs, main, CI, código e testes fornecem evidências da entrega. Não alteram por si sós o status do
  issue nem aprovam um gate de fase.

## Preparar uma passagem

1. Comece pela linha pertinente do issue #16 e abra o issue de tarefa já associado. Leia o corpo
   vigente, o cartão, as dependências e o contexto completo.
2. Verifique a base atual, os arquivos e o head do PR relacionado. Registre separadamente o que
   está no código/main, o que consta no estado canônico e quais gates foram demonstrados.
3. Compare as evidências com o aceite do issue. Informe apenas resultados observados: comandos
   realmente executados, checks, testes, revisão e limites do que cada resultado comprova.
4. Se faltar um contrato, siga a seção 1 do [protocolo.md](protocolo.md). Use o issue de contrato ou
   tarefa já existente quando tratar da mesma necessidade; descreva o exemplo mínimo e consumidores
   afetados. Não abra pedido duplicado nem implemente tipos paralelos.
5. Se issue, cartão, estado canônico, PR/main ou evidências discordarem, pare a execução dependente.
   Envie ao integrador as referências em conflito e a evidência necessária para reconciliá-las.
   Não escolha uma fonte por suposição nem atualize o status de outra equipe.
6. Depois de reconciliado, a equipe dona atualiza seu próprio cartão/estado no PR da entrega.
   O integrador atualiza o issue de sincronia e registra o resultado do gate.

A passagem registra tarefa e branch/head/base, arquivos e cenário demonstrado, comandos e
resultados, contratos e docs, pendências ligadas a issues existentes e o próximo ponto de decisão.
Ela relata o trabalho feito; não delega tarefas a Claude nem altera as responsabilidades definidas
no protocolo e em equipes.yaml.

## Gates e decisões externas

- Não ligar rota, worker, bootstrap ou efeito de runtime enquanto os gates correspondentes não
  estiverem comprovados no issue de sincronia e nos cartões. CI verde ou código integrado, isolados,
  não liberam operação.
- P0.2 e D3 dependem da pessoa responsável e do integrador. Registrar cada decisão/evidência no
  cartão ou issue vigente; não inferir aprovação, prazo, fornecedor ou orçamento.
- Credenciais, números, contas e demais dados da instalação permanecem nos sistemas privados da
  operação. No repositório, registrar somente o estado não sensível previsto pelo cartão.
- Tarefa que depende de decisão publicada continua bloqueada até o contexto confirmar a dependência.
  Validação estrutural do cartão ou preparação de um plano não libera execução.
