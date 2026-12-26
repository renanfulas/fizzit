"""Aceite da C0.6: ingress durável (ADR-02, ADR-55, ADR-71, ADR-89, ADR-95, ADR-96).

Escrito antes do código (risco alto): estes testes falham até `core.entrada.api` oferecer o que
segue. Os testes fazem o papel do `bootstrap/`: só eles abrem transação, por
`core.base.api.transacao` (ADR-82), e a `api` recebe a conexão da etapa. A montagem e a rota HTTP
de mentira estão em `apoio_ingress.py`; as fixtures, em `conftest.py`.

Contrato esperado de `core.entrada.api` (acrescenta à C0.4c; vale para `test_isolamento.py` e é
consumido por `core/conversas/tests/test_worker.py`)
-------------------------------------------------------------------------------------------------

Interpretação do corpo (porta injetada pelo `bootstrap/`, implementada pelo conector):

- `MensagemRecebida(conversa: str, remetente: str, id_mensagem: str, texto: str | None,
  midias: tuple[str, ...] = ())`, imutável, `repr` sem nenhum campo. `conversa` é o id da conversa
  no provedor (por exemplo a conversa do Chatwoot); `remetente` é o id do contato no canal
  (`wa_id`, telefone), dado pessoal; `id_mensagem` é o id da mensagem no canal de origem (o WAMID
  da Meta, que embute o telefone, ADR-97); `texto` é o texto livre do cliente; `midias` são os ids
  de mídia a capturar.
- `InterpretadorDeEvento` (`Protocol`): `interpretar(origem: OrigemAutenticada, corpo: bytes) ->
  MensagemRecebida | None`. `None` é evento sem mensagem do cliente (status, por exemplo): a
  deduplicação vale e nenhum envelope nasce. A porta e a mensagem foram publicadas no contrato
  `contracts.interpretacao` (v1, PR #76), com `MensagemInvalida` sem eco e `blindar`;
  `core.entrada.api` as reexporta, e o core aplica `blindar` ao interpretador recebido.

Envelope (o `entregar` da C0.4c):

- `Envelopes(*, chaves: Callable[[str], ChaveDaConta], interpretador: InterpretadorDeEvento)`,
  sem conexão, engine nem trava guardadas entre chamadas.
- `Envelopes.entregar(tx, evento: EventoAdmitido) -> timedelta` (a duração da interpretação, A4
  do #69), chamado pela `Entrada` na transação
  da conta da rota. Levanta `ContaDaTransacaoDivergente` se a conta da transação não é
  `evento.rota.tenant_id` e chama `exigir_chave_da_transacao` antes de tocar nas tabelas (chave de
  outra conta: `ChaveDeOutraConta`). Grava, na transação recebida, sem abrir, confirmar nem desfazer
  outra (ADR-82), sem rede nem download (ADR-55, ADR-89):
  - o envelope em `core.entrada_envelope`, pendente de turno, com a conversa (`RefConversa`), o
    `recebido_em` e o `atrasado` do evento;
  - `texto` passado por `contracts.privacidade.redigir_cartoes` antes de gravar (ADR-95);
    `conversa`, `remetente`, `id_mensagem` e `midias` **nunca** passam por ela e voltam exatamente
    como chegaram (redigir o `from` perderia o cliente sem alerta, critério 6);
  - texto e remetente só cifrados com a chave da conta (ou, para busca por igualdade, índice cego);
    nenhum deles em claro em tabela, log, trace ou alerta; o WAMID nunca em log nem trace;
  - uma tarefa de captura por mídia, na mesma transação do envelope (ADR-55).
- `RefConversa(canal: CanalRef, conversa: str)`, imutável, comparável e com `hash` por valor.
- `Envelope`: `id: UUID`, `conversa: RefConversa`, `remetente: str`, `id_mensagem: str`,
  `texto: str | None` (já redigido), `midias: tuple[str, ...]`, `recebido_em: datetime` (UTC),
  `atrasado: bool`; `repr` sem remetente, texto nem `id_mensagem`.
- `conversas_pendentes(tx, *, limite: int) -> list[RefConversa]`: conversas da conta da transação
  com envelope pendente, sem repetição, pela ordem do envelope pendente mais antigo.
- `envelopes_pendentes(tx, chave, conversa: RefConversa, *, limite: int) -> list[Envelope]`: os
  pendentes da conversa, na ordem de admissão (decifrados).
- `ler_envelope(tx, chave, envelope_id: UUID) -> Envelope | None` (`None` se não é da conta).
- `marcar_consumidos(tx, envelope_ids: Sequence[UUID]) -> int`: tira da fila os envelopes que um
  turno consumiu; idempotente; devolve quantos mudaram; id de outra conta não muda nada.
- `capturas_pendentes(tx) -> list[CapturaPendente]`, com `envelope_id: UUID` e `midia: str`.

Resposta ao provedor (ADR-71):

- `codigo_http(resultado: ResultadoDaEntrada) -> int`: `Admitida`, `Duplicada` e `EmQuarentena`
  dão 200; `Recusada` nunca dá 200: `tamanho` 413, `invalida` 400, `nao_autenticada` 401,
  `taxa_origem` e `backlog_origem` 429, `taxa_celula` e `backlog_celula` 503. **Decisão destes
  testes** (a ADR-71 diz "429, 503 ou 413 conforme o caso"): excesso da origem é 429, que pede
  nova tentativa à origem; excesso da célula é 503, sobrecarga do serviço.

Fluxo que os testes fazem como `bootstrap/` (`apoio_ingress.receber`): `preparar(req)` sem
transação; `Recusada` devolve `codigo_http` sem abrir transação; senão `gravar` numa transação
curta da conta do `Preparado` e só depois do commit devolve `codigo_http(resultado)`. A `api` não
confirma nada: até o commit, nada do envelope nem da deduplicação é visível de fora; se o commit
falhar, a repetição do provedor é admitida de novo, não deduplicada.

Banco (`migrations/core/`, prefixo `entrada_`, RLS forçada pela política padrão, `tenant_id`
primeiro na chave, classe em cada coluna): `core.entrada_envelope` e a tabela da tarefa de
captura (nome livre com o prefixo).

Fora destes testes, com a decisão para o `dev-core`: o download da mídia (captura prioritária,
ADR-55) é etapa posterior, sem transação aberta, e não faz parte do ACK.
"""

