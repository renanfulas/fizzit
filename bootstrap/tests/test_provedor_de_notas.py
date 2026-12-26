"""O que o provedor da outbox faz com cada resposta da porta de notas (ADR-125)."""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from bootstrap.atendimento.provedor import ProvedorDosCanais
from contracts.canal import CanalRef, ConversaNoCanal
from contracts.nota import NotaExposta, NotaPublicada, PedidoDeNota
from contracts.provedor import (
    ConsultaIndisponivel,
    NaoLocalizado,
    OperacaoDesconhecida,
    OperacaoRecusada,
)
from core.efeitos.api import Efeito, EfeitoDesconhecido, EfeitoRecusado, Reconciliacao
from core.envio.api import ACAO_NOTA

AGORA = datetime(2027, 1, 5, 12, tzinfo=UTC)
CANAL = CanalRef(tenant_id="conta-aaaaaaaaaaaaaaaag", id="canal-0001")


class Notas:
    def __init__(self, resposta: object) -> None:
        self.resposta = resposta

    def _responder(self) -> Any:
        if isinstance(self.resposta, Exception):
            raise self.resposta
        return self.resposta

    def publicar(self, pedido: PedidoDeNota) -> NotaPublicada:
        recibo: NotaPublicada = self._responder()
        return recibo

    def consultar_por_chave(self, conversa: ConversaNoCanal, chave: str) -> Any:
        return self._responder()


def _efeito(conta: str = "conta-aaaaaaaaaaaaaaaag", carga: bytes | None = None) -> Efeito:
    pedido = PedidoDeNota(
        chave="chave-0001",
        conversa=ConversaNoCanal(canal=CANAL, id="1"),
        texto="Sugestão fictícia",
    )
    return Efeito(
        conta=conta,
        operacao_id=uuid.uuid4(),
        acao=ACAO_NOTA,
        chave_idempotencia="chave-0001",
        destinatario=None,
        prazo=AGORA + timedelta(seconds=60),
        carga=json.dumps(pedido.model_dump(mode="json", exclude={"chave"})).encode()
        if carga is None
        else carga,
    )


def _provedor(
    resposta: object,
    expostas: list[CanalRef] | None = None,
    *,
    avisou: bool = True,
    parada: bool = False,
) -> ProvedorDosCanais:
    vistas = [] if expostas is None else expostas

    def expor(canal: CanalRef, _: Efeito) -> bool:
        vistas.append(canal)
        return avisou

    return ProvedorDosCanais(
        {},
        relogio=lambda: AGORA,
        notas={CANAL: Notas(resposta)},
        ao_expor=expor,
        parada=lambda _: parada,
    )


@pytest.mark.parametrize("definitiva", [True, False])
def test_recusa_da_porta_conserva_se_e_definitiva(definitiva: bool) -> None:
    provedor = _provedor(OperacaoRecusada("sem_conversa", definitiva=definitiva))
    with pytest.raises(EfeitoRecusado) as erro:
        provedor.executar(_efeito())
    assert erro.value.codigo == "sem_conversa" and erro.value.definitivo is definitiva


def test_resultado_desconhecido_continua_desconhecido() -> None:
    with pytest.raises(EfeitoDesconhecido):
        _provedor(OperacaoDesconhecida()).executar(_efeito())


@pytest.mark.parametrize(
    "efeito",
    [_efeito(carga=b"{}"), _efeito(conta="conta-bbbbbbbbbbbbbbbbr")],
    ids=["carga", "conta"],
)
def test_carga_ruim_ou_de_outra_conta_nao_chega_a_porta(efeito: Efeito) -> None:
    provedor = _provedor(AssertionError("a porta não podia ser chamada"))
    with pytest.raises(EfeitoRecusado):
        provedor.executar(efeito)
    assert provedor.reconciliar(efeito).situacao is Reconciliacao.INDETERMINADO


def test_nota_exposta_avisa_e_nunca_se_repete() -> None:
    expostas: list[CanalRef] = []
    provedor = _provedor(NotaExposta(), expostas)
    with pytest.raises(EfeitoRecusado) as erro:
        provedor.executar(_efeito())
    assert erro.value.definitivo
    assert provedor.reconciliar(_efeito()).situacao is Reconciliacao.EFETIVADO
    assert expostas == [CANAL, CANAL]


def test_canal_parado_recusa_em_definitivo_sem_chamar_a_porta_e_ainda_le() -> None:
    provedor = _provedor(AssertionError("a porta não podia ser chamada"), parada=True)
    with pytest.raises(EfeitoRecusado) as erro:
        provedor.executar(_efeito())
    assert erro.value.codigo == "notas-paradas" and erro.value.definitivo
    ausente = _provedor(NaoLocalizado(conclusiva=True), parada=True).reconciliar(_efeito())
    assert ausente.situacao is Reconciliacao.NAO_EFETIVADO


def test_exposicao_sem_alerta_gravado_nao_encerra_a_leitura() -> None:
    provedor = _provedor(NotaExposta(), avisou=False)
    assert provedor.reconciliar(_efeito()).situacao is Reconciliacao.INDETERMINADO


@pytest.mark.parametrize(
    ("resposta", "situacao"),
    [
        (NaoLocalizado(conclusiva=True), Reconciliacao.NAO_EFETIVADO),
        (NaoLocalizado(conclusiva=False), Reconciliacao.INDETERMINADO),
        (ConsultaIndisponivel("fora-do-ar"), Reconciliacao.INDETERMINADO),
    ],
)
def test_consulta_so_libera_reenvio_com_ausencia_conclusiva(
    resposta: object, situacao: Reconciliacao
) -> None:
    assert _provedor(resposta).reconciliar(_efeito()).situacao is situacao
