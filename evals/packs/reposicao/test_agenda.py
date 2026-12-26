"""Cenários de referência para os avisos de reposição da equipe."""

from __future__ import annotations

import json
import sys
from datetime import UTC, datetime, time, timedelta
from pathlib import Path

import pytest
from pydantic import TypeAdapter, ValidationError

from .__main__ import main
from .agenda import Evento, Lembrete, Loja, calcular_agenda

SEXTA = datetime(2026, 12, 18, 17, tzinfo=UTC)
SEGUNDA = datetime(2026, 12, 21, 11, tzinfo=UTC)
EXEMPLO = Path(__file__).with_name("exemplo.json")


def _fato(tipo: str, em: datetime = SEXTA, falta: str = "f1") -> Evento:
    return Evento.model_validate({"produto": "P", "falta": falta, "tipo": tipo, "em": em})


def _loja(
    *eventos: Evento,
    tenant: str = "empresa-aaaa",
    loja: str = "norte",
    critico: bool = False,
    fuso: str = "America/Sao_Paulo",
) -> Loja:
    return Loja(
        tenant_id=tenant,
        loja_id=loja,
        fuso=fuso,
        dia_compra=0,
        hora_compra=time(8),
        criticos=("P",) if critico else (),
        eventos=eventos,
    )


@pytest.mark.parametrize(
    ("inicio", "esperado"),
    [
        (SEXTA, SEGUNDA),
        (SEGUNDA - timedelta(seconds=1), SEGUNDA),
        (SEGUNDA, SEGUNDA),
        (SEGUNDA + timedelta(seconds=1), SEGUNDA + timedelta(days=7)),
    ],
)
def test_proxima_janela_de_compras_no_fuso_da_loja(inicio: datetime, esperado: datetime) -> None:
    loja = _loja(_fato("esgotou", inicio))
    (aviso,) = calcular_agenda([loja], ate=inicio)
    assert aviso.previsto_em == esperado
    assert aviso.previsto_em.tzinfo is UTC
    assert aviso.motivo == "comprar"


def test_isola_contas_e_lojas_com_os_mesmos_codigos_e_faltas() -> None:
    falta = _fato("esgotou")
    lojas = [
        _loja(falta, _fato("voltou")),
        _loja(falta, tenant="empresa-bbbb", critico=True),
        _loja(falta, loja="sul", fuso="America/Manaus"),
    ]
    agora, depois = calcular_agenda(lojas, ate=SEXTA)
    assert (agora.tenant_id, agora.loja_id, agora.previsto_em) == ("empresa-bbbb", "norte", SEXTA)
    assert (depois.tenant_id, depois.loja_id) == ("empresa-aaaa", "sul")
    assert depois.previsto_em == SEGUNDA + timedelta(hours=1)


def test_compra_substitui_aviso_anterior_sem_depender_da_ordem_ou_repeticao() -> None:
    hora = SEXTA + timedelta(hours=1)
    compra = _fato("comprou", hora)
    falta = _fato("esgotou")
    loja = _loja(compra, falta, compra, falta, _fato("comprou", SEGUNDA), _fato("avisou_compra"))
    assert calcular_agenda([loja], ate=SEXTA) == []
    assert calcular_agenda([loja], ate=SEGUNDA) == [
        Lembrete(
            tenant_id="empresa-aaaa",
            loja_id="norte",
            produto="P",
            falta="f1",
            motivo="conferir_entrega",
            previsto_em=hora + timedelta(days=1),
        )
    ]


@pytest.mark.parametrize("final", ["voltou", "encerrou"])
def test_fecha_a_falta_sem_reabrir_por_replay_ou_compra_atrasada(final: str) -> None:
    fim = SEXTA + timedelta(minutes=1)
    loja = _loja(
        _fato("esgotou"),
        _fato(final, fim),
        _fato("esgotou", fim + timedelta(minutes=1)),
        _fato("comprou", SEGUNDA),
    )
    assert len(calcular_agenda([loja], ate=SEXTA)) == 1
    assert calcular_agenda([loja], ate=SEGUNDA) == []


def test_nova_falta_nao_herda_avisos_da_anterior() -> None:
    loja = _loja(
        _fato("esgotou"),
        _fato("voltou", SEXTA + timedelta(hours=1)),
        _fato("esgotou", SEGUNDA, "f2"),
        _fato("avisou_compra", SEGUNDA),
        _fato("voltou", SEGUNDA),
    )
    (aviso,) = calcular_agenda([loja], ate=SEGUNDA)
    assert (aviso.falta, aviso.motivo) == ("f2", "comprar")


def test_compra_e_encerramento_simultaneos_nao_geram_conferencia() -> None:
    eventos = [_fato("comprou"), _fato("voltou"), _fato("esgotou")]
    for ordem in (eventos, list(reversed(eventos))):
        assert calcular_agenda([_loja(*ordem)], ate=SEXTA) == []


