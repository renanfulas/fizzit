"""Alerta durável do despachante (issue #63, achado M1 da revisão da C0.4d; ADR-50, ADR-68, ADR-89).

O que estes testes fixam:

- `admitir` e `concluir` gravam o alerta em `core.efeitos_alerta` na mesma transação da transição,
  sem chamar o coletor: sem nenhuma entrega, `falhou` e `bloqueada` já aparecem em
  `listar_alertas_pendentes` e em `listar_falhas` (`alertas_pendentes`). Desfeita a transação, o
  alerta some junto com a transição.
- A entrega é um passo separado, depois do commit: reserva curta, coletor sem transação, conexão
  nem trava (o `Vigia` confere), confirmação curta.
- Coletor que levanta não desfaz a transição nem para os outros alertas; o alerta segue pendente e
  é reentregue com o mesmo `id` depois da `espera`.
- Queda entre o commit e a entrega, ou entre o coletor e a confirmação: vencida a reserva
  (`em_voo`), o alerta é reentregue com o mesmo `id`; um coletor que deduplica pelo `id` não
  duplica, e confirmar duas vezes não muda nada.
- Duas contas não veem nem reservam nem confirmam os alertas uma da outra.
- Alerta da conta (`chave_indisponivel`) não se repete enquanto o anterior não for entregue.
- A api serve a outros módulos (`modulo`), e o alerta só aceita códigos e ids opacos.
"""

from __future__ import annotations

from typing import Any
from uuid import UUID, uuid4

import pytest
from sqlalchemy import Engine, text

from core.efeitos.tests.apoio import (
    EM_VOO,
    ESPERA,
    PRAZO,
    A,
    B,
    Vigia,
    carga,
    cena,
    ciclo,
    ciclos,
    contar,
    entregar,
    formas,
    gravar_estado,
    registrar,
    situacao,
)

pytestmark = pytest.mark.banco


def _volta_sem_entrega(despachante: Any, engine: Engine, conta: str) -> None:
    """Admite, executa e conclui sem nunca entregar alerta (coletor ausente ou worker que cai)."""
    from core.base.api import transacao

    with transacao(engine, conta) as tx:
        tentativas = list(despachante.admitir(tx))
    for tentativa in tentativas:
        desfecho = despachante.executar(tentativa)
        with transacao(engine, conta) as tx:
            despachante.concluir(tx, tentativa, desfecho)


def _pendentes(engine: Engine, conta: str, modulo: str | None = "efeitos") -> list[Any]:
    from core.base.api import transacao
    from core.efeitos import api

    with transacao(engine, conta, somente_leitura=True) as tx:
        return api.listar_alertas_pendentes(tx, modulo)


def _falhou_e_bloqueada(banco: Engine, chaves: dict[str, Any], c: Any) -> tuple[Any, Any]:
    from core.base.api import transacao

    recusada = registrar(banco, chaves[A], A, destinatario=uuid4(), marcador="MARCADOR-0101")
    barrada = registrar(banco, chaves[A], A, destinatario=uuid4(), marcador="MARCADOR-0102")
    c.provedor.roteiro[recusada.operacao_id] = ["erro_definitivo"]
    agregado = situacao(banco, A, barrada.operacao_id).agregado.id
    with transacao(banco, A) as tx:
        gravar_estado(tx, agregado, 2)
    return recusada, barrada


def test_falhou_e_bloqueada_ficam_visiveis_sem_coletor(
    banco: Engine, chaves: dict[str, Any]
) -> None:
    from core.base.api import transacao
    from core.efeitos import api
    from core.efeitos.api import ClasseDoEfeito, EstadoDaOperacao

    c = cena(chaves)
    recusada, barrada = _falhou_e_bloqueada(banco, chaves, c)

    _volta_sem_entrega(c.despachante, banco, A)

    assert c.alertas == []  # o coletor nunca foi chamado
    pendentes = _pendentes(banco, A)
    assert {(p.referencia, p.motivo) for p in pendentes} == {
        (recusada.operacao_id, "recusado"),
        (barrada.operacao_id, "precondicao_invalida"),
    }
    for alerta in pendentes:
        assert alerta.conta == A and alerta.modulo == "efeitos"
        assert alerta.acao == "enviar_mensagem" and alerta.classe == ClasseDoEfeito.TRANSACIONAL
        assert alerta.entregue is False and alerta.tentativas_de_entrega == 0
    with transacao(banco, A, somente_leitura=True) as tx:
        falhas = {(f.operacao_id, f.estado, f.alertas_pendentes) for f in api.listar_falhas(tx)}
    assert falhas == {
        (recusada.operacao_id, EstadoDaOperacao.FALHOU, 1),
        (barrada.operacao_id, EstadoDaOperacao.BLOQUEADA, 1),
    }

    # Entregue, a operação segue listada, sem alerta pendente.
    entregar(c.despachante, banco, A)
    assert sorted(str(a.motivo) for a in c.alertas) == ["precondicao_invalida", "recusado"]
    assert all(a.id is not None for a in c.alertas)
    assert _pendentes(banco, A) == []
    with transacao(banco, A, somente_leitura=True) as tx:
        assert {f.alertas_pendentes for f in api.listar_falhas(tx)} == {0}