from __future__ import annotations

import base64
import logging
import threading
from collections.abc import Callable
from typing import Any, get_args

import pytest
from sqlalchemy import Engine

from contracts.privacidade import contem_cartao, redigir_cartoes
from core.entrada.api import Admitida, Duplicada, MotivoDeRecusa, Recusada
from core.entrada.tests.apoio_ingress import (
    CANAL_A,
    NS_A,
    SEGREDOS,
    A,
    Falha,
    Vigia,
    api,
    cartao_de_teste,
    contar,
    corpo,
    linhas,
    montar,
    pendentes,
    receber,
    remetente_com_forma_de_cartao,
    requisicao,
    wamid_sintetico,
)

pytestmark = pytest.mark.banco


def test_200_so_depois_do_commit_do_envelope(
    banco_ingress: Engine, engine_admin: Engine, chaves: dict[str, Any]
) -> None:
    from core.base.api import transacao

    entrada = api()
    ingress = montar(chaves)
    req = requisicao("evento-0001", corpo(texto="Cliente Teste: quero um pedido"))

    # O commit falha depois do `gravar`: o ACK ainda não saiu e nada fica.
    preparado = ingress.entrada.preparar(req)
    assert not isinstance(preparado, Recusada)
    with pytest.raises(Falha), transacao(banco_ingress, preparado.conta) as tx:
        resultado = ingress.entrada.gravar(tx, preparado)
        assert isinstance(resultado, Admitida)
        assert entrada.codigo_http(resultado) == 200
        # Dentro da transação o envelope existe; de fora, nada foi confirmado pela `api`.
        assert len(entrada.conversas_pendentes(tx, limite=10)) == 1
        assert contar(engine_admin, "entrada_envelope") == 0, "a api confirmou o envelope"
        assert contar(engine_admin, "entrada_evento") == 0, "a api confirmou a deduplicação"
        raise Falha
    assert contar(engine_admin, "entrada_envelope") == 0
    assert contar(engine_admin, "entrada_evento") == 0
    assert pendentes(banco_ingress, chaves, A) == []

    # O provedor repete (não recebeu 200): o evento é admitido, não deduplicado.
    resposta = receber(banco_ingress, ingress, req)
    assert isinstance(resposta.resultado, Admitida)
    assert resposta.status == 200
    assert contar(engine_admin, "entrada_envelope") == 1
    [envelope] = pendentes(banco_ingress, chaves, A)
    assert envelope.texto == "Cliente Teste: quero um pedido"
    assert envelope.conversa == entrada.RefConversa(canal=CANAL_A, conversa="conversa-0001")

    # Repetir depois do commit dá 200 sem envelope novo.
    de_novo = receber(banco_ingress, ingress, req)
    assert isinstance(de_novo.resultado, Duplicada)
    assert de_novo.status == 200
    assert contar(engine_admin, "entrada_envelope") == 1