@pytest.mark.parametrize(
    ("compra", "entrega"),
    [
        ("2026-03-07T12:00:00-05:00", "2026-03-08T12:00:00-04:00"),
        ("2026-03-07T02:30:00-05:00", "2026-03-08T03:30:00-04:00"),
        ("2026-10-31T01:30:00-04:00", "2026-11-01T01:30:00-04:00"),
    ],
)
def test_dia_seguinte_obedece_ao_relogio_local(compra: str, entrega: str) -> None:
    hora = datetime.fromisoformat(compra)
    loja = _loja(_fato("esgotou", hora), _fato("comprou", hora), fuso="America/New_York")
    (aviso,) = calcular_agenda([loja], ate=hora)
    assert aviso.previsto_em == datetime.fromisoformat(entrega)


def test_adiamento_e_por_etapa_e_nao_duplica_o_aviso() -> None:
    compra = SEXTA + timedelta(hours=2)
    retorno = compra + timedelta(days=1)
    adiar = _fato("adiou_entrega", retorno)
    loja = _loja(
        _fato("esgotou"),
        _fato("avisou_compra"),
        _fato("adiou_compra", SEXTA),
        _fato("comprou", compra),
        _fato("avisou_entrega", retorno),
        adiar,
        adiar,
        _fato("adiou_compra", SEGUNDA),
        critico=True,
    )
    (primeiro,) = calcular_agenda([loja], ate=SEXTA)
    assert (primeiro.motivo, primeiro.previsto_em) == ("comprar", SEXTA + timedelta(days=1))
    (segundo,) = calcular_agenda([loja], ate=SEGUNDA)
    assert (segundo.motivo, segundo.previsto_em) == (
        "conferir_entrega",
        retorno + timedelta(days=1),
    )


def test_aviso_de_compra_nao_se_repete_e_ainda_aceita_compra() -> None:
    compra = SEXTA + timedelta(hours=1)
    loja = _loja(
        _fato("esgotou"),
        _fato("avisou_compra"),
        _fato("comprou", compra),
        _fato("avisou_compra", SEGUNDA),
        critico=True,
    )
    assert calcular_agenda([loja], ate=SEXTA) == []
    (entrega,) = calcular_agenda([loja], ate=SEGUNDA)
    assert entrega.previsto_em == compra + timedelta(days=1)


def test_falha_em_historico_incompleto_ou_ambiguo() -> None:
    falta = _fato("esgotou")
    with pytest.raises(ValueError, match="sem registro"):
        calcular_agenda([_loja(_fato("comprou"))], ate=SEXTA)
    with pytest.raises(ValueError, match="duas faltas"):
        calcular_agenda([_loja(falta, _fato("esgotou", falta="outra"))], ate=SEXTA)
    with pytest.raises(ValueError, match="duplicado"):
        calcular_agenda([_loja(falta), _loja(falta)], ate=SEXTA)


def test_rejeita_horarios_sem_fuso_e_zona_desconhecida() -> None:
    sem_fuso = SEXTA.replace(tzinfo=None)
    with pytest.raises(ValidationError):
        _fato("esgotou", sem_fuso)
    with pytest.raises(ValidationError):
        _loja(fuso="Zona/Inexistente")
    with pytest.raises(ValueError, match="sem fuso"):
        calcular_agenda([], ate=sem_fuso)


def test_exemplo_reproduz_duas_faltas_e_nao_olha_para_o_futuro() -> None:
    lojas = TypeAdapter(list[Loja]).validate_json(EXEMPLO.read_bytes())
    assert calcular_agenda(lojas, ate=SEXTA - timedelta(seconds=1)) == []
    assert [a.produto for a in calcular_agenda(lojas, ate=SEXTA)] == ["G", "P"]
    entrega, compra = calcular_agenda(lojas, ate=SEXTA + timedelta(hours=2))
    assert (entrega.motivo, entrega.previsto_em) == (
        "conferir_entrega",
        SEXTA + timedelta(hours=25),
    )
    assert (compra.motivo, compra.previsto_em) == ("comprar", SEGUNDA)
    assert calcular_agenda(lojas, ate=SEGUNDA) == []


def test_comando_mostra_so_os_avisos_devidos(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setattr(
        sys, "argv", ["reposicao", str(EXEMPLO), "--em", SEXTA.isoformat(), "--vencidos"]
    )
    main()
    avisos = json.loads(capsys.readouterr().out)
    assert [aviso["produto"] for aviso in avisos] == ["G"]


def test_erro_do_comando_nao_imprime_conteudo(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    arquivo = tmp_path / "entrada.json"
    arquivo.write_text('[{"campo":"valor-ficticio"}]', encoding="utf-8")
    monkeypatch.setattr(sys, "argv", ["reposicao", str(arquivo), "--em", SEXTA.isoformat()])
    with pytest.raises(SystemExit) as erro:
        main()
    assert erro.value.code == 2
    saida = capsys.readouterr()
    assert not saida.out
    assert "valor-ficticio" not in saida.err