def test_transacao_desfeita_leva_o_alerta_junto(banco: Engine, chaves: dict[str, Any]) -> None:
    from core.base.api import transacao
    from core.efeitos.api import EstadoDaOperacao

    c = cena(chaves)
    _, barrada = _falhou_e_bloqueada(banco, chaves, c)

    class _Desfaz(Exception):
        pass

    with pytest.raises(_Desfaz), transacao(banco, A) as tx:
        c.despachante.admitir(tx)
        assert {a.motivo for a in _pendentes_na(tx)} == {"precondicao_invalida"}
        raise _Desfaz

    assert _pendentes(banco, A) == []
    assert situacao(banco, A, barrada.operacao_id).estado == EstadoDaOperacao.PENDENTE


def _pendentes_na(tx: Any) -> list[Any]:
    from core.efeitos import api

    return api.listar_alertas_pendentes(tx, "efeitos")


def test_coletor_que_levanta_deixa_pendente_e_reentrega_com_o_mesmo_id(
    banco: Engine, chaves: dict[str, Any]
) -> None:
    from core.base.api import transacao
    from core.efeitos import api
    from core.efeitos.api import EstadoDaOperacao

    c = cena(chaves)
    recebidos: list[Any] = []
    fora_do_ar = True

    def coletor(alerta: Any) -> None:
        if fora_do_ar:
            raise RuntimeError("coletor fora do ar " + carga("MARCADOR-0103").decode())
        recebidos.append(alerta)

    c.despachante._alertar = coletor
    recusada, barrada = _falhou_e_bloqueada(banco, chaves, c)

    ciclo(c.despachante, banco, A)

    assert situacao(banco, A, recusada.operacao_id).estado == EstadoDaOperacao.FALHOU
    assert situacao(banco, A, barrada.operacao_id).estado == EstadoDaOperacao.BLOQUEADA
    assert c.despachante.alertas_nao_entregues == 2
    pendentes = _pendentes(banco, A)
    assert len(pendentes) == 2 and all(p.tentativas_de_entrega == 1 for p in pendentes)
    ids = {p.id for p in pendentes}

    # Dentro da espera, a falha não é repetida a cada transação.
    assert entregar(c.despachante, banco, A) is None
    assert c.despachante.alertas_nao_entregues == 2

    # A conta segue: uma operação nova sai mesmo com o coletor fora do ar.
    nova = registrar(banco, chaves[A], A, destinatario=uuid4())
    ciclo(c.despachante, banco, A)
    assert situacao(banco, A, nova.operacao_id).estado == EstadoDaOperacao.ACEITA
    assert c.despachante.alertas_nao_entregues == 2

    fora_do_ar = False
    c.relogio.avancar(ESPERA)
    entrega = entregar(c.despachante, banco, A)
    assert entrega is not None and set(entrega.entregues) == ids and entrega.falhos == ()
    assert {a.id for a in recebidos} == ids
    assert _pendentes(banco, A) == []
    with transacao(banco, A, somente_leitura=True) as tx:
        assert {f.alertas_pendentes for f in api.listar_falhas(tx)} == {0}


def test_coletor_que_falha_num_alerta_nao_segura_os_outros(
    banco: Engine, chaves: dict[str, Any]
) -> None:
    c = cena(chaves)
    recebidos: list[Any] = []
    recusada, barrada = _falhou_e_bloqueada(banco, chaves, c)

    def coletor(alerta: Any) -> None:
        if alerta.operacao_id == recusada.operacao_id:
            raise RuntimeError("coletor recusou")
        recebidos.append(alerta)

    c.despachante._alertar = coletor
    _volta_sem_entrega(c.despachante, banco, A)
    entrega = entregar(c.despachante, banco, A)

    assert [a.operacao_id for a in recebidos] == [barrada.operacao_id]
    assert len(entrega.entregues) == 1 and len(entrega.falhos) == 1
    assert [p.referencia for p in _pendentes(banco, A)] == [recusada.operacao_id]


