# contracts/ — dono: equipe Claude (`arquiteto-contratos`)

Aqui ficam os acordos entre o core e o que se pluga nele. A equipe Codex lê, testa contra e pede
mudanças; não edita.

- Cada contrato é um `Protocol` ou modelo Pydantic com versão no docstring (`v1`), um exemplo em
  `contracts/examples/` e um fake em `contracts/fakes/`.
- Só biblioteca padrão e `pydantic`. Nada de banco, rede, modelo ou import de outra pasta do repo.
- Valores em centavos (`int`), datas `datetime` com fuso, ids como `str` opacas.
- Toda mudança entra em PR separado, com nota no `CHANGELOG.md` desta pasta e a lista de
  consumidores afetados. Mudança que quebra consumidor cria `v2` ao lado de `v1`.
- Os fakes são a referência de comportamento: os testes de contrato da equipe Codex rodam contra
  eles e contra a implementação real.
- Portas de consulta e comando têm contratos separados (ADR-88): a tool recebe só leitura, com
  entradas/saídas tipadas e escopo dado pelo servidor. Protocol de consulta não expõe sessão,
  conexão, commit ou método com efeito. O bootstrap liga os adaptadores concretos.
- Comandos autenticados declaram ação, conta, escopo, pedido, revisão, versão esperada e validade
  da referência (ADR-90, ADR-91). Resultado idempotente distingue recibo histórico de estado atual;
  repetição não se torna nova autorização. Os contratos concretos entram na fase correspondente.
