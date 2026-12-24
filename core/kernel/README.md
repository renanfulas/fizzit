# core/kernel

Camada 3 do core (ADR-78). Por enquanto só tem o registro de decisão do copiloto (ADR-34); rascunho,
confirmação e aceite entram na F2. Regras gerais em [`core/AGENTS.md`](../AGENTS.md).

## Registro de decisão (`core.kernel.api`)

| Função | O que faz |
| --- | --- |
| `registrar_decisao(tx, chave, *, turno, conversa, escopo, configuracao_versao, decisao, agora)` | Grava o turno; `False` se já estava gravado igual |
| `ler_decisao(tx, chave, turno, *, agora)` | Abre o registro; `None` se não há ou venceu |
| `apagar_decisoes_vencidas(tx, *, agora, lote)` | Apaga um lote de vencidas da conta |

`DecisaoDoCopiloto` guarda o que o modelo recebeu, as chamadas de tool, a proposta ou a falha e a
resposta do pack.

- **Cifrado.** O conteúdo inteiro é `bytea` cifrado com a chave da conta, preso ao turno. Em claro
  ficam só ids, a versão da configuração e as datas.
- **Retenção.** O prazo é `retencao_da_decisao_em_dias` da versão publicada que valeu no turno, sem
  valor padrão, e fica fixado no registro. Vencido não se lê, mesmo antes de ser apagado.
- **Só com configuração publicada.** Versão que não existe no escopo é recusada, também por chave
  estrangeira. Modelo, prompt, pack e política saem dela, por `core.configuracao.api.obter`.
- **Um por turno, imutável.** Repetir com outro conteúdo levanta `DecisaoDivergente`.
- **Cartão.** O que o modelo e o pack escreveram passa por `redigir_cartoes` antes de gravar
  (ADR-95). As falas já chegam redigidas, pelo contrato.
- Autorizar quem lê é de quem chama.

**O que falta:** o agendador que chama `apagar_decisoes_vencidas` em cada conta, no `bootstrap/`. Sem
ele o registro vencido não se lê, mas continua gravado: não ligue o copiloto com dado real antes. A
exclusão a pedido do cliente (ADR-39) também precisará alcançar esta tabela.

## Testes

`python -m pytest core/kernel -q`, com Postgres.