def test_queda_entre_commit_e_entrega_reentrega_depois_da_reserva(
    banco: Engine, chaves: dict[str, Any]
) -> None:
    from core.base.api import transacao

    c = cena(chaves)
    _falhou_e_bloqueada(banco, chaves, c)
    _volta_sem_entrega(c.despachante, banco, A)

    # O worker reserva e cai antes de chamar o coletor.
    with transacao(banco, A) as tx:
        reservados = c.despachante.reservar_alertas(tx)
    assert len(reservados) == 2

    # Outro worker, enquanto a reserva vale, não entrega de novo.
    outro = cena(chaves, relogio=c.relogio)
    assert entregar(outro.despachante, banco, A) is None
    assert outro.alertas == []

    # Vencida a reserva, o outro entrega com os mesmos ids.
    c.relogio.avancar(EM_VOO)
    entrega = entregar(outro.despachante, banco, A)
    assert entrega is not None
    assert {a.id for a in outro.alertas} == {a.id for a in reservados}
    assert _pendentes(banco, A) == []


def test_queda_entre_coletor_e_confirmacao_nao_duplica_no_coletor_idempotente(
    banco: Engine, engine_admin: Engine, chaves: dict[str, Any]
) -> None:
    from core.base.api import transacao

    c = cena(chaves)
    por_id: dict[UUID, Any] = {}
    chamadas: list[UUID] = []

    def coletor(alerta: Any) -> None:
        # O coletor externo deduplica pela chave de idempotência do alerta.
        chamadas.append(alerta.id)
        por_id.setdefault(alerta.id, alerta)

    c.despachante._alertar = coletor
    _falhou_e_bloqueada(banco, chaves, c)
    _volta_sem_entrega(c.despachante, banco, A)

    with transacao(banco, A) as tx:
        reservados = c.despachante.reservar_alertas(tx)
    primeira = c.despachante.entregar_alertas(reservados)  # o worker cai antes de confirmar
    assert len(primeira.entregues) == 2

    c.relogio.avancar(EM_VOO)
    segunda = entregar(c.despachante, banco, A)
    assert segunda is not None and set(segunda.entregues) == set(primeira.entregues)
    assert len(chamadas) == 4 and len(por_id) == 2  # reentregue, sem duplicar no coletor
    assert _pendentes(banco, A) == []

    # Confirmação atrasada do worker que caiu: idempotente, nada muda.
    sql = "SELECT string_agg(entregue_em::text, ',' ORDER BY id) FROM core.efeitos_alerta"
    antes = _texto(engine_admin, sql)
    c.relogio.avancar(ESPERA)
    with transacao(banco, A) as tx:
        c.despachante.confirmar_alertas(tx, primeira)
    assert _texto(engine_admin, sql) == antes
    assert contar(engine_admin, "SELECT count(*) FROM core.efeitos_alerta") == 2


def _texto(admin: Engine, sql: str) -> str:
    with admin.connect() as con:
        return str(con.execute(text(sql)).scalar_one())


def test_coletor_roda_sem_transacao_conexao_nem_trava(
    banco: Engine, engine_admin: Engine, papel_app: str, chaves: dict[str, Any]
) -> None:
    c = cena(chaves)
    vigia = Vigia(engine_admin, papel_app, [banco])

    def coletor(alerta: Any) -> None:
        vigia.conferir("coletor")
        c.alertas.append(alerta)

    c.despachante._alertar = coletor
    _falhou_e_bloqueada(banco, chaves, c)
    ciclos(c.despachante, banco, c.relogio, A, voltas=2)

    assert len(c.alertas) == 2 and vigia.conferencias == 2
    assert vigia.violacoes == []


def test_alerta_da_conta_nao_se_repete_enquanto_pendente(
    banco: Engine, chaves: dict[str, Any]
) -> None:
    c = cena({A: chaves[B]})  # chave de outra conta: toda volta para com `chave_indisponivel`
    registrar(banco, chaves[A], A, destinatario=uuid4())

    for _ in range(3):
        _volta_sem_entrega(c.despachante, banco, A)
        c.relogio.avancar(ESPERA)
    pendentes = _pendentes(banco, A)
    assert [(p.motivo, p.referencia) for p in pendentes] == [("chave_indisponivel", None)]

    entregar(c.despachante, banco, A)
    assert [str(a.motivo) for a in c.alertas] == ["chave_indisponivel"]
    _volta_sem_entrega(c.despachante, banco, A)  # entregue, o próximo volta a ser gravado
    assert [p.motivo for p in _pendentes(banco, A)] == ["chave_indisponivel"]


