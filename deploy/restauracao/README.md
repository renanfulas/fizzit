# Runbook de restauração (C0.8, parcial)

Como restaurar o Fizzit depois de perder ou corromper um banco: ordem fixa, o que sobrevive ao
restore, o que o código já garante e o que ainda **não foi medido nem ensaiado**. Decisões:
ADR-53 (restauração suspensa), ADR-60 (PITR, diário de exclusões, outbox desconhecida), ADR-65 e
ADR-101 (Postgres gerenciado com PITR), ADR-75 (reespelhamento do inbox) e ADR-96 (Chatwoot, sem
restore por conta).

Este arquivo usa só **placeholders** entre `<...>`. Host, conta, região, nome de instância,
caminho de máquina, token e chave reais ficam no runbook privado da instalação, nunca aqui.

## Estado: parcial

| Parte | Estado |
| --- | --- |
| Efeitos suspensos, outbox desconhecida, liberação só depois de reconciliar e reaplicar o diário (código e testes `banco`) | Pronto: `core/efeitos`, `bootstrap/restauracao.py` |
| Diário de exclusões: porta só de acréscimo, pseudonimizado e cifrado, com armazenamento de teste | Pronto (porta); o adaptador real de objetos em outra conta **pendente** |
| Ordem do restore, dependências, chaves, mídia e Chatwoot | Este documento; ainda **não ensaiado** |
| PITR de 7 dias e backup base diário ligados na instância | **Pendente**: a instância da ADR-101 não está provisionada |
| Ensaio de restore, **RPO** e **RTO** medidos | **Pendente: não medido, aguarda a instância da ADR-101** |
| Ensaio do Chatwoot (PITR do banco inteiro) e do reespelhamento (ADR-75) | **Pendente** |
| Despachante ligado no `bootstrap/` (`servir`) | Pronto só em desenvolvimento; o adaptador do cofre de produção está **pendente**, e o ritual abaixo ainda é chamado à mão |

Os testes do repositório **simulam o estado** que um restore deixa (o banco volta no tempo, o
provedor falso não): provam que o código não repete efeito e não libera a conta antes da hora. Não
provam PITR, RPO nem RTO, e nada aqui é aprovado por estimativa (ADR-70; `criterios-piloto.md`).

## Metas a comparar (alvos de engenharia, não medidos)

| Indicador | Alvo | Estado |
| --- | --- | --- |
| RPO | até 5 min de perda no cenário de restore | Pendente: não medido |
| RTO | até 60 min, da declaração do incidente até operação segura (chaves, mídia, exclusões e reconciliação aplicáveis) | Pendente: não medido |

Se o ensaio não alcançar o alvo, corrige-se a solução ou revisa-se a meta com justificativa antes
da operação real; a fase segue bloqueada até novo ensaio. Meta não se ajusta depois de uma falha
só para registrar o gate como aprovado.

## O que volta no tempo e o que não volta

| Item | Onde mora | Volta ao ponto do restore? | Consequência |
| --- | --- | --- | --- |
| Bancos `core`, `controle` e Chatwoot | Postgres gerenciado (um serviço, três bancos lógicos) | Sim | Perde o que veio depois do ponto; é o RPO |
| Diário de exclusões | Armazenamento de objetos de **outra conta** (`<bucket-do-diario>`) | **Não** | Reaplicar antes de liberar a conta |
| Chaves das contas (embrulhadas) e chave mestra | Cofre de segredos (`<cofre>`) | **Não** | Nunca restaurar o cofre a um ponto anterior (ver passo 3) |
| Mídia cifrada | Armazenamento de objetos (`<bucket-de-midia>`) | **Não** | Referências do banco podem faltar ou sobrar |
| O que os provedores já fizeram (canal, pagamento, despacho) | Provedores externos | **Não** | Consultar o provedor; nunca reenviar às cegas |
| Credenciais de saída | Cofre de segredos | **Não** | Ficam bloqueadas até a liberação |

O banco restaurado não sabe o que o provedor viu depois do ponto. Todo item da outbox ainda não
terminado vira resultado desconhecido e é lido com a mesma chave de idempotência; o que a leitura
diz que nunca saiu **escala para uma pessoa decidir** e não volta sozinho a `pendente` (ADR-60, F0,
sem pagamentos). Pagamentos entram no ensaio da F2.

## Antes do primeiro dado real (checklist de provisionamento, na instalação privada)

