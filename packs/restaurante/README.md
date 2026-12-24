# Pack restaurante

Transforma a proposta do modelo em texto para o atendente revisar. Implementa `Pack` v1
([`contracts/pack.py`](../../contracts/pack.py)) e só depende de `contracts/`. Não consulta nada, não
tem regra por conta e não cria pedido, cobrança nem jornada.

O entry point `restaurante`, no grupo `fizzit.packs`, aponta para `PackRestaurante`, que se cria sem
argumento. Depois de atualizar o repositório, reinstale (`pip install -e .`) para o entry point
aparecer. Nada em `bootstrap/` usa o pack ainda (C1.7).

| Arquivo | O que tem |
| --- | --- |
| `manifesto.py` | Versão, intenções, capacidades e as instruções que vão ao modelo |
| `pack.py` | `PackRestaurante.avaliar`: as regras e o texto |
| `CHANGELOG.md` | Mudanças por versão; a do manifesto precisa estar lá |

O manifesto e as instruções são código, e não `pack.yaml` e `prompts/`, porque o pack não lê arquivo.
Rascunho, ações e o payload próprio entram com o pedido (X2.3); até lá `versao_do_payload` é 1 e
nenhum dado é gravado.

## O que ele responde

Vale a primeira linha que se aplica, para a mensagem inteira:

| Situação | Resposta |
| --- | --- |
| O modelo pediu uma pessoa | `Encaminhamento` com o mesmo motivo |
| Assunto sem texto aprovado, ou nenhum assunto | `Encaminhamento` (`sem_informacao`) |
| Vários candidatos e só um existe na loja | `Encaminhamento` (`fora_do_alcance`): o que sumiu podia ser o certo |
| Vários candidatos existem na loja | `PedidoDeEscolha` com todos, inclusive os esgotados, marcados |
| Texto maior que o limite do contrato | `Encaminhamento` (`fora_do_alcance`) |
| O resto | `Sugestao`: preço, "esgotado agora", texto aprovado sem mudança e o que não foi localizado |

- **Escolha:** pergunta uma ambiguidade por vez. Se a mensagem tinha mais coisa, o texto avisa que o
  resto ainda não foi respondido.
- **Quantidade:** aparece como o cliente disse, com o preço da unidade. Total é do pedido (ADR-09).
- **Item não localizado:** o texto nunca mostra o id nem diz que ele existe em outra loja.

## Limites

- Alergia, desconto e reclamação dependem de o modelo pedir uma pessoa: o pack não vê a mensagem do
  cliente. O mesmo vale para o modelo propor um tamanho só quando o cliente não disse qual. As
  instruções cobrem os dois casos, e quem mede é o gate com modelo (E1.1).
- Pergunta de ingrediente vai a uma pessoa. A descrição do item nunca aparece no texto, porque pode
  omitir um alérgeno.
- Saudação sozinha não tem intenção própria e vai a uma pessoa.
- Duas opções com nome, variação e preço iguais saem iguais na pergunta; corrija os nomes no catálogo.

## Testes

```sh
python -m pytest packs/restaurante evals/packs -q
```

`tests/` roda os casos do contrato (`casos_do_pack`) e as regras deste pack.
[`evals/packs/restaurante/`](../../evals/packs/restaurante/test_restaurante.py) leva falas fictícias,
com a proposta gravada, até a resposta, e confere que um pack que inventa preço ou cita id de fora é
reprovado. Nenhum teste chama um modelo.
