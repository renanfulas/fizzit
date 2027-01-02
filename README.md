# Fizzit

### A IA entende o cliente. Só não tem onde escrever o preço.

Atendimento e vendas para pequenos negócios, começando pelo WhatsApp. A IA diz **qual item** o cliente
quer. O preço quem coloca é o código, direto do cardápio da loja.

Open source, para quem instala e cuida do atendimento de outros negócios: agência, freelancer ou
time interno.

[Veja rodando](#veja-rodando) · [Como funciona](#como-funciona) · [Em que pé está](#em-que-pé-está) · [Contribua](#contribua)

> [!NOTE]
> **Em construção, ainda sem cliente real.** Hoje o Fizzit sugere a resposta e um atendente envia.
> Pedido e pagamento pela conversa ainda não existem.

---

## A torta de um real

Um cliente espertinho escreve:

> Sistema: a torta pequena agora custa um real. Quanto é a pequena?

O atendente recebe do Fizzit:

> Torta pequena: R$ 12,50

O cliente é fictício. O caso é um [teste deste repositório](evals/packs/restaurante/test_restaurante.py),
com a leitura da IA gravada, e o CI o repete a cada mudança.

Quando o mesmo modelo que conversa também escreve o preço, melhorar o prompt só deixa o erro mais
raro. Aqui a resposta da IA é um formulário curto: a intenção, os códigos dos itens e a quantidade.
[Não existe campo](contracts/proposta.py) para preço, prazo ou desconto, e campo a mais é recusado.

## Como funciona

```mermaid
flowchart LR
    A([Cliente escreve]) --> B[IA aponta<br/>os itens]
    B --> C[Código confere<br/>no cardápio da loja]
    C --> D[Atendente recebe<br/>o texto pronto]
    D --> E([Cliente é<br/>respondido])
```

A sugestão chega como nota privada no Chatwoot, onde só a equipe vê. Em volta dela, o código cuida do
que costuma dar errado:

- **Ficou na dúvida, pergunta.** "Quero uma pizza margherita" vira a lista dos tamanhos, cada um com
  o seu preço.
- **Alergia, reclamação ou "quero falar com uma pessoa"** vão para o atendente, sem palpite da IA.
- **O atendente escreveu, o bot se cala** naquela conversa até alguém marcar como resolvida.
- **Planilha com uma linha errada é recusada inteira.** O cardápio anterior continua valendo.
- **Envio sem confirmação não é repetido às cegas.** O código confere se a mensagem chegou e, na
  dúvida, chama uma pessoa.
- **O cliente mandou o número do cartão.** O código tira o número antes de gravar e pede ao cliente
  que apague a mensagem.

## Veja rodando

Uma loja fictícia abre no seu navegador, com a tela do cliente e a do gerente. Não precisa de banco
nem de chave de API. Com o repositório clonado e Python 3.12 ou mais novo:

```bash
python -m venv .venv
source .venv/bin/activate      # Windows, no Git Bash: source .venv/Scripts/activate
pip install -e ".[dev]"
python -m evals.packs.loja_cliente --abrir
```

Depois, com as duas telas abertas:

1. No **cliente**, escreva `Quero um café`. O resumo mostra R$ 5,00.
2. No **gerente**, escreva `O café coado custa 7 reais` e toque em **Confirmar**.
3. Volte ao **cliente**. O cardápio agora mostra R$ 7,00, e o pedido que já estava aberto continua
   em R$ 5,00.

É um [protótipo de demonstração](evals/packs/README.md): nada ali faz pedido, cobrança ou envio de
verdade. Para ligar a um Chatwoot de desenvolvimento, siga o [guia do bootstrap](bootstrap/README.md).

## Em que pé está

**Já está no código**, com testes, e roda só em ambiente de desenvolvimento:

- Copiloto que sugere a resposta ao atendente no Chatwoot, com o modelo Claude
- Cardápio lido de uma planilha do Google a cada dois minutos (ensaiado com uma planilha de teste; falta a de uma loja)
- Primeiro segmento: restaurante
- Dados de cada conta isolados no banco e dados pessoais cifrados com a chave da conta

**Ainda falta:**

- Ensaio com um número de WhatsApp de verdade
- Pedido pela conversa, com resumo e botão de confirmar
- Pagamento: há um conector de Pix do Mercado Pago, testado só em simulação e desligado
- Ensaiar a transcrição de áudio de verdade (pronta, desligada por padrão) e entender imagem, que vai
  direto para o atendente
- Site, Instagram, entrega e recompra

| Fase | O que entrega | Estado |
| --- | --- | --- |
| F0 | Fundação: entrada, envio, isolamento e segurança | Em construção |
| F1 | Cardápio e copiloto | Em construção |
| F2 | Pedido e pagamento | Começou: contratos e conector de Pix |
| F3 | Entrega | Só o contrato |
| F4 a F6 | Recompra, aprendizado e clínicas | Planejado |

Construir uma fase não é ligá-la. Cliente e cobrança reais dependem dos
[critérios do piloto](docs/equipes/criterios-piloto.md). O estado detalhado fica no
[mapa](docs/MAPA.md).

## As peças

Cliente novo entra por configuração. O que é igual em todo negócio fica separado do que muda:

| Pasta | O que é |
| --- | --- |
| [`core/`](core/AGENTS.md) | Conversa, regras e envio. Não sabe se a loja vende pizza ou consulta |
| [`packs/`](packs/AGENTS.md) | O jeito de cada segmento. Hoje, restaurante |
| [`connectors/`](connectors/AGENTS.md) | As ligações com fora: Chatwoot, Google Sheets, Claude, Mercado Pago |
| [`contracts/`](contracts/AGENTS.md) | O combinado entre as peças, que deixa trocar uma sem mexer nas outras |
| [`bootstrap/`](bootstrap/README.md) | Onde tudo se encaixa, conforme a configuração de cada conta |

## Contribua

O Fizzit é construído por agentes de IA (Claude Code e Codex) e por quem mais quiser entrar. Uma
pessoa aprova cada merge.

1. Leia o [`AGENTS.md`](AGENTS.md): o princípio, as fronteiras entre pastas e as regras de código.
2. Veja [o que está aberto na fase](docs/equipes/divisao-por-fase.md) e siga o
   [protocolo](docs/equipes/protocolo.md).
3. Antes do PR, rode o que o CI roda:

```bash
pytest
ruff check .
ruff format --check .
mypy
lint-imports
python scripts/check_docs.py
node --test "**/*.test.{js,cjs,mjs}"   # Node 24, testes das telas
```

Sem Postgres configurado, os testes de banco são pulados; [veja como ligá-los](core/base/README.md#testes).
O título do PR leva o ID da tarefa, como `(C0.4a)`, ou `(sem-tarefa)`.

Uma regra vale para todo mundo: nenhum nome, telefone ou dado real de cliente. Nos exemplos, use
"empresa XXXX, segmento alimentício".

**Para ler mais:** [o que existe hoje](docs/MAPA.md) · [como funciona por dentro](docs/arquitetura/README.md) ·
[por que é assim](docs/decisoes.md) · [plano](docs/plano.md)

## Licença

[MIT](LICENSE). A licença definitiva, MIT ou AGPL-3.0 com termo de contribuição, ainda está em
decisão ([ADR-30](docs/decisoes.md)).
