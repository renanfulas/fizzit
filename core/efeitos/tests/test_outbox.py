"""Aceite da C0.4d: operações e outbox por classe, deduplicação durável (ADR-50, ADR-58, ADR-68).

Escrito antes do código (risco alto): estes testes falham até `core.efeitos.api` oferecer o que
segue. Os testes fazem o papel do `bootstrap/`: só eles abrem transação, por
`core.base.api.transacao` (ADR-82), e a `api` recebe a conexão da etapa. Portas falsas e o ciclo
do worker estão em `apoio.py`; as fixtures, em `conftest.py`.

Contrato esperado de `core.efeitos.api` (vale para os cinco arquivos de teste)
-----------------------------------------------------------------------------

Pedido e registro (na transação do dono do estado, ADR-50):

- `ClasseDoEfeito` (`StrEnum`): `CONVERSACIONAL = "conversacional"`, `TRANSACIONAL =
  "transacional"` (ADR-58).
- `RefAgregado(tipo: str, id: UUID)`, imutável e comparável por valor.
- `Uso(medida: str, quantidade: int)`, imutável.
- `PedidoDeOperacao(origem: str, acao: str, classe: ClasseDoEfeito, agregado: RefAgregado,
  revisao: int, versao: int, precondicoes: Mapping[str, str | int | bool], versao_controle: int |
  None, destinatario: UUID | None, carga: bytes, uso: tuple[Uso, ...] = ())`.
  `origem` é a chave da origem (por exemplo `kernel:confirmacao:<uuid>`), em `[a-z0-9:._-]`, sem
  espaço nem maiúscula; `acao` em `[a-z_]`; `revisao` e `versao` inteiros não negativos; valores
  de `precondicoes` só `str`, `int` (não `bool` disfarçado de outro tipo) ou `bool`, nunca `float`,
  lista nem dicionário. Só o `CONVERSACIONAL` carrega `versao_controle` (obrigatória nele, proibida
  no `TRANSACIONAL`). `destinatario` é id opaco da identidade no canal (ADR-07), nunca telefone; a
  sequência é por `(conta, destinatario)`. `carga` é o que o provedor recebe e é dado pessoal:
  grava só cifrada com a chave da conta, nunca em log, alerta ou erro. Pedido fora disso levanta
  `PedidoInvalido` (subclasse de `ValueError`) na construção ou no registro, com mensagem sem
  `carga`, e nada é gravado.
- `registrar_operacao(tx, chave: ChaveDaConta, pedido) -> OperacaoRegistrada(operacao_id: UUID,
  nova: bool, estado: EstadoDaOperacao)`. Chama `exigir_chave_da_transacao` antes de tocar nas
  tabelas (chave de outra conta: `ChaveDeOutraConta`). Grava na transação recebida, sem abrir,
  confirmar nem desfazer outra (ADR-82): a intenção, a chave de idempotência, o número de
  sequência do destinatário e o `uso` nascem juntos com o estado de quem chama, e somem juntos se
  ela for desfeita. Deduplicação durável por `(conta, origem)`: a mesma origem com o mesmo pedido
  devolve a operação existente com `nova=False` e o estado atual, sem gravar outra operação nem
  outro uso, inclusive em duas transações concorrentes; a mesma origem com pedido diferente
  levanta `ConflitoDeOrigem` sem mudar nada. Pedidos iguais com origens diferentes são operações
  diferentes.
- `EstadoDaOperacao` (`StrEnum`): `pendente`, `em_voo`, `aceita`, `desconhecida`, `escalada`,
  `falhou`, `bloqueada`.
- `situacao(tx, operacao_id) -> SituacaoDaOperacao | None` (`None` se não existe na conta da
  transação), com `operacao_id`, `acao`, `classe`, `agregado`, `revisao`, `versao`,
  `precondicoes` (igual ao registrado), `versao_controle`, `destinatario`, `sequencia` (1, 2, 3...
  por destinatário; `None` sem destinatário), `chave_idempotencia` (fixa para sempre e distinta
  entre operações), `estado`, `id_externo` (do provedor, quando `aceita`), `motivo` (código curto
  sem dado pessoal, quando `bloqueada` ou `falhou`) e `prazo_de_reconciliacao` (quando
  `desconhecida` ou `escalada`). `repr` sem `carga`.
- `listar_pendencias(tx) -> list[SituacaoDaOperacao]`: as operações `desconhecida` e `escalada`
  da conta da transação (o resultado desconhecido é observável, ADR-68).
- `total_de_uso(tx, medida: str) -> int`: soma do uso registrado na conta (ADR-15).
- `travar_efeitos(tx, motivo: str)`, `liberar_efeitos(tx)` e `efeitos_travados(tx) -> bool`:
  trava da conta da transação, idempotente. Travada, a conta registra normalmente, mas nenhum
  envio dela é admitido; a reconciliação por leitura segue (restore, ADR-53). Outras contas não
  são afetadas.

Despacho (worker do `bootstrap/`; transações curtas por etapa, rede fora delas, ADR-89):

- Portas injetadas: `ProvedorDeEfeito` (`Protocol`) com `executar(efeito: Efeito) -> str` (o id
  externo; levanta `EfeitoDesconhecido` no tempo esgotado ou `EfeitoRecusado(codigo, *,
  definitivo: bool)` quando nada saiu) e `reconciliar(efeito: Efeito) -> Reconciliado`, uma
  leitura sem efeito. `Reconciliado(situacao: Reconciliacao, id_externo: str | None = None)`,
  `Reconciliacao` (`StrEnum`): `EFETIVADO`, `NAO_EFETIVADO`, `INDETERMINADO` (sem consulta
  confiável). `Efeito` tem `conta`, `operacao_id`, `acao`, `chave_idempotencia`, `destinatario` e
  `carga` (decifrada), com `repr` sem `carga`. `ConferenteDePrecondicoes` (`Protocol`):
  `conferir(tx, conferencia: Conferencia) -> str | None` (`None` se vale; senão o motivo), com
  `Conferencia(conta, operacao_id, acao, classe, agregado, revisao, versao, precondicoes,
  versao_controle)`; o `bootstrap/` liga o dono do agregado, numa camada acima (ADR-68).
- `LimitesDoDespacho(em_voo: timedelta, espera: timedelta, prazo_de_reconciliacao: timedelta,
  lote: int)`.
- `Despachante(*, provedor, conferente, chaves: Callable[[str], ChaveDaConta], alertar:
  Callable[[Alerta], None], relogio: Callable[[], datetime], limites: LimitesDoDespacho)`. Não
  guarda conexão, engine nem trava entre chamadas.
- `admitir(tx) -> list[Tentativa]`, na transação da conta: até `lote` tentativas, no máximo uma
  em voo por destinatário, sempre a de menor `sequencia` ainda não terminada (ADR-79). Para
  enviar, chama o conferente com a mesma `tx` a cada tentativa; motivo devolvido deixa a operação
  `bloqueada` com esse `motivo`, sem chamar o provedor, alerta `precondicao_invalida`, e a fila do
  destinatário segue. Grava `em_voo` com prazo `em_voo` e confirma antes da rede (quem confirma é
  o `bootstrap/`). `Tentativa` tem `conta`, `operacao_id`, `destinatario` e `modo`
  (`ModoDaTentativa.ENVIAR` ou `ModoDaTentativa.RECONCILIAR`), `repr` sem `carga`.
- `executar(tentativa) -> Desfecho`, sem transação nem conexão: `ENVIAR` chama
  `provedor.executar`; `RECONCILIAR` chama só `provedor.reconciliar`. Qualquer exceção que não seja
  `EfeitoRecusado` vale como resultado desconhecido; só o tipo dela é considerado, nunca a mensagem.
- `concluir(tx, tentativa, desfecho)`, na transação da conta: revalida que a tentativa ainda é a
  vigente (tentativa velha, de despachante que caiu ou atrasou, é ignorada e não muda nada).
  Aceito ou `EFETIVADO`: `aceita` com o `id_externo`. Recusa definitiva: `falhou`, alerta
  `recusado`. Recusa transitória: volta a `pendente`, com a mesma chave, depois de `espera`, e
  segura a fila. Desconhecido: `desconhecida`, alerta `resultado_desconhecido`, prazo de
  reconciliação `relogio() + prazo_de_reconciliacao`; a próxima tentativa, depois de `espera`, é
  `RECONCILIAR`, nunca reenvio cego (ADR-50, ADR-96, condição 1). `NAO_EFETIVADO`: volta a
  `pendente` e reenvia com a mesma chave, depois de conferir as precondições de novo.
  `INDETERMINADO`: segue `desconhecida` e tenta ler de novo depois de `espera`.
- Tentativa `em_voo` cujo prazo `em_voo` venceu (despachante caiu) vira `desconhecida`, com alerta
  `resultado_desconhecido`, e é reconciliada antes de qualquer reenvio.
- Operação `desconhecida` segura a fila do destinatário até o prazo de reconciliação; vencido o
  prazo, vira `escalada` (nunca reenviada sozinha), alerta `prazo_de_reconciliacao` uma vez, e a
  fila segue (ADR-79).
- `Alerta(motivo, conta, operacao_id, acao, classe)`, um por transição; nunca `carga`, mensagem de
  erro do provedor nem dado do cliente.

Banco (`migrations/core/`, prefixo `efeitos_`, RLS forçada pela política padrão, classe em cada
coluna):

- `core.efeitos_operacao` com ao menos `tenant_id`, `id`, `origem` e `chave_idempotencia`; a carga
  só cifrada.
- `core.efeitos_uso` com ao menos `tenant_id`, `origem`, `medida` e `quantidade`.
- `core.efeitos_trava` com ao menos `tenant_id`.
- Nenhuma tabela `core.efeitos_*` guarda a carga em claro.
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable
from typing import Any
from uuid import uuid4

import pytest
from sqlalchemy import Engine

from core.efeitos.tests.apoio import (
    ACAO,
    ANDAIME,
    A,
    carga,
    cena,
    ciclo,
    ciclos,
    contar,
    formas,
    gravar_estado,
    linhas_de_efeitos,
    motivos,
    operacoes_da_origem,
    pedido,
    registrar,
    situacao,
)

pytestmark = pytest.mark.banco


class Falha(Exception):
    """Erro de quem chama depois de registrar: a transação inteira é desfeita."""


def _estados(admin: Engine, agregado: Any) -> int:
    return contar(
        admin, f"SELECT count(*) FROM {ANDAIME}.estado WHERE agregado_id = :a", a=agregado
    )


def test_estado_intencao_e_outbox_gravados_na_mesma_transacao(
    banco: Engine,
    engine_admin: Engine,
    chaves: dict[str, Any],
    caplog: pytest.LogCaptureFixture,
) -> None:
    from core.base.api import transacao
    from core.efeitos import api
    from core.efeitos.api import EstadoDaOperacao, registrar_operacao

    caplog.set_level(logging.DEBUG)
    caplog.set_level(logging.INFO, logger="sqlalchemy.engine")
    c = cena(chaves)
    marcador = "MARCADOR-ESTADO-0001"
    destinatario = uuid4()

    # Quem chama falha depois de registrar: estado e intenção somem juntos.
    desfeita = pedido(
        origem="kernel:confirmacao:desfeita-0001", destinatario=destinatario, marcador=marcador
    )
    with pytest.raises(Falha), transacao(banco, A) as tx:
        gravar_estado(tx, desfeita.agregado.id, desfeita.versao)
        registro = registrar_operacao(tx, chaves[A], desfeita)
        assert registro.nova is True
        assert registro.estado == EstadoDaOperacao.PENDENTE
        # Dentro da transação a operação existe; fora dela, nada foi confirmado ainda.
        assert api.situacao(tx, registro.operacao_id) is not None
        assert operacoes_da_origem(engine_admin, A, desfeita.origem) == 0, (
            "a outbox foi confirmada fora da transação do estado"
        )
        raise Falha
    assert operacoes_da_origem(engine_admin, A, desfeita.origem) == 0
    assert _estados(engine_admin, desfeita.agregado.id) == 0
    assert contar(engine_admin, "SELECT count(*) FROM core.efeitos_uso") == 0
    ciclos(c.despachante, banco, c.relogio, A, voltas=3)
    assert c.provedor.chamadas == [], "efeito de transação desfeita foi enviado"

    # Confirmada: estado, intenção e chave de idempotência aparecem juntos.
    confirmada = pedido(
        origem="kernel:confirmacao:confirmada-0001",
        destinatario=destinatario,
        marcador=marcador,
        uso=(("mensagens", 1),),
    )
    with transacao(banco, A) as tx:
        gravar_estado(tx, confirmada.agregado.id, confirmada.versao)
        registro = registrar_operacao(tx, chaves[A], confirmada)
        assert operacoes_da_origem(engine_admin, A, confirmada.origem) == 0
        assert _estados(engine_admin, confirmada.agregado.id) == 0
    assert operacoes_da_origem(engine_admin, A, confirmada.origem) == 1
    assert _estados(engine_admin, confirmada.agregado.id) == 1
    gravada = situacao(banco, A, registro.operacao_id)
    assert gravada.estado == EstadoDaOperacao.PENDENTE
    assert gravada.chave_idempotencia
    assert gravada.sequencia == 1, "a transação desfeita não pode consumir número de sequência"
    chave_no_banco = contar(
        engine_admin,
        "SELECT count(*) FROM core.efeitos_operacao WHERE tenant_id = :c AND origem = :o "
        "AND chave_idempotencia = :k",
        c=A,
        o=confirmada.origem,
        k=gravada.chave_idempotencia,
    )
    assert chave_no_banco == 1, "a chave de idempotência não foi gravada antes da chamada"

    ciclo(c.despachante, banco, A)
    assert [(ch.tipo, ch.operacao_id) for ch in c.provedor.chamadas] == [
        ("executar", registro.operacao_id)
    ]
    chamada = c.provedor.chamadas[0]
    assert chamada.conta == A
    assert chamada.chave == gravada.chave_idempotencia
    assert chamada.carga == carga(marcador)
    assert chamada.destinatario == destinatario
    final = situacao(banco, A, registro.operacao_id)
    assert final.estado == EstadoDaOperacao.ACEITA
    assert final.id_externo == c.provedor.efeitos[gravada.chave_idempotencia][0]

    # A carga é dado pessoal: só cifrada no banco, nunca no log.
    for linha in linhas_de_efeitos(engine_admin):
        for forma in formas(marcador):
            assert forma not in linha, "carga em claro numa tabela de efeitos"
    for forma in formas(marcador):
        assert forma not in caplog.text, "carga no log"
        assert forma not in repr(final)


def test_outbox_registra_classe_agregado_versao_e_precondicoes(
    banco: Engine, chaves: dict[str, Any]
) -> None:
    from core.efeitos.api import ClasseDoEfeito, EstadoDaOperacao, RefAgregado

    c = cena(chaves)
    destinatario = uuid4()
    conversa, rascunho = uuid4(), uuid4()
    conversacional = registrar(
        banco,
        chaves[A],
        A,
        origem="conversas:resposta:0001",
        classe="conversacional",
        tipo_agregado="conversa",
        agregado=conversa,
        revisao=0,
        versao=4,
        versao_controle=7,
        precondicoes={"etapa": "aguardando_resposta"},
        destinatario=destinatario,
    )
    transacional = registrar(
        banco,
        chaves[A],
        A,
        origem="kernel:aviso:0001",
        classe="transacional",
        tipo_agregado="rascunho",
        agregado=rascunho,
        revisao=2,
        versao=5,
        precondicoes={"aceite_da_loja": True, "itens": 3, "etapa": "confirmado"},
        destinatario=destinatario,
    )
    assert conversacional.nova and transacional.nova

    # Lido numa transação nova: o registrado é durável e exato.
    conv = situacao(banco, A, conversacional.operacao_id)
    trans = situacao(banco, A, transacional.operacao_id)
    assert conv.classe == ClasseDoEfeito.CONVERSACIONAL
    assert conv.agregado == RefAgregado(tipo="conversa", id=conversa)
    assert (conv.revisao, conv.versao, conv.versao_controle) == (0, 4, 7)
    assert dict(conv.precondicoes) == {"etapa": "aguardando_resposta"}
    assert trans.classe == ClasseDoEfeito.TRANSACIONAL
    assert trans.agregado == RefAgregado(tipo="rascunho", id=rascunho)
    assert (trans.revisao, trans.versao, trans.versao_controle) == (2, 5, None)
    assert dict(trans.precondicoes) == {"aceite_da_loja": True, "itens": 3, "etapa": "confirmado"}
    assert type(dict(trans.precondicoes)["aceite_da_loja"]) is bool
    assert type(dict(trans.precondicoes)["itens"]) is int
    for lida in (conv, trans):
        assert lida.acao == ACAO
        assert lida.destinatario == destinatario
        assert lida.estado == EstadoDaOperacao.PENDENTE
    assert (conv.sequencia, trans.sequencia) == (1, 2)
    assert conv.chave_idempotencia != trans.chave_idempotencia
    assert situacao(banco, A, conversacional.operacao_id).chave_idempotencia == (
        conv.chave_idempotencia
    )

    # A admissão confere exatamente o que foi registrado, na transação da conta.
    ciclos(c.despachante, banco, c.relogio, A, voltas=3)
    assert c.conferente.violacoes == []
    for registrada, lida in (
        (conversacional.operacao_id, conv),
        (transacional.operacao_id, trans),
    ):
        conferencias = c.conferente.de(registrada)
        assert conferencias, "a admissão não conferiu as precondições"
        conta, conferencia = conferencias[0]
        assert conta == A and conferencia.conta == A
        assert conferencia.acao == ACAO
        assert conferencia.classe == lida.classe
        assert conferencia.agregado == lida.agregado
        assert (conferencia.revisao, conferencia.versao) == (lida.revisao, lida.versao)
        assert conferencia.versao_controle == lida.versao_controle
        assert dict(conferencia.precondicoes) == dict(lida.precondicoes)
    assert c.provedor.executadas() == [conversacional.operacao_id, transacional.operacao_id]
    for registrada in (conversacional.operacao_id, transacional.operacao_id):
        final = situacao(banco, A, registrada)
        assert final.estado == EstadoDaOperacao.ACEITA
        assert final.id_externo in c.provedor.efeitos[final.chave_idempotencia]


INVALIDOS: list[tuple[str, dict[str, Any]]] = [
    ("conversacional sem versão de controle", {"classe": "conversacional"}),
    ("transacional com versão de controle", {"classe": "transacional", "versao_controle": 3}),
    ("precondição com dicionário", {"precondicoes": {"aceite": {"loja": True}}}),
    ("precondição com lista", {"precondicoes": {"itens": [1, 2]}}),
    ("precondição com float", {"precondicoes": {"valor": 10.5}}),
    ("revisão negativa", {"revisao": -1}),
    ("versão negativa", {"versao": -1}),
    ("origem com texto livre", {"origem": "Cliente Teste pediu de novo"}),
    ("ação vazia", {"acao": ""}),
]


def test_operacao_com_precondicao_invalida_nao_inicia(
    banco: Engine, engine_admin: Engine, chaves: dict[str, Any]
) -> None:
    from core.base.api import transacao
    from core.efeitos.api import EstadoDaOperacao, PedidoInvalido, registrar_operacao

    c = cena(chaves)
    marcador = "MARCADOR-INVALIDO-0001"

    # 1. Pedido malformado: nada é gravado, nem o estado de quem chama.
    for caso, campos in INVALIDOS:
        agregado = uuid4()
        with pytest.raises(PedidoInvalido) as erro, transacao(banco, A) as tx:
            gravar_estado(tx, agregado, 1)
            registrar_operacao(
                tx, chaves[A], pedido(agregado=agregado, marcador=marcador, **campos)
            )
        assert isinstance(erro.value, ValueError), caso
        for forma in formas(marcador):
            assert forma not in str(erro.value), f"{caso}: carga na mensagem de erro"
        assert _estados(engine_admin, agregado) == 0, caso
    assert contar(engine_admin, "SELECT count(*) FROM core.efeitos_operacao") == 0

    # 2. Precondição que deixou de valer antes da admissão: não inicia e a fila segue.
    x, y = uuid4(), uuid4()
    cancelado = registrar(banco, chaves[A], A, destinatario=x, versao=1)
    tomada = registrar(
        banco,
        chaves[A],
        A,
        destinatario=y,
        classe="conversacional",
        tipo_agregado="conversa",
        versao=1,
        versao_controle=3,
    )
    seguinte = registrar(banco, chaves[A], A, destinatario=x)
    agregado_cancelado = situacao(banco, A, cancelado.operacao_id).agregado.id
    agregado_tomado = situacao(banco, A, tomada.operacao_id).agregado.id
    with transacao(banco, A) as tx:
        gravar_estado(tx, agregado_cancelado, 2)  # cancelamento venceu a disputa da versão
        gravar_estado(tx, agregado_tomado, 1, versao_controle=4)  # humano tomou a conversa
    ciclos(c.despachante, banco, c.relogio, A, voltas=3)

    assert c.provedor.executadas() == [seguinte.operacao_id]
    for barrada, motivo in ((cancelado, "versao_mudou"), (tomada, "controle_mudou")):
        lida = situacao(banco, A, barrada.operacao_id)
        assert lida.estado == EstadoDaOperacao.BLOQUEADA
        assert lida.motivo == motivo
        assert c.provedor.tipos(barrada.operacao_id) == []
        assert motivos(c.alertas, barrada.operacao_id) == ["precondicao_invalida"]
    assert situacao(banco, A, seguinte.operacao_id).estado == EstadoDaOperacao.ACEITA
    assert motivos(c.alertas, seguinte.operacao_id) == []

    # 3. Rechecada a cada tentativa: o reenvio depois de recusa transitória também confere.
    z = uuid4()
    retentada = registrar(banco, chaves[A], A, destinatario=z)
    agregado_retentado = situacao(banco, A, retentada.operacao_id).agregado.id
    c.provedor.roteiro[retentada.operacao_id] = ["erro_transitorio"]
    ciclo(c.despachante, banco, A)
    assert c.provedor.tipos(retentada.operacao_id) == ["executar"]
    assert situacao(banco, A, retentada.operacao_id).estado == EstadoDaOperacao.PENDENTE
    with transacao(banco, A) as tx:
        gravar_estado(tx, agregado_retentado, 2)
    ciclos(c.despachante, banco, c.relogio, A, voltas=3)
    assert c.provedor.tipos(retentada.operacao_id) == ["executar"], "reenviou sem reconferir"
    assert len(c.conferente.de(retentada.operacao_id)) >= 2
    lida = situacao(banco, A, retentada.operacao_id)
    assert lida.estado == EstadoDaOperacao.BLOQUEADA and lida.motivo == "versao_mudou"
    assert c.conferente.violacoes == []


def test_repetir_a_origem_nao_duplica_operacao_nem_uso(
    banco: Engine,
    engine_admin: Engine,
    chaves: dict[str, Any],
    novo_engine: Callable[[], Engine],
) -> None:
    from core.base.api import transacao
    from core.efeitos import api
    from core.efeitos.api import ConflitoDeOrigem, EstadoDaOperacao, registrar_operacao

    c = cena(chaves)
    destinatario, agregado = uuid4(), uuid4()
    marcador = "MARCADOR-REPETIDO-0001"
    origem = "kernel:confirmacao:repetida-0001"

    def o_pedido(**ajustes: Any) -> Any:
        campos: dict[str, Any] = {
            "origem": origem,
            "destinatario": destinatario,
            "agregado": agregado,
            "marcador": marcador,
            "uso": (("mensagens", 1),),
        }
        campos.update(ajustes)
        return pedido(**campos)

    def registrar_em(engine: Engine, novo: Any) -> Any:
        with transacao(engine, A) as tx:
            return registrar_operacao(tx, chaves[A], novo)

    def uso() -> int:
        with transacao(banco, A, somente_leitura=True) as tx:
            return int(api.total_de_uso(tx, "mensagens"))

    with transacao(banco, A) as tx:
        gravar_estado(tx, agregado, 1)
    primeira = registrar_em(banco, o_pedido())
    repetida = registrar_em(banco, o_pedido())
    assert primeira.nova is True and repetida.nova is False
    assert repetida.operacao_id == primeira.operacao_id
    assert repetida.estado == EstadoDaOperacao.PENDENTE
    assert operacoes_da_origem(engine_admin, A, origem) == 1
    assert uso() == 1

    # Duas transações concorrentes com a mesma origem: uma operação, um uso.
    concorrente = "kernel:confirmacao:concorrente-0001"
    barreira = threading.Barrier(2)
    resultados: list[Any] = []
    erros: list[BaseException] = []

    def disputar(engine: Engine) -> None:
        try:
            novo = o_pedido(origem=concorrente)
            with transacao(engine, A) as tx:
                barreira.wait(timeout=10)
                resultados.append(registrar_operacao(tx, chaves[A], novo))
        except BaseException as exc:  # noqa: BLE001 - anotado e conferido abaixo
            erros.append(exc)

    threads = [threading.Thread(target=disputar, args=(novo_engine(),)) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)
    assert erros == []
    assert len(resultados) == 2
    assert resultados[0].operacao_id == resultados[1].operacao_id
    assert sorted(r.nova for r in resultados) == [False, True]
    assert operacoes_da_origem(engine_admin, A, concorrente) == 1
    assert uso() == 2

    # Despachada uma vez; repetir a origem depois devolve o estado atual, sem reenviar.
    ciclos(c.despachante, banco, c.relogio, A, voltas=3)
    assert sorted(map(str, c.provedor.executadas())) == sorted(
        {str(primeira.operacao_id), str(resultados[0].operacao_id)}
    )
    depois = registrar_em(banco, o_pedido())
    assert depois.nova is False and depois.operacao_id == primeira.operacao_id
    assert depois.estado == EstadoDaOperacao.ACEITA
    ciclos(c.despachante, banco, c.relogio, A, voltas=3)
    assert c.provedor.executadas().count(primeira.operacao_id) == 1
    assert all(len(saidas) == 1 for saidas in c.provedor.efeitos.values())

    # Mesma origem com outro pedido: conflito, sem mudar nada e sem a carga na mensagem.
    for diferente in (
        o_pedido(marcador="MARCADOR-REPETIDO-0002"),
        o_pedido(versao=2),
        o_pedido(destinatario=uuid4()),
    ):
        with pytest.raises(ConflitoDeOrigem) as erro:
            registrar_em(banco, diferente)
        for forma in formas(marcador) + formas("MARCADOR-REPETIDO-0002"):
            assert forma not in str(erro.value)
    assert operacoes_da_origem(engine_admin, A, origem) == 1
    assert uso() == 2
    assert situacao(banco, A, primeira.operacao_id).estado == EstadoDaOperacao.ACEITA

    # Mesmo pedido com outra origem é outra operação.
    outra = registrar_em(banco, o_pedido(origem="kernel:confirmacao:repetida-0002"))
    assert outra.nova is True and outra.operacao_id != primeira.operacao_id
    assert uso() == 3
