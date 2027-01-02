# core/midia

Camada 6 do core (ADR-78): o áudio do cliente em texto (C1.8, ADR-138). Regras gerais em
[`core/AGENTS.md`](../AGENTS.md).

`transcrever(baixador, transcritor, conversa, midias, prazo_em_segundos=...)` usa as duas portas de
[`contracts/transcricao.py`](../../contracts/transcricao.py), que o `bootstrap/` injeta. Chame sem
transação aberta. Não tem tabela, não guarda arquivo nem texto, não repete e nunca levanta.

| Saída | Quando |
| --- | --- |
| Uma `FalaDoCliente` por anexo, na ordem, com `transcrita=True` | Todos viraram texto |
| `SemTexto(motivo, codigo, precisa_do_operador)` | Um anexo não é áudio, uma porta falhou, o prazo venceu, os áudios somam mais de 2 MiB (uns 15 minutos de voz do WhatsApp) ou um texto não cabe numa fala (10.000 caracteres) |

- **Tudo ou nada.** Um anexo sem texto deixa o turno sem texto: sugerir sem dizer o que faltou
  enganaria o atendente.
- **Baixa tudo antes de transcrever.** Imagem no meio dos áudios não paga transcrição. Por isso os
  áudios do turno ficam juntos em memória, com teto.
- **Cartão.** O texto passa por `redigir_cartoes` antes de sair daqui (ADR-95), e uma segunda busca
  acha o número ditado dígito a dígito ("4, 1, 1, 1"). O que pode ficar entre os algarismos é
  `SEPARADOR_DE_DITADO`: pontuação, espaço, `º`, `ª` e "e", "é" ou "x" sozinhos. O cartão dividido
  em áudios ou mensagens é achado em `core/conversas`, que vê o turno inteiro e usa a mesma
  definição. Com outro número antes do cartão, a busca pode deixar o fim dele no texto: quem protege
  o modelo é o marcador, que para o turno inteiro. O texto redigido sozinho não é garantia.
- **Prazo.** Cobre todos os anexos. A porta recebe o que resta; quem a abandona se ela passar dele é
  o `bootstrap/`.
- **`precisa_do_operador`:** credencial ou pedido recusado pelo provedor, ou canal que recusou a
  leitura. Esperar não resolve. Áudio que o provedor diz não conseguir ler (`arquivo_invalido`)
  chama só o atendente.
- **Log.** `str(SemTexto)` só tem motivo e código fechados. O conteúdo não vai a log, erro, `repr`
  nem trace.

**Passa sem ser visto:** número de cartão que o provedor escreva por extenso ("quatro um um um") ou
com palavra entre os algarismos. A lista completa dos limites e as taxas de falso positivo estão em
[`core/conversas`](../conversas/README.md), "Cartão falado".

## Testes

`python -m pytest core/midia evals/core/test_audio_do_cliente.py -q`, sem banco. O turno inteiro está
em `bootstrap/tests/test_audio_no_atendimento.py`, com banco.