- [ ] Postgres 16 gerenciado em `<regiao>`, uma instância com os bancos `core`, `controle` e o do
      Chatwoot (com `pgvector`), papéis da ADR-94, **PITR de 7 dias** e backup base diário (ADR-101).
- [ ] Alerta de atraso do arquivamento do log, com responsável nomeado (ADR-65).
- [ ] Cópia de backup em serviço de arquivos **não** conta como PITR (ADR-101).
- [ ] Armazenamento do diário em outra conta, com versionamento, retenção imutável e acesso só de
      acréscimo para o papel do Fizzit; adaptador `DiarioDeExclusoes` ligado no `bootstrap/`.
- [ ] Cofre de segredos com cópia da chave mestra em local separado do banco; teste de leitura de
      uma chave de conta de teste.
- [ ] Credenciais de saída (canal, Chatwoot, pagamento) revogáveis por quem opera o incidente.
- [ ] Papel de quem declara o incidente e de quem libera a conta definidos (nunca um agente).
- [ ] Ensaio de restore agendado (mensal, ADR-65) em instância de teste **sem** credenciais de
      produção nem destino real de efeito (ADR-53).

## Procedimento (ordem fixa)

Registre cada passo com hora em UTC no log do incidente da instalação privada. Não pule passo e
não reordene: a ordem é o que impede um efeito repetido.

0. **Declarar.** Anote `T_incidente` (UTC) e o ponto alvo `T_ponto` (UTC, o último momento bom
   conhecido). O relógio do RTO começa aqui.
1. **Congelar a origem.** Pare o ingress, os workers e o despachante do ambiente afetado e
   **bloqueie as credenciais de saída** (token do canal, do Chatwoot, de pagamento). Nada novo entra
   nem sai enquanto o restore não terminar.
2. **Restaurar os bancos por PITR** para `T_ponto`, em instância nova (`<instancia-restaurada>`),
   sem sobrescrever a original até conferir. Os três bancos lógicos no **mesmo** ponto. O Chatwoot é
   restaurado **inteiro**: não há restore por conta (ADR-96, condição 3). Registre a hora em que o
   restore terminou e o último estado durável recuperado (insumo do RPO).
3. **Chaves e marcas.** O registro das marcas do banco (ADR-118) também **não** é restaurado.
   Confirme que o cofre está como estava no incidente: **não** restaure o cofre a um
   ponto anterior. Apagar a chave de uma conta é o que torna ilegível o dado dela, inclusive nos
   backups (ADR-11); um cofre antigo ressuscitaria chave de conta já excluída, e o diário atual não
   consegue provar essa exclusão (ver pendências: a entrada de conta inteira é selada com a chave
   que a exclusão apaga). Se o cofre também foi perdido, pare e decida com quem orienta o projeto
   antes de seguir. Sem a chave de uma conta, a conta **não** é liberada.
4. **Mídia.** Compare as referências do banco restaurado com os objetos: referência sem objeto é
   registrada como mídia indisponível (com alternativa, ADR-55); objeto sem referência (criado
   depois de `T_ponto`) **não é apagado às cegas**: fica retido até a reconciliação. Mídia excluída
   volta no passo 8, pelo diário.
5. **Subir só o banco, sem workers.** Aponte a aplicação restaurada para `<instancia-restaurada>`,
   com o ingress e os workers ainda parados e as credenciais de saída ainda bloqueadas.
6. **Suspender os efeitos (`bootstrap.restauracao.iniciar`).** Para **todas** as contas do banco,
   antes de qualquer worker. A lista de contas não vem de quem opera: sai do diretório restaurado,
   pela célula (`controle.conta`):

   ```python
   diretorio = Diretorio(engine_do_controle, celula=celula)
   restauracao.iniciar(engine, diretorio, relogio=agora_utc, limites=limites_do_despacho)
   ```

   A `celula` é a do arquivo de configuração do atendimento (`FIZZIT_ATENDIMENTO_CONFIG`), copiada
   dele: uma célula errada que tenha contas suspende as dela e volta sem erro.

   Falha numa conta não interrompe as outras: ela é tentada de novo no fim e, se continuar
   falhando, o erro sobe; corrija e repita. Diretório sem conta nenhuma é erro (banco ou célula
   errados).

   Cada conta ganha a trava de efeitos e todo item `pendente`, `em_voo` ou `desconhecida` passa a
   `desconhecida` com motivo `restauracao`; `aceita`, `falhou` e `bloqueada` ficam como
   estavam, e a `escalada` segue à espera de decisão, agora com o aviso de que pode ter saído. **Este passo é obrigatório depois de cada restore**, mesmo que `situacao` já mostre
   `em_curso=True`: o banco pode ter voltado para dentro de uma restauração anterior, com itens que
   saíram depois dela. Repetir é seguro, mas invalida o recibo do passo 8 (refaça-o) e marca também
   as respostas registradas durante a trava, que escalam se a leitura mostrar que não saíram.
   **Só passe ao próximo passo quando a chamada voltar sem erro**:
   conta que ficou de fora enviaria da outbox restaurada. O `servir` recusa subir com conta que o
   diretório não conhece; se for o caso, rode `preparar` e repita este passo. O despachante ainda
   percebe o banco que voltou no tempo e não envia (ADR-118), mas não em todo caso: não pule este
   passo (ver pendências).

   Conta que já tem trava de efeitos de **outro motivo** (um incidente, por exemplo) faz o início
   levantar `TravaDeOutroMotivo`, com a conta e o motivo, sem mudar nada: a restauração não herda
   nem troca essa trava. Quem tem o papel confirma que o motivo dela acabou, solta-a de forma
   explícita (`liberar_efeitos`) e repete o início; as contas já iniciadas seguem suspensas, e
   repetir é seguro. Depois da liberação final, não sobra trava nenhuma na conta.
