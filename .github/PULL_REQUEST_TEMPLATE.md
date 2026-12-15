<!-- O título do PR cita o ID da tarefa, ex.: "Cria o schema com RLS (C0.4a)". PR de
integração lista todos os IDs. Sem tarefa: "(sem-tarefa)" no título ou o rótulo `sem-tarefa`. -->

## Passagem

```text
Fase e tarefa:
Branch e commit:
Arquivos:
Cenário demonstrado:
Comandos e resultado:
Contratos usados:
Docs:
Pendências:
Precisa da outra equipe:
Ajuste de prompt sugerido:
```

## Checklist

- [ ] O título cita o ID da tarefa, ou traz `(sem-tarefa)` (`check_pr_titulo.py` verde)
- [ ] Só toca pastas da minha equipe (`check_ownership.py` verde) ou tem o rótulo `excecao-dono` autorizado
- [ ] Testes do cenário e do caso de borda
- [ ] Docs atualizados no mesmo PR (`docs/MAPA.md` e guia de arquitetura regenerados, docs da pasta, changelog, decisões) ou rótulo `sem-impacto-em-docs` com justificativa abaixo
- [ ] `pytest` verde, incluindo os testes de estrutura e de docs
- [ ] Nenhum dos seis critérios de bloqueio do `AGENTS.md`
- [ ] Toca dinheiro, tenant, webhook ou dado pessoal? Rótulo `seguranca` e revisão do `revisor-seguranca`

## Revisões

- Revisão cruzada (outra equipe): pendente
- Revisão de segurança (se aplicável): pendente
- Aprovação humana para merge: pendente
