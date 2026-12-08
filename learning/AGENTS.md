# learning/ — dono: equipe Codex (`dev_aprendizado`)

Eventos, experimentos, bandit e modelos de recompra.

Subpacotes Python, inclusive `tests/`, têm `__init__.py` para participar do grafo de importação.

- Cada evento tem id derivado da origem (mensagem, operação): retry não conta em dobro.
- Eventos nunca carregam telefone, nome, endereço ou dado de saúde; só o identificador interno do
  contato.
- Atribuição de variante determinística por `hash(contato, experimento)`; toda jornada de marketing
  tem holdout.
- Bandit Beta-Bernoulli: recompensa 0 ou 1; a escolha multiplica a taxa sorteada pela margem.
  Só variantes do `decision_points.yaml` do pack.
- Modelos de recompra (PyMC-Marketing) rodam em job semanal e só vão para produção com backtest
  registrado.
- A F5 depende do gate de dados, não da semana no calendário (ADR-70): eventos elegíveis e exposições
  deduplicados, variante/controle, margem, resultado e janela de atribuição. Definir suficiência e
  validação por hipótese antes de treinar: upsell precisa de exposições/conversões; recompra também
  precisa de ciclos observáveis e backtest. Sem evidência do método, manter controle e ofertas fixas.
- Desde o primeiro fluxo comercial, preservar nas fontes autorizadas os fatos, ids e horários
  necessários à medição, sem antecipar modelos ou misturar eventos de aprendizado com cobrança.
  Resultado técnico e custo por pedido incluem o trabalho de implantação, suporte e intervenção.
- Agregados entre tenants (prioris do pack) usam papel de banco separado e nunca leem linha de
  contato de outro tenant.
- Fora do caminho crítico (ADR-05): bandit e modelos rodam em jobs que atualizam a tabela de
  decisão; o kernel só lê essa tabela, com tempo-limite, e usa a variante de controle sem resposta.
  ML nunca altera rascunho, preço ou pedido.
- Eventos têm deduplicação por conta e origem fora do histórico temporal (ADR-49). Quando volume e retenção
  justificarem partição mensal de `events`, a chave única inclui a coluna de partição; isso sozinho
  não deduplica a mesma origem entre meses. Retenção segue tenant e classe, com exclusão em lotes;
  remover partição só quando todas as linhas puderem expirar e não houver retenção obrigatória.
- Evento só carrega campos cuja classe de dado permite aprendizado (ADR-37).
- Eventos de aprendizado não servem para cobrança: o que é cobrável vem do registro de uso do core
  (ADR-15).
- Tabelas só no schema `learning`, com `tenant_id` e RLS.