7. **Reconciliar.** Suba o worker do despachante (e só ele) com as credenciais de **leitura** do
   provedor; a trava segura todo envio e a leitura segue. Acompanhe por conta:

   ```python
   restauracao.situacao(engine, conta)  # em_curso, a_reconciliar, escaladas
   ```

   `a_reconciliar` precisa chegar a zero. Leitura que acha o efeito fecha o item como `aceita`.
   Leitura que diz que nada saiu, ou prazo vencido sem resposta (o Chatwoot no modo transporte
   responde `INDETERMINADO` até o marcador da mensagem ser ensaiado com WhatsApp de teste), **escala com alerta**: uma
   pessoa decide caso a caso se o cliente ainda precisa da mensagem. Nunca reenviar em lote. Quem
   decide é o gerente da conta, depois da liberação, com `bootstrap.escalados` (ADR-131).
   Callbacks posteriores a `T_ponto` (status, pagamento) se recuperam consultando o provedor
   (ADR-50), não por cópia local.
8. **Reaplicar o diário de exclusões**, por conta:

   ```python
   recibo = restauracao.reaplicar_exclusoes(
       engine, conta, chave=chave_da_conta, diario=diario, aplicadores=aplicadores
   )
   ```

   Lê o diário externo do começo à cabeça e reaplica cada exclusão, em ordem, pelo módulo dono do
   dado (idempotente). Entrada que não abre, lacuna na sequência, diário fora do ar ou tipo sem
   aplicador **interrompem**: a conta fica suspensa (ADR-52). Corrija a causa e repita.

   No fim, o diário fica fechado para o banco antigo: se um processo dele ainda publicar uma
   exclusão, recebe `GeracaoEncerrada` e ela não entra. Uma exclusão recusada assim não foi feita no
   banco restaurado: refaça-a nele. Se é a própria reaplicação que levanta `GeracaoEncerrada`, outra
   pessoa repetiu o passo 6 e fechou o diário antes, ou o passo 6 não foi repetido depois de um
   restore: confira quem está no ritual e recomece do passo 6.
9. **Reespelhar o inbox (ADR-75), sem enviar nada ao cliente.** Compare as conversas do core com o
   Chatwoot restaurado, por janela de tempo, e corrija a divergência a partir do core (a fonte de
   verdade). O reespelhamento idempotente ainda não existe (pendência): até lá, a conferência é
   manual e a conta só é liberada depois dela.
10. **Liberar, conta a conta, por quem tem o papel.**

    ```python
    restauracao.liberar(engine, conta, recibo=recibo, marcas=marcas)
    ```

    `marcas` é o mesmo registro que o `servir` usa (`MarcasEmArquivo`, em `<cofre>.marcas/`): a
    liberação leva a marca do banco até a de fora. Registro ilegível faz a liberação falhar; apague
    o arquivo da conta e repita.

    Levanta, sem mudar nada, se a conta não está em restauração, se falta o recibo do diário desta
    conta e desta restauração ou se algum item ainda está desconhecido. Itens `escalada` não bloqueiam e voltam em
    `escaladas`: seguem para decisão humana, sem envio. Só então desbloqueie as credenciais de
    saída, reabra o ingress e suba os demais workers.
    **Desistir do restore e voltar à instância original** depois do passo 8: o diário já está fechado
    para ela, e toda exclusão recebe `GeracaoEncerrada`. Pare os workers e rode nela os passos 6, 7, 8
    e 10; só então ela volta a atender.
