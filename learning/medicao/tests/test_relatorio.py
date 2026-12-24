"""Métricas do copiloto a partir dos fatos (X1.4, ADR-70, ADR-76). Sem banco."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from pydantic import ConfigDict, TypeAdapter, ValidationError

from contracts.conta import ContaDivergente, TenantContext
from contracts.dinheiro import Moeda, Money
from contracts.medicao import FatoDeMedicao, GrupoDaConversa, GrupoDivergente, UsoDaSugestao
from learning.medicao.relatorio import (
    CustosInformados,
    MinimoDeAmostra,
    Razao,
    Relatorio,
    SituacaoDaAmostra,
    custo_por_conversa,
    custo_por_pedido,
    medir,
    situacao_da_amostra,
)

CONTA = TenantContext(tenant_id="conta-aaaaaaaaaaaaaaaag", fuso_horario="America/Sao_Paulo")
INICIO = datetime(2027, 1, 1, tzinfo=UTC)
FIM = datetime(2027, 3, 1, tzinfo=UTC)
COM, SEM = GrupoDaConversa.COM_SUGESTAO, GrupoDaConversa.SEM_SUGESTAO
_FATO: TypeAdapter[FatoDeMedicao] = TypeAdapter(
    FatoDeMedicao, config=ConfigDict(hide_input_in_errors=True)
)
INDISPONIVEL_SEM_BASE = Razao(None, 0)


def _id(prefixo: str, numero: int) -> str:
    return f"{prefixo}000000-0000-4000-8000-{numero:012}"


class Fatos:
    """Monta fatos fictícios com origem própria a cada chamada."""

    def __init__(self) -> None:
        self._origem = 0

    def __call__(
        self,
        tipo: str,
        conversa: int,
        *,
        grupo: GrupoDaConversa = COM,
        dia: int = 0,
        versao: str = "configuracao-0001",
        conta: str = CONTA.tenant_id,
        sugestao: int | None = None,
        **extra: Any,
    ) -> FatoDeMedicao:
        self._origem += 1
        dados: dict[str, Any] = {
            "tipo": tipo,
            "tenant_id": conta,
            "origem": _id("0f", self._origem),
            "conversa": _id("0c", conversa),
            "grupo": grupo,
            "versoes": {
                "configuracao": versao,
                "modelo": "modelo-ficticio-20270101",
                "prompt": "prompt-0001",
                "pack": "restaurante",
                "versao_do_pack": "0.1.0",
            },
            "ocorrido_em": INICIO + timedelta(days=dia, seconds=self._origem),
            **extra,
        }
        if sugestao is not None:
            dados["sugestao"] = _id("5a", sugestao)
        return _FATO.validate_python(dados)


def _medir(fatos: list[FatoDeMedicao]) -> Relatorio:
    return medir(CONTA, fatos, desde=INICIO, ate=FIM)


def _conversa_completa(f: Fatos) -> list[FatoDeMedicao]:
    return [
        f("conversa_atribuida", 1),
        f("sugestao_elegivel", 1, sugestao=1),
        f("sugestao_exibida", 1, sugestao=1),
        f("sugestao_revisada", 1, sugestao=1, uso="usada"),
        f("intervencao_humana", 1, segundos=40),
        f("intervencao_humana", 1, segundos=20),
        f("conversa_encerrada", 1, desfecho="concluida"),
    ]


def test_conversa_completa_expoe_numeradores_e_denominadores() -> None:
    (recorte,) = _medir(_conversa_completa(Fatos())).recortes
    grupo = recorte.com_sugestao
    assert grupo.conversas == 1
    assert grupo.sugestoes_elegiveis == 1
    assert grupo.exibicao == Razao(1, 1)
    assert grupo.aproveitamento == Razao(1, 1)
    assert grupo.usos == {UsoDaSugestao.USADA: 1}
    assert grupo.com_intervencao == Razao(1, 1)
    assert grupo.segundos_humanos_por_conversa == Razao(60, 1)
    assert grupo.conclusao == Razao(1, 1)
    assert grupo.abandono == Razao(0, 1)
    assert grupo.sem_desfecho == 0


def test_repeticao_nao_muda_contagem_nem_grupo() -> None:
    fatos = _conversa_completa(Fatos())
    assert _medir([*fatos, *fatos, *reversed(fatos)]) == _medir(fatos)


def test_grupo_sem_conversa_sai_indisponivel_e_nunca_zero() -> None:
    (recorte,) = _medir(_conversa_completa(Fatos())).recortes
    vazio = recorte.sem_sugestao
    for razao in (
        vazio.exibicao,
        vazio.aproveitamento,
        vazio.com_intervencao,
        vazio.segundos_humanos_por_conversa,
        vazio.conclusao,
        vazio.abandono,
    ):
        assert razao == INDISPONIVEL_SEM_BASE
        assert razao.valor is None


def test_fato_que_falta_e_nao_medido_e_nunca_zero() -> None:
    f = Fatos()
    fatos = [f("conversa_atribuida", 1), f("sugestao_elegivel", 1, sugestao=1)]
    (recorte,) = _medir(fatos).recortes
    grupo = recorte.com_sugestao
    assert grupo.exibicao == Razao(None, 1)
    assert grupo.aproveitamento == Razao(None, 1)
    assert grupo.com_intervencao == Razao(None, 1)
    assert grupo.segundos_humanos_por_conversa == INDISPONIVEL_SEM_BASE
    assert grupo.conclusao == INDISPONIVEL_SEM_BASE
    assert grupo.sem_desfecho == 1
    assert all(r.valor is None for r in (grupo.exibicao, grupo.com_intervencao, grupo.conclusao))


def test_no_grupo_sem_sugestao_exibicao_e_uso_nao_se_aplicam() -> None:
    f = Fatos()
    fatos = [
        f("conversa_atribuida", 1, grupo=SEM),
        f("sugestao_elegivel", 1, grupo=SEM, sugestao=1),
    ]
    (recorte,) = _medir(fatos).recortes
    assert recorte.sem_sugestao.sugestoes_elegiveis == 1
    assert recorte.sem_sugestao.exibicao.valor is None
    assert recorte.sem_sugestao.aproveitamento.valor is None


def test_aproveitamento_correto_nao_se_deduz_do_uso() -> None:
    (recorte,) = _medir(_conversa_completa(Fatos())).recortes
    assert recorte.com_sugestao.aproveitamento_correto == Razao(None, 1)
    assert recorte.com_sugestao.aproveitamento_correto.valor is None


def test_uso_vale_a_ultima_revisao_e_so_de_sugestao_elegivel() -> None:
    f = Fatos()
    fatos = [
        f("conversa_atribuida", 1),
        f("sugestao_elegivel", 1, sugestao=1),
        f("sugestao_elegivel", 1, sugestao=2),
        f("sugestao_revisada", 1, sugestao=1, uso="usada"),
        f("sugestao_revisada", 1, sugestao=1, uso="descartada"),
        # Sem o fato de elegibilidade, não entra no numerador (não passa de 100%).
        f("sugestao_revisada", 1, sugestao=3, uso="usada"),
    ]
    (recorte,) = _medir(fatos).recortes
    assert recorte.com_sugestao.aproveitamento == Razao(0, 2)
    assert recorte.com_sugestao.usos == {UsoDaSugestao.DESCARTADA: 1}


def test_tempo_so_conta_conversa_com_todo_o_tempo_medido() -> None:
    f = Fatos()
    fatos = [
        f("conversa_atribuida", 1),
        f("conversa_atribuida", 2),
        f("conversa_atribuida", 3),
        f("intervencao_humana", 1, segundos=30),
        f("intervencao_humana", 2, segundos=90),
        f("intervencao_humana", 2, segundos=None),
    ]
    (recorte,) = _medir(fatos).recortes
    assert recorte.com_sugestao.com_intervencao == Razao(2, 3)
    assert recorte.com_sugestao.segundos_humanos_por_conversa == Razao(30, 1)


def test_conversa_reaberta_vale_o_ultimo_desfecho() -> None:
    f = Fatos()
    fatos = [
        f("conversa_atribuida", 1),
        f("conversa_encerrada", 1, desfecho="abandonada", dia=1),
        f("conversa_encerrada", 1, desfecho="concluida", dia=2),
    ]
    (recorte,) = _medir(list(reversed(fatos))).recortes
    assert recorte.com_sugestao.conclusao == Razao(1, 1)
    assert recorte.com_sugestao.abandono == Razao(0, 1)


def test_versoes_diferentes_nao_se_misturam() -> None:
    f = Fatos()
    fatos = [
        f("conversa_atribuida", 1),
        f("conversa_atribuida", 2, versao="configuracao-0002"),
        f("conversa_atribuida", 3),
        f("conversa_encerrada", 3, versao="configuracao-0002", desfecho="concluida"),
    ]
    relatorio = _medir(fatos)
    assert [r.versoes.configuracao for r in relatorio.recortes] == [
        "configuracao-0001",
        "configuracao-0002",
    ]
    assert [r.com_sugestao.conversas for r in relatorio.recortes] == [1, 1]
    assert relatorio.conversas_com_versoes_misturadas == 1


def test_coorte_e_o_instante_da_atribuicao() -> None:
    f = Fatos()
    fatos = [
        f("conversa_atribuida", 1, dia=-1),
        f("conversa_encerrada", 1, dia=1, desfecho="concluida"),
        f("conversa_encerrada", 2, desfecho="concluida"),
        f("conversa_atribuida", 3, dia=2),
        f("conversa_encerrada", 3, dia=90, desfecho="concluida"),
    ]
    relatorio = _medir(fatos)
    (recorte,) = relatorio.recortes
    assert recorte.com_sugestao.conversas == 1
    assert recorte.com_sugestao.conclusao == Razao(1, 1)
    assert relatorio.conversas_sem_atribuicao == 1


def test_sem_fato_nenhum_nao_ha_recorte() -> None:
    assert _medir([]) == Relatorio((), 0, 0)


def test_fato_de_outra_conta_e_recusado() -> None:
    f = Fatos()
    with pytest.raises(ContaDivergente):
        _medir([f("conversa_atribuida", 1, conta="conta-bbbbbbbbbbbbbbbbr")])


def test_conversa_em_dois_grupos_nao_se_mede() -> None:
    f = Fatos()
    with pytest.raises(GrupoDivergente):
        _medir([f("conversa_atribuida", 1), f("conversa_atribuida", 1, grupo=SEM)])


def test_periodo_sem_fuso_e_recusado() -> None:
    with pytest.raises(ValueError, match="fuso"):
        medir(CONTA, [], desde=datetime(2027, 1, 1), ate=FIM)


def _reais(centavos: int) -> Money:
    return Money(centavos=centavos, moeda=Moeda.BRL)


def test_custo_expoe_total_e_denominador() -> None:
    f = Fatos()
    (recorte,) = _medir([f("conversa_atribuida", 1), f("conversa_atribuida", 2)]).recortes
    informados = CustosInformados(tecnico=_reais(101), humano=_reais(1000), pedidos=4)
    por_conversa = custo_por_conversa(recorte, informados)
    assert por_conversa.unidades == 2
    assert por_conversa.total == _reais(1101)
    assert por_conversa.tecnico_medio == _reais(51)
    assert por_conversa.humano_medio == _reais(500)
    assert por_conversa.total_medio == _reais(551)
    assert custo_por_pedido(informados).total_medio == _reais(275)


@pytest.mark.parametrize("pedidos", [None, 0])
def test_custo_por_pedido_sem_pedido_e_indisponivel(pedidos: int | None) -> None:
    informados = CustosInformados(tecnico=_reais(100), humano=_reais(100), pedidos=pedidos)
    custo = custo_por_pedido(informados)
    assert (custo.tecnico_medio, custo.humano_medio, custo.total_medio) == (None, None, None)


def test_custo_nao_medido_nao_vira_zero() -> None:
    custo = custo_por_pedido(CustosInformados(tecnico=_reais(100), humano=None, pedidos=1))
    assert custo.tecnico_medio == _reais(100)
    assert custo.humano_medio is None
    assert custo.total is None and custo.total_medio is None


def test_custo_negativo_e_recusado() -> None:
    with pytest.raises(ValidationError):
        CustosInformados(tecnico=_reais(-1), humano=None, pedidos=None)


def _recorte_de_amostra(dias: int) -> Any:
    f = Fatos()
    fatos = [
        f("conversa_atribuida", 1),
        f("sugestao_elegivel", 1, sugestao=1),
        f("conversa_atribuida", 2, grupo=SEM, dia=dias),
    ]
    (recorte,) = _medir(fatos).recortes
    assert recorte.dias == dias
    return recorte


def test_amostra_sem_parametros_fica_pendente() -> None:
    assert situacao_da_amostra(_recorte_de_amostra(20), None) is SituacaoDaAmostra.PENDENTE


@pytest.mark.parametrize(
    ("dias", "conversas", "sugestoes", "situacao"),
    [
        (14, 1, 1, SituacaoDaAmostra.SUFICIENTE),
        (13, 1, 1, SituacaoDaAmostra.INSUFICIENTE),
        (14, 2, 1, SituacaoDaAmostra.INSUFICIENTE),
        (14, 1, 2, SituacaoDaAmostra.INSUFICIENTE),
    ],
)
def test_amostra_insuficiente_nao_passa(
    dias: int, conversas: int, sugestoes: int, situacao: SituacaoDaAmostra
) -> None:
    minimo = MinimoDeAmostra(conversas_por_grupo=conversas, sugestoes_elegiveis=sugestoes, dias=14)
    assert situacao_da_amostra(_recorte_de_amostra(dias), minimo) is situacao


def test_janela_minima_nao_fica_abaixo_de_14_dias() -> None:
    with pytest.raises(ValidationError):
        MinimoDeAmostra(conversas_por_grupo=1, sugestoes_elegiveis=1, dias=13)