def test_evento_nao_autenticado_recusado_sem_gravar(
    banco_ingress: Engine, engine_admin: Engine, chaves: dict[str, Any]
) -> None:
    ingress = montar(chaves)
    falsa = b"segredo-" + b"que-nao-confere"
    respostas = [
        receber(banco_ingress, ingress, requisicao("evento-0001", corpo(), credencial=falsa)),
        receber(banco_ingress, ingress, requisicao("evento-0002", corpo(), credencial=b"")),
        # Namespace sem segredo configurado: também não autentica.
        receber(
            banco_ingress,
            ingress,
            requisicao(
                "evento-0003",
                corpo(),
                namespace="chatwoot:instalacao-zzzz",
                credencial=SEGREDOS[NS_A],
            ),
        ),
    ]
    for resposta in respostas:
        assert resposta.resultado == Recusada("nao_autenticada")
        assert resposta.status == 401
    assert ingress.interpretador.chamadas == 0, "corpo não autenticado foi interpretado"
    assert ingress.diretorio.consultas == 0, "a rota foi consultada antes de autenticar"
    assert linhas(engine_admin, "entrada_") == [], "evento não autenticado deixou rastro"
    assert pendentes(banco_ingress, chaves, A) == []


def test_excesso_de_tamanho_ou_taxa_antes_do_tenant_recebe_erro_sem_200(
    banco_ingress: Engine, engine_admin: Engine, chaves: dict[str, Any]
) -> None:
    entrada = api()
    ingress = montar(chaves, tamanho_maximo=512, taxa_por_origem=2)

    # Tamanho: recusado antes de autenticar e de consultar a rota.
    grande = corpo(texto="Cliente Teste " + "x" * 600)
    resposta = receber(banco_ingress, ingress, requisicao("evento-grande", grande))
    assert resposta.resultado == Recusada("tamanho")
    assert resposta.status == 413
    assert ingress.autenticador.chamadas == 0
    assert ingress.diretorio.consultas == 0

    # Taxa da origem: duas passam, a terceira é recusada antes da rota, sem gravar nada.
    for numero in (1, 2):
        ok = receber(
            banco_ingress,
            ingress,
            requisicao(f"evento-000{numero}", corpo(id_mensagem=wamid_sintetico(f"taxa-{numero}"))),
        )
        assert ok.status == 200
    consultas = ingress.diretorio.consultas
    excesso = receber(
        banco_ingress,
        ingress,
        requisicao("evento-0003", corpo(id_mensagem=wamid_sintetico("taxa-3"))),
    )
    assert excesso.resultado == Recusada("taxa_origem")
    assert excesso.status == 429
    assert ingress.diretorio.consultas == consultas, "a rota foi consultada no excesso"
    assert contar(engine_admin, "entrada_envelope") == 2
    assert contar(engine_admin, "entrada_evento") == 2
    assert ingress.interpretador.chamadas == 2

    # Nenhuma recusa vira 200, qualquer que seja o motivo.
    codigos = {motivo: entrada.codigo_http(Recusada(motivo)) for motivo in get_args(MotivoDeRecusa)}
    assert codigos == {
        "tamanho": 413,
        "invalida": 400,
        "nao_autenticada": 401,
        "taxa_origem": 429,
        "taxa_celula": 503,
        "backlog_origem": 429,
        "backlog_celula": 503,
        # Mensagem venenosa (A1 do #69): recusa sem 200, a repetição conta contra a origem.
        "interpretacao": 422,
        # ADR-100: a cópia da mensagem venenosa não persistiu na quarentena da conta.
        "taxa_namespace": 429,
        "taxa_conta": 429,
        "backlog_namespace": 429,
        "backlog_conta": 503,
        "quarentena_indisponivel": 503,
    }


