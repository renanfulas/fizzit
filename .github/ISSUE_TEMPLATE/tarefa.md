---
name: Tarefa de agente
about: Uma tarefa de uma equipe numa fase
---

**Fase e número:** F? · C?.? / X?.?
**Equipe:** claude | codex
**Agente:** (ex.: dev-core, dev_conectores)

Ao abrir, selecione um rótulo de equipe (`equipe:claude` ou `equipe:codex`) e o rótulo da fase
(`fase:F0` a `fase:F6`). Acrescente `contrato`, `bloqueado` ou `seguranca` quando aplicável.

## Cenário a demonstrar

(Uma frase concreta: "uma planilha com linha inválida é descartada inteira e o catálogo anterior segue valendo".)

## Contratos usados

(ex.: Catalog v1. Se ainda não está em `main`, diga de qual issue de sincronia depende.)

## Aceite

- [ ] Teste do cenário e do caso de borda
- [ ] `pytest`, `ruff`, `mypy --strict`, lint de importação e `check_ownership.py` verdes
- [ ] Revisões exigidas (cruzada; segurança se tocar dinheiro, tenant, webhook ou dado pessoal)
- [ ] Bloco de passagem no PR

## Fora desta tarefa

(O que não deve ser feito aqui, para não invadir outra tarefa ou outra equipe.)