def test_duas_contas_nao_veem_nem_entregam_alertas_uma_da_outra(
    banco: Engine, engine_admin: Engine, chaves: dict[str, Any]
) -> None:
    from core.base.api import transacao
    from core.efeitos.api import EntregaDeAlertas

    c = cena(chaves)
    da_a = registrar(banco, chaves[A], A, destinatario=uuid4())
    da_b = registrar(banco, chaves[B], B, destinatario=uuid4())
    c.provedor.roteiro[da_a.operacao_id] = ["erro_definitivo"]
    c.provedor.roteiro[da_b.operacao_id] = ["erro_definitivo"]
    _volta_sem_entrega(c.despachante, banco, A)
    _volta_sem_entrega(c.despachante, banco, B)

    [alerta_a] = _pendentes(banco, A)
    [alerta_b] = _pendentes(banco, B)
    assert (alerta_a.conta, alerta_a.referencia) == (A, da_a.operacao_id)
    assert (alerta_b.conta, alerta_b.referencia) == (B, da_b.operacao_id)

    # A conta A não reserva nem confirma o alerta de B, nem pelo id.
    with transacao(banco, A) as tx:
        assert [a.id for a in c.despachante.reservar_alertas(tx)] == [alerta_a.id]
        c.despachante.confirmar_alertas(tx, EntregaDeAlertas(entregues=(alerta_b.id,)))
        vistos = tx.execute(text("SELECT count(*) FROM core.efeitos_alerta")).scalar_one()
    assert vistos == 1
    assert [a.id for a in _pendentes(banco, B)] == [alerta_b.id]

    entregar(c.despachante, banco, B)
    assert [a.conta for a in c.alertas] == [B]
    assert (
        contar(
            engine_admin,
            "SELECT count(*) FROM core.efeitos_alerta WHERE tenant_id = :c AND entregue_em IS NULL",
            c=A,
        )
        == 1
    )


def test_alerta_sem_dado_pessoal(
    banco: Engine, engine_admin: Engine, chaves: dict[str, Any]
) -> None:
    c = cena(chaves)
    marcador = "MARCADOR-0104"
    feita = registrar(banco, chaves[A], A, destinatario=uuid4(), marcador=marcador)
    c.provedor.roteiro[feita.operacao_id] = ["timeout_enviado"]
    ciclos(c.despachante, banco, c.relogio, A, voltas=3)

    colunas = {
        str(r[0])
        for r in _linhas(
            engine_admin,
            "SELECT column_name FROM information_schema.columns "
            "WHERE table_schema = 'core' AND table_name = 'efeitos_alerta'",
        )
    }
    assert colunas == {
        "tenant_id",
        "id",
        "modulo",
        "motivo",
        "referencia",
        "acao",
        "classe",
        "criado_em",
        "entrega_ate",
        "tentativas_de_entrega",
        "entregue_em",
    }
    linhas = [str(r[0]) for r in _linhas(engine_admin, "SELECT t::text FROM core.efeitos_alerta t")]
    assert linhas
    id_externo = situacao(banco, A, feita.operacao_id).id_externo
    textos = [*linhas, *map(repr, c.alertas)]
    for texto in textos:
        for forma in formas(marcador):
            assert forma not in texto
        if id_externo:
            assert id_externo not in texto


def _linhas(admin: Engine, sql: str) -> list[Any]:
    with admin.connect() as con:
        return list(con.execute(text(sql)))