def test_repeticao_da_origem_nao_duplica_envelope_nem_turno(
    banco_ingress: Engine,
    engine_admin: Engine,
    chaves: dict[str, Any],
    novo_engine: Callable[[], Engine],
) -> None:
    from core.base.api import transacao

    entrada = api()
    ingress = montar(chaves)
    req = requisicao("evento-0001", corpo())

    resultados = [receber(banco_ingress, ingress, req).resultado for _ in range(3)]
    assert [type(r) for r in resultados] == [Admitida, Duplicada, Duplicada]
    assert ingress.interpretador.chamadas == 1
    assert contar(engine_admin, "entrada_envelope") == 1
    [envelope] = pendentes(banco_ingress, chaves, A)

    # Duas repetições simultâneas de um evento novo: um envelope, uma admissão.
    simultaneo = requisicao("evento-0002", corpo(id_mensagem=wamid_sintetico("simultaneo-1")))
    barreira = threading.Barrier(2)
    vistos: list[Any] = []
    erros: list[BaseException] = []

    def repetir() -> None:
        engine = novo_engine()
        try:
            barreira.wait(timeout=10)
            vistos.append(receber(engine, ingress, simultaneo).resultado)
        except BaseException as erro:  # noqa: BLE001 - a thread devolve o erro ao teste
            erros.append(erro)

    threads = [threading.Thread(target=repetir) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)
    assert erros == []
    assert sorted(type(r).__name__ for r in vistos) == ["Admitida", "Duplicada"]
    assert contar(engine_admin, "entrada_envelope") == 2

    # O turno consumiu os dois; a repetição tardia não devolve nada à fila do turno.
    ids = [e.id for e in pendentes(banco_ingress, chaves, A)]
    assert envelope.id in ids and len(ids) == 2
    with transacao(banco_ingress, A) as tx:
        assert entrada.marcar_consumidos(tx, ids) == 2
        assert entrada.marcar_consumidos(tx, ids) == 0
    tardia = receber(banco_ingress, ingress, req)
    assert isinstance(tardia.resultado, Duplicada) and tardia.status == 200
    assert pendentes(banco_ingress, chaves, A) == []
    assert contar(engine_admin, "entrada_envelope") == 2


def test_queda_depois_do_commit_nao_perde_a_entrada(
    banco_ingress: Engine, engine_admin: Engine, chaves: dict[str, Any]
) -> None:
    entrada = api()
    primeiro = montar(chaves)
    req = requisicao("evento-0001", corpo(texto="Cliente Teste: chegou?"))
    resposta = receber(banco_ingress, primeiro, req)
    assert isinstance(resposta.resultado, Admitida)
    # O processo cai aqui: depois do commit, antes de o 200 chegar ao provedor e antes do turno.
    del primeiro

    # Um processo novo, sem nada em memória, acha a entrada pendente, inteira.
    segundo = montar(chaves)
    [envelope] = pendentes(banco_ingress, chaves, A)
    assert envelope.texto == "Cliente Teste: chegou?"
    assert envelope.conversa == entrada.RefConversa(canal=CANAL_A, conversa="conversa-0001")
    from core.base.api import transacao

    with transacao(banco_ingress, A, somente_leitura=True) as tx:
        relido = entrada.ler_envelope(tx, chaves[A], envelope.id)
    assert relido is not None and relido.id == envelope.id

    # O provedor repete porque não viu o 200: ACK sem envelope novo e sem perder o primeiro.
    repetida = receber(banco_ingress, segundo, req)
    assert isinstance(repetida.resultado, Duplicada) and repetida.status == 200
    assert segundo.interpretador.chamadas == 0
    assert [e.id for e in pendentes(banco_ingress, chaves, A)] == [envelope.id]
    assert contar(engine_admin, "entrada_envelope") == 1