11. **Encerrar.** Registre `T_fim`, o RPO (último estado durável recuperado contra o ponto do
    incidente, incluindo bancos e diário externo) e o RTO (`T_incidente` até `T_fim`, com chaves,
    mídia, exclusões e reconciliação aplicáveis; subir o processo sozinho não encerra o relógio),
    separando timeout, falha e resultado desconhecido. Resultado anonimizado vai ao issue de
    sincronia; evidência real fica na instalação privada.

## Dependências e o que fazer se faltarem

| Dependência | Sem ela |
| --- | --- |
| Postgres gerenciado com PITR | Sem restore ao ponto: parar, não improvisar com cópia de arquivos |
| Cofre e chaves | Conta sem chave não é liberada; o dado dela continua ilegível |
| Armazenamento do diário | Conta não é liberada (ADR-52); nunca "liberar e reaplicar depois" |
| Provedor do canal (Meta, pelo Chatwoot) | Leitura `INDETERMINADO`; itens escalam no prazo e nada é reenviado |
| Chatwoot | Restore do banco inteiro; sem ele a conversa humana fica fora, e o core segue como verdade |
| Provedor de pagamento | Fora do ensaio da F0; no restore da F2, reconciliar pagamento antes de liberar |
| Armazenamento de mídia | Mídia indisponível com alternativa; nada apagado às cegas |

## Pendências conhecidas (nenhuma foi fechada por estimativa)

- **Medição**: RPO e RTO, ensaio de PITR e tempo de restauração do Postgres gerenciado; dependem da
  instância da ADR-101.
- **Passo 6 pulado**: o despachante percebe o banco que voltou no tempo pela marca guardada fora
  dele (ADR-118), não envia e alerta `marca_do_banco_divergente`; falta então rodar o passo 6.
  Não percebe quando nenhum envio foi admitido depois do ponto do restore: aí não há o que
  duplicar entre os marcados, mas um item pendente pode sair com o contexto antigo. Também não
  percebe restore para antes de envios feitos antes da ADR-118 (sem marca), nem registro perdido
  junto com banco sem marca.
- **Registro das marcas perdido com o banco são**: o envio para (`marca_do_banco_divergente`).
  Confirme que não houve restore e faça o ritual da conta (passos 6, 7, 8 e 10); a liberação
  recria o registro. O registro da marca de produção
  (fora do banco, como o cofre) ainda não existe: hoje é uma pasta local, só em desenvolvimento.
- **Passo 7**: não existe como subir só o despachante; `servir` sobe a rota, os turnos e o envio
  juntos. A trava segura o envio, mas os turnos registram respostas novas em `pendente`, que saem
  na liberação (ou escalam, se o passo 6 for repetido antes dela).
- **Janela entre o restore e o passo 6**: a defesa é a ordem (workers parados e credenciais de saída
  bloqueadas); a marca do banco (ADR-118) é a segunda barreira, com os limites acima.
- **Exclusão de conta inteira recusada até a issue #134**: o diário sela cada entrada com a chave da
  própria conta, e a exclusão da conta inteira apaga essa chave (ADR-11); depois disso a entrada não
  abre. Por isso `registrar_exclusao(tipo="conta")` levanta `ExclusaoDeContaInteiraRecusada` e nada
  chega ao diário. O registro de conta inteira precisa de um selo com chave de instalação, legível
  sem a chave da conta (ADR-60 pede só o id da conta); até lá, o cofre nunca volta no tempo e a
  conta sem chave não é liberada.
- **Diário corrompido de forma permanente**: a conta fica presa, sem caminho registrado para uma
  pessoa assumir o risco e liberá-la. Fim do diário apagado no armazenamento não é detectado; a
  defesa é a retenção imutável (ADR-65).
- **Adaptadores**: diário real em objetos de outra conta, cofre e worker do despachante no
  `bootstrap/`; publicação do diário pela outbox (ADR-60: a exclusão só é dada como concluída
  depois de publicada) fica com a tarefa de exclusão de conta (issue #134).
- **Reespelhamento do inbox** (ADR-75) e reconciliador de mídia ainda não existem.
- **Restore por conta no Chatwoot**: não existe e não deve ser assumido (ADR-96, condição 3);
  recorte de conta é Plataforma.
- Ensaio de pagamento (F2) e recorte de conta (Plataforma) ficam fora desta tarefa.