def test_api_de_alertas_serve_a_outro_modulo(banco: Engine, chaves: dict[str, Any]) -> None:
    from core.base.api import transacao
    from core.efeitos import api
    from core.efeitos.tests.apoio import INICIO

    c = cena(chaves)
    conversa = uuid4()
    with transacao(banco, A) as tx:
        gravado = api.registrar_alerta(
            tx, modulo="conversas", motivo="interpretador_indisponivel", referencia=conversa
        )

    # O despachante só entrega os alertas de `efeitos`.
    assert entregar(c.despachante, banco, A) is None
    [pendente] = _pendentes(banco, A, None)
    assert (pendente.id, pendente.modulo, pendente.referencia) == (gravado, "conversas", conversa)

    recebidos: list[Any] = []
    with transacao(banco, A) as tx:
        reservados = api.reservar_alertas(
            tx, modulo="conversas", agora=INICIO, reserva=EM_VOO, limite=10
        )
    entrega = api.entregar_alertas(reservados, recebidos.append, id_de=lambda a: a.id)
    with transacao(banco, A) as tx:
        api.confirmar_alertas(tx, entrega, modulo="conversas", agora=INICIO, espera=ESPERA)
    assert [a.id for a in recebidos] == [gravado]
    assert _pendentes(banco, A, None) == []


@pytest.mark.parametrize(
    "campos",
    [
        {"modulo": "Conversas", "motivo": "x"},
        {"modulo": "conversas", "motivo": "Cliente Teste saiu"},
        {"modulo": "conversas", "motivo": "x", "referencia": "conversa-0001"},
        {"modulo": "conversas", "motivo": "x", "acao": "Enviar mensagem"},
        {"modulo": "conversas", "motivo": "x", "classe": "transacional"},
    ],
)
def test_alerta_so_aceita_codigos_e_ids_opacos(
    banco: Engine, engine_admin: Engine, campos: dict[str, Any]
) -> None:
    from core.base.api import transacao
    from core.efeitos import api

    with pytest.raises(ValueError), transacao(banco, A) as tx:
        api.registrar_alerta(tx, **campos)
    assert contar(engine_admin, "SELECT count(*) FROM core.efeitos_alerta") == 0


def test_motivo_fora_do_catalogo_de_efeitos_e_recusado(banco: Engine, engine_admin: Engine) -> None:
    from core.base.api import transacao
    from core.efeitos import api

    with pytest.raises(ValueError), transacao(banco, A) as tx:
        api.registrar_alerta(tx, modulo="efeitos", motivo="motivo_inventado")
    assert contar(engine_admin, "SELECT count(*) FROM core.efeitos_alerta") == 0


def test_linha_fora_do_catalogo_nao_derruba_a_entrega_da_conta(
    banco: Engine, engine_admin: Engine, chaves: dict[str, Any]
) -> None:
    """M1 da revisão: motivo renomeado num deploy ou linha gravada à mão segue entregável."""
    c = cena(chaves)
    recusada, barrada = _falhou_e_bloqueada(banco, chaves, c)
    _volta_sem_entrega(c.despachante, banco, A)
    estranha = UUID("00000000-0000-7000-8000-000000000001")  # primeira da fila, por id
    with engine_admin.connect() as con:
        con.execute(
            text(
                "INSERT INTO core.efeitos_alerta (tenant_id, id, modulo, motivo) "
                "VALUES (:c, :i, 'efeitos', 'motivo_inventado')"
            ),
            {"c": A, "i": estranha},
        )

    entrega = entregar(c.despachante, banco, A)

    assert entrega is not None and entrega.falhos == ()
    recebidos = {a.id: (str(a.motivo), a.operacao_id) for a in c.alertas}
    assert recebidos[estranha] == ("motivo_desconhecido", None)
    assert sorted(m for m, op in recebidos.values() if op is not None) == [
        "precondicao_invalida",
        "recusado",
    ]
    assert {op for _, op in recebidos.values()} == {None, recusada.operacao_id, barrada.operacao_id}
    assert _pendentes(banco, A) == []


def test_alerta_da_conta_respeita_a_janela_de_silencio(
    banco: Engine, engine_admin: Engine, chaves: dict[str, Any]
) -> None:
    """M2 da revisão: com o coletor saudável, 50 voltas na janela não crescem a tabela."""
    from datetime import timedelta

    from core.efeitos.api import Despachante, LimitesDoDespacho

    c = cena(chaves)
    padrao = LimitesDoDespacho(em_voo=EM_VOO, espera=ESPERA, prazo_de_reconciliacao=PRAZO, lote=50)
    assert padrao.silencio_da_conta == timedelta(minutes=15)
    despachante = Despachante(
        provedor=c.provedor,
        conferente=c.conferente,
        chaves=lambda conta: chaves[B],  # chave de outra conta: toda volta para
        alertar=c.alertas.append,
        relogio=c.relogio,
        limites=padrao,
    )
    registrar(banco, chaves[A], A, destinatario=uuid4())
    sql = "SELECT count(*) FROM core.efeitos_alerta WHERE tenant_id = :c"

    ciclos(despachante, banco, c.relogio, A, voltas=50)  # 50 x 10 s, dentro dos 15 min
    assert contar(engine_admin, sql, c=A) == 1
    assert [str(a.motivo) for a in c.alertas] == ["chave_indisponivel"]

    c.relogio.avancar(timedelta(minutes=15))  # passada a janela, volta a alertar
    ciclos(despachante, banco, c.relogio, A, voltas=1)
    assert contar(engine_admin, sql, c=A) == 2
    assert [str(a.motivo) for a in c.alertas] == ["chave_indisponivel"] * 2

    with pytest.raises(ValueError):
        LimitesDoDespacho(
            em_voo=EM_VOO,
            espera=ESPERA,
            prazo_de_reconciliacao=PRAZO,
            lote=50,
            silencio_da_conta=timedelta(0),
        )