def test_sem_rede_nem_download_dentro_da_transacao(
    banco_ingress: Engine,
    engine_admin: Engine,
    papel_app: str,
    chaves: dict[str, Any],
) -> None:
    from core.base.api import transacao

    entrada = api()
    vigia = Vigia(engine_admin, papel_app, [banco_ingress])
    ingress = montar(chaves, vigia=vigia)
    midias = ("midia-0001", "midia-0002")

    # Envelope e tarefas de captura nascem e somem juntos (ADR-55).
    req_desfeita = requisicao(
        "evento-0001", corpo(id_mensagem=wamid_sintetico("midia-desfeita"), midias=midias)
    )
    preparado = ingress.entrada.preparar(req_desfeita)
    assert not isinstance(preparado, Recusada)
    with pytest.raises(Falha), transacao(banco_ingress, preparado.conta) as tx:
        ingress.entrada.gravar(tx, preparado)
        assert len(entrada.capturas_pendentes(tx)) == 2
        raise Falha
    with transacao(banco_ingress, A, somente_leitura=True) as tx:
        assert entrada.capturas_pendentes(tx) == []

    # Confirmada: ACK sem baixar nada; a captura fica durável para a etapa seguinte.
    req = requisicao("evento-0002", corpo(id_mensagem=wamid_sintetico("midia-ok"), midias=midias))
    resposta = receber(banco_ingress, ingress, req)
    assert isinstance(resposta.resultado, Admitida) and resposta.status == 200
    [envelope] = pendentes(banco_ingress, chaves, A)
    assert envelope.midias == midias
    with transacao(banco_ingress, A, somente_leitura=True) as tx:
        capturas = entrada.capturas_pendentes(tx)
    assert sorted((c.envelope_id, c.midia) for c in capturas) == [
        (envelope.id, "midia-0001"),
        (envelope.id, "midia-0002"),
    ]

    # A autenticação (a parte do ingress que pode esperar rede) rodou sem conexão, transação nem
    # trava abertas.
    assert vigia.conferencias >= 2
    assert vigia.violacoes == []


def test_texto_livre_redigido_e_campos_estruturados_intactos(
    banco_ingress: Engine,
    engine_admin: Engine,
    chaves: dict[str, Any],
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG)
    caplog.set_level(logging.INFO, logger="sqlalchemy.engine")
    cartao = cartao_de_teste()
    digitos = cartao.replace(" ", "")
    remetente = remetente_com_forma_de_cartao()
    id_mensagem = wamid_sintetico(digitos)
    # Com "/": 10 dígitos seguidos o contrato recusa no id da conversa (ADR-117).
    conversa = "conversa-" + cartao.replace(" ", "/")
    midia = "midia-" + digitos
    texto = "Cliente Teste MARCADOR-TEXTO-0001: meu cartão é " + cartao + ", pode cobrar?"
    # Cada campo estruturado tem forma de cartão: se a redação fosse aplicada a ele, mudaria.
    for valor in (remetente, id_mensagem, conversa, midia):
        assert contem_cartao(valor), valor

    ingress = montar(chaves)
    req = requisicao(
        "evento-0001",
        corpo(
            conversa=conversa,
            remetente=remetente,
            id_mensagem=id_mensagem,
            texto=texto,
            midias=(midia,),
        ),
    )
    resposta = receber(banco_ingress, ingress, req)
    assert isinstance(resposta.resultado, Admitida)

    [envelope] = pendentes(banco_ingress, chaves, A)
    assert envelope.texto == redigir_cartoes(texto)
    assert digitos not in envelope.texto.replace(" ", "")
    assert "MARCADOR-TEXTO-0001" in envelope.texto
    assert envelope.remetente == remetente
    assert envelope.id_mensagem == id_mensagem
    assert envelope.conversa.conversa == conversa
    assert envelope.midias == (midia,)
    for campo in (remetente, id_mensagem, texto):
        assert campo not in repr(envelope)

    # No banco: nem o cartão como o cliente digitou, nem o texto, nem o remetente em claro, em
    # forma nenhuma. (Os campos estruturados `conversa`, `id_mensagem` e `midias` podem ficar
    # inteiros: são ids, e é por isso que aqui eles carregam os mesmos dígitos.)
    gravado = "\n".join(linhas(engine_admin, "entrada_"))
    for segredo in ("MARCADOR-TEXTO-0001", cartao, remetente):
        for forma in (segredo, segredo.encode().hex(), base64.b64encode(segredo.encode()).decode()):
            assert forma not in gravado, f"{segredo[:4]}... gravado em claro"

    # Nos logs: nada do cliente, nem o WAMID (ADR-85, ADR-97).
    registrado = "\n".join(r.getMessage() + repr(r.args) for r in caplog.records)
    for segredo in ("MARCADOR-TEXTO-0001", digitos, cartao, remetente, id_mensagem):
        assert segredo not in registrado
