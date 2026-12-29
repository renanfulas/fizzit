# core/agente

Camada 2 do core (ADR-78): um turno do modelo, só com leitura. Regras gerais em
[`core/AGENTS.md`](../AGENTS.md). Quem prepara e grava o turno é
[`core/conversas`](../conversas/README.md), "Copiloto"; quem abre as transações é o `bootstrap/`.

`Agente(provedor=, catalogo=, informacoes=, pack=).propor(regras, falas)` devolve um
`ResultadoDoAgente` e não levanta por falha do modelo, da consulta ou do pack. Chame sem transação
aberta, e use um `Agente` por processo: os disjuntores vivem nele.

## O turno

1. Manda ao modelo as instruções publicadas, sem mudança, as falas, as tools e o schema da proposta.
2. Executa as tools pedidas (`buscar_itens`, `listar_informacoes`) no escopo do turno. Erro de tool
   volta ao modelo como resultado.
3. Confere a proposta contra o manifesto do pack e lê do catálogo e das informações o que ela cita.
4. O pack escreve a resposta com esses dados. O modelo não vê preço nem texto aprovado.

## Saídas

| `saida` | Quando |
| --- | --- |
| `sugestao` | Há resposta do pack para o atendente revisar |
| `sem_llm` | Modelo desligado ou sem verba, disjuntor aberto, prazo vencido, provedor fora, credencial ou pedido recusado |
| `pessoa` | Recusa, saída inválida, teto de chamadas, proposta inválida, id que a loja não tem, consulta ou pack com defeito, ou encaminhamento |

O modo sem LLM por botões é da C2.7. Até lá, `sem_llm` quer dizer turno sem sugestão, com alerta.

## Limites

- **Prazo:** o da configuração vale para o turno inteiro, somadas as chamadas. O provedor que passa
  dele é abandonado numa thread, e nenhuma tool começa depois dele.
- **Tools:** `maximo_de_chamadas` da configuração, no turno inteiro.
- **Disjuntor:** três falhas seguidas do provedor, de uma tool ou do pack param as chamadas por 30 s
  (`LimitesDoAgente`). Valores ainda sem medição (ADR-70). Vale para turnos simultâneos: os que já
  estavam no provedor terminam, e depois da pausa um só ensaia a volta (ADR-134).
- **Gasto da conta:** `modelo_ligado` diz se pode chamar. O consumo por conta ainda não é somado por
  ninguém (ADR-15); o do turno sai em `uso`, sem os tokens da chamada que falhou.
- **Áudio (ADR-138):** antes de baixar um, o `bootstrap/` pergunta `pode_gastar()`, e
  `limite_em_segundos` traz o tempo que o áudio deixou.
- **O texto do pack não é conferido.** `conferir_resposta` só olha os ids: uma pessoa revisa antes
  de enviar.

## Testes

`python -m pytest core/agente evals/core/test_copiloto.py -q`, sem banco.