def test_disjuntor_para_a_rodada_na_primeira_falha_do_coletor(
    banco: Engine, chaves: dict[str, Any]
) -> None:
    """B1 da revisão: coletor fora do ar não é chamado uma vez por alerta pendente."""
    c = cena(chaves)
    feitas = [registrar(banco, chaves[A], A, destinatario=uuid4()) for _ in range(3)]
    for feita in feitas:
        c.provedor.roteiro[feita.operacao_id] = ["erro_definitivo"]
    _volta_sem_entrega(c.despachante, banco, A)
    chamadas: list[Any] = []
    fora_do_ar = True

    def coletor(alerta: Any) -> None:
        chamadas.append(alerta.id)
        if fora_do_ar:
            raise ConnectionError("coletor fora do ar")
        c.alertas.append(alerta)

    c.despachante._alertar = coletor
    entrega = entregar(c.despachante, banco, A)

    assert len(chamadas) == 1 and c.despachante.alertas_nao_entregues == 1
    assert entrega.entregues == () and len(entrega.falhos) == 1
    assert len(entrega.nao_tentados) == 2
    pendentes = {p.id: p.tentativas_de_entrega for p in _pendentes(banco, A)}
    assert pendentes == {entrega.falhos[0]: 1, **dict.fromkeys(entrega.nao_tentados, 0)}

    # Os não tentados voltam à fila já; o que falhou espera a `espera`.
    fora_do_ar = False
    segunda = entregar(c.despachante, banco, A)
    assert set(segunda.entregues) == set(entrega.nao_tentados)
    c.relogio.avancar(ESPERA)
    terceira = entregar(c.despachante, banco, A)
    assert terceira.entregues == entrega.falhos
    assert _pendentes(banco, A) == []


def test_um_modulo_nao_confirma_alertas_de_outro(
    banco: Engine, engine_admin: Engine, chaves: dict[str, Any]
) -> None:
    """B2 da revisão: a confirmação filtra pelo módulo e só aceita ids UUID."""
    from core.base.api import transacao
    from core.efeitos import api
    from core.efeitos.api import EntregaDeAlertas
    from core.efeitos.tests.apoio import INICIO

    c = cena(chaves)
    with transacao(banco, A) as tx:
        alheio = api.registrar_alerta(
            tx, modulo="conversas", motivo="interpretador_indisponivel", referencia=uuid4()
        )
    entrega = EntregaDeAlertas(entregues=(alheio,))
    with transacao(banco, A) as tx:
        c.despachante.confirmar_alertas(tx, entrega)
        api.confirmar_alertas(tx, entrega, modulo="entrada", agora=INICIO, espera=ESPERA)
    assert [a.id for a in _pendentes(banco, A, "conversas")] == [alheio]

    for errada in (
        EntregaDeAlertas(entregues=(str(alheio),)),  # type: ignore[arg-type]
        EntregaDeAlertas(falhos=("nao-e-uuid",)),  # type: ignore[arg-type]
        EntregaDeAlertas(nao_tentados=[alheio]),  # type: ignore[arg-type]
    ):
        with pytest.raises(ValueError), transacao(banco, A) as tx:
            api.confirmar_alertas(tx, errada, modulo="conversas", agora=INICIO, espera=ESPERA)
    assert [a.id for a in _pendentes(banco, A, "conversas")] == [alheio]

    with transacao(banco, A) as tx:
        api.confirmar_alertas(tx, entrega, modulo="conversas", agora=INICIO, espera=ESPERA)
    assert _pendentes(banco, A, "conversas") == []
