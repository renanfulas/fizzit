"""Da planilha ao catálogo publicado, pelo processo do atendimento (ADR-132). Google falso, dados
fictícios."""

from __future__ import annotations

import json
import logging
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from banco_teste import BancoIsolado
from sqlalchemy import Engine, text

from bootstrap.atendimento import __main__ as comando
from bootstrap.atendimento import catalogos, saida, servir
from bootstrap.atendimento.alertas import AlertaExterno
from bootstrap.atendimento.configuracao import (
    CatalogoDaLoja,
    ConfiguracaoDoAtendimento,
    SegredoAusente,
    segredos_da_planilha,
)
from bootstrap.catalogo import sincronizar_catalogo
from bootstrap.tests.apoio import CONTA_A, CONTA_B, Instalacao
from connectors.google_sheets.client import Resposta
from connectors.google_sheets.tests import simulado
from contracts.catalogo import (
    CargaDeCatalogo,
    EscopoDoCatalogo,
    FiltroDeCatalogo,
    PaginaDeCatalogo,
    VersaoObsoleta,
)
from contracts.fakes.catalogo import AUTOR_FICTICIO, carga_ficticia, item_ficticio
from controle.api import gerar_id_de_conta
from core.base.api import transacao
from core.catalogo import api as catalogo
from core.catalogo.tests.apoio import novos_escopos

REF = "env:FIZZIT_PLANILHA_TESTE"
MARCA, LOJA = str(uuid.UUID(int=1)), str(uuid.UUID(int=2))
BOA = simulado.planilha(simulado.SUCO, simulado.TORTA_P, simulado.TORTA_G)
COM_ERRO = simulado.planilha(simulado.SUCO, ("P", "Torta pequena", "a combinar", "disponível"))


def _catalogo(conta: str = CONTA_A, marca: str = MARCA, loja: str = LOJA) -> CatalogoDaLoja:
    return CatalogoDaLoja.model_validate(
        {
            "conta": conta,
            "marca": marca,
            "loja": loja,
            "planilha": simulado.CONFIGURACAO,
            "credencial_ref": REF,
        }
    )


def _credencial() -> str:
    """O JSON como o Google o entrega, com a chave de teste."""
    return json.dumps(
        {
            "type": "service_account",
            "client_email": simulado.EMAIL,
            "private_key": simulado.chave_em_texto(),
        }
    )


class _Google:
    """Google falso cuja planilha muda entre uma leitura e outra."""

    def __init__(self, corpo: bytes = BOA) -> None:
        self.corpo = corpo
        self.status = 200

    def __call__(self, pedido: Any, prazo: float) -> Resposta:
        na_planilha = None if self.status == 200 else (lambda: Resposta(self.status, b""))
        return simulado.GoogleSimulado(self.corpo, na_planilha=na_planilha)(pedido, prazo)


class _Relogio:
    def __init__(self) -> None:
        self.agora = datetime(2027, 1, 1, tzinfo=UTC)

    def __call__(self) -> datetime:
        return self.agora

    def passar(self, minutos: int) -> None:
        self.agora += timedelta(minutes=minutos)


def _montar(
    engine: Engine,
) -> tuple[catalogos.SincroniaDosCatalogos, catalogos.CatalogoLigado, _Google, _Relogio]:
    escopo = novos_escopos(engine).norte
    google, relogio = _Google(), _Relogio()
    ligado = catalogos.ligar_catalogo(
        _catalogo(marca=escopo.marca.id, loja=escopo.loja.id),
        simulado.segredos(),
        enviar=google,
    )
    sincronia = catalogos.SincroniaDosCatalogos(
        engine, [ligado], coletor=lambda alerta: None, relogio=relogio
    )
    return sincronia, ligado, google, relogio


def _publicado(engine: Engine, escopo: EscopoDoCatalogo) -> tuple[int, int]:
    with transacao(engine, escopo.tenant_id, somente_leitura=True) as tx:
        pagina = catalogo.buscar(tx, escopo, FiltroDeCatalogo())
    assert isinstance(pagina, PaginaDeCatalogo)
    return pagina.versao, len(pagina.itens)


def _alertas(engine: Engine, ligado: catalogos.CatalogoLigado) -> list[str]:
    with transacao(engine, ligado.conta, somente_leitura=True) as tx:
        return list(
            tx.execute(
                text("SELECT motivo FROM core.efeitos_alerta WHERE referencia = :l ORDER BY id"),
                {"l": ligado.loja},
            ).scalars()
        )


@pytest.mark.banco
def test_a_planilha_vira_catalogo_e_so_republica_quando_muda(engine_app: Engine) -> None:
    sincronia, ligado, google, _ = _montar(engine_app)

    sincronia.sincronizar(ligado)
    sincronia.sincronizar(ligado)
    assert _publicado(engine_app, ligado.escopo) == (1, 3)

    google.corpo = simulado.planilha(simulado.SUCO)
    sincronia.sincronizar(ligado)
    assert _publicado(engine_app, ligado.escopo) == (2, 1)
    assert _alertas(engine_app, ligado) == []


@pytest.mark.banco
def test_planilha_com_erro_mantem_o_catalogo_e_avisa_se_durar(
    engine_app: Engine, caplog: pytest.LogCaptureFixture
) -> None:
    sincronia, ligado, google, relogio = _montar(engine_app)
    sincronia.sincronizar(ligado)
    google.corpo = COM_ERRO

    sincronia.sincronizar(ligado)
    assert _alertas(engine_app, ligado) == []  # quem está editando ainda pode terminar a linha

    relogio.passar(6)
    with caplog.at_level(logging.INFO, logger="fizzit"):
        sincronia.sincronizar(ligado)
        relogio.passar(2)
        sincronia.sincronizar(ligado)
    assert _alertas(engine_app, ligado) == ["catalogo_recusado"]
    assert _publicado(engine_app, ligado.escopo) == (1, 3)
    assert caplog.text.count("linha=4 campo=preco motivo=invalido") == 1
    assert "a combinar" not in caplog.text and "Torta" not in caplog.text


@pytest.mark.banco
def test_erro_corrigido_a_tempo_nao_avisa(engine_app: Engine) -> None:
    sincronia, ligado, google, relogio = _montar(engine_app)
    google.corpo = COM_ERRO
    sincronia.sincronizar(ligado)
    google.corpo = BOA
    relogio.passar(2)
    sincronia.sincronizar(ligado)
    google.corpo = COM_ERRO
    relogio.passar(30)
    sincronia.sincronizar(ligado)  # problema novo: a tolerância conta de novo
    assert _alertas(engine_app, ligado) == []


@pytest.mark.banco
def test_planilha_sem_acesso_avisa_ja(engine_app: Engine) -> None:
    sincronia, ligado, google, _ = _montar(engine_app)
    google.status = 403
    sincronia.sincronizar(ligado)
    assert _alertas(engine_app, ligado) == ["catalogo_indisponivel"]


@pytest.mark.banco
def test_falha_passageira_so_avisa_se_durar(engine_app: Engine) -> None:
    sincronia, ligado, google, relogio = _montar(engine_app)
    google.status = 503
    sincronia.sincronizar(ligado)
    relogio.passar(10)
    sincronia.sincronizar(ligado)
    assert _alertas(engine_app, ligado) == []
    relogio.passar(6)
    sincronia.sincronizar(ligado)
    assert _alertas(engine_app, ligado) == ["catalogo_indisponivel"]


@pytest.mark.banco
def test_o_alerta_gravado_e_o_que_o_atendimento_entrega(engine_app: Engine) -> None:
    sincronia, ligado, google, _ = _montar(engine_app)
    google.status = 403
    sincronia.sincronizar(ligado)
    with transacao(engine_app, ligado.conta, somente_leitura=True) as tx:
        linha = tx.execute(
            text("SELECT modulo, motivo FROM core.efeitos_alerta WHERE referencia = :l"),
            {"l": ligado.loja},
        ).one()
    alerta = AlertaExterno(uuid.uuid4(), ligado.conta, linha.modulo, linha.motivo, None)
    assert (alerta.modulo, alerta.motivo) == ("atendimento", "catalogo_indisponivel")


@pytest.mark.banco
def test_cadastrar_a_loja_duas_vezes_nao_duplica(engine_app: Engine) -> None:
    conta = gerar_id_de_conta()

    def cadastrar(*, mais_uma: bool = False) -> tuple[uuid.UUID, uuid.UUID]:
        return catalogos.cadastrar_loja(
            engine_app,
            conta,
            empresa="Empresa XXXX",
            marca="Marca",
            loja="Loja",
            fuso="America/Bahia",
            mais_uma=mais_uma,
        )

    par = cadastrar()
    with pytest.raises(catalogos.LojaJaCadastrada):
        cadastrar()
    outro = cadastrar(mais_uma=True)

    assert catalogos.lojas_cadastradas(engine_app, conta) == [par, outro]


@pytest.mark.banco
def test_loja_sem_cadastro_e_credencial_ausente_viram_alerta(engine_app: Engine) -> None:
    escopo = novos_escopos(engine_app).norte
    sem_cadastro = catalogos.ligar_catalogo(
        _catalogo(marca=escopo.marca.id, loja=str(uuid.uuid4())),
        simulado.segredos(),
        enviar=_Google(),
    )
    sem_credencial = catalogos.ligar_catalogo_sem_parar(
        _catalogo(marca=escopo.marca.id, loja=escopo.loja.id), {}
    )
    sincronia = catalogos.SincroniaDosCatalogos(
        engine_app, [sem_cadastro, sem_credencial], coletor=lambda alerta: None, relogio=_Relogio()
    )
    for ligado in (sem_cadastro, sem_credencial):
        sincronia.sincronizar(ligado)
        sincronia.sincronizar(ligado)
        assert _alertas(engine_app, ligado) == ["catalogo_indisponivel"]


@pytest.mark.banco
def test_o_comando_le_a_planilha_uma_vez(
    engine_app: Engine,
    banco_isolado: BancoIsolado,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    escopo = novos_escopos(engine_app).norte
    configuracao = {
        "celula": "celula-0001",
        "contas": [Instalacao(CONTA_A, "aaaa", 3001).configuracao().model_dump()],
        "catalogos": [_catalogo(marca=escopo.marca.id, loja=escopo.loja.id).model_dump()],
    }
    arquivo = tmp_path / "atendimento.json"
    arquivo.write_text(json.dumps(configuracao), encoding="utf-8")
    google = _Google()
    monkeypatch.setattr(catalogos, "enviar_http", google)
    monkeypatch.setattr(saida, "instalar", lambda: None)
    monkeypatch.setenv("FIZZIT_ATENDIMENTO_CONFIG", str(arquivo))
    monkeypatch.setenv("DATABASE_URL", banco_isolado.app_url)
    monkeypatch.setenv("FIZZIT_PLANILHA_TESTE", _credencial())

    with caplog.at_level(logging.INFO, logger="fizzit"):
        comando.main(["sincronizar-catalogo"])
        comando.main(["sincronizar-catalogo"])
        assert _publicado(engine_app, escopo) == (1, 3)
        with pytest.raises(SystemExit, match="--conta, --loja"):
            comando.main(["sincronizar-catalogo", "--forcar"])
        with pytest.raises(SystemExit, match="nenhum catálogo"):
            comando.main(["sincronizar-catalogo", "--conta", CONTA_B])
        comando.main(
            ["sincronizar-catalogo", "--forcar", "--conta", CONTA_A, "--loja", escopo.loja.id]
        )
        google.corpo = COM_ERRO
        with pytest.raises(SystemExit) as saiu:
            comando.main(["sincronizar-catalogo"])

    assert saiu.value.code == 1
    assert _publicado(engine_app, escopo) == (2, 3)
    assert "não mudou" in caplog.text and "campo=preco" in caplog.text


@pytest.mark.banco
def test_o_que_se_leu_antes_de_outra_publicacao_nao_entra(engine_app: Engine) -> None:
    escopo = novos_escopos(engine_app).norte

    class _FonteLenta:
        def ler(self) -> CargaDeCatalogo:
            # Outra leitura publica enquanto esta ainda está na rede.
            with transacao(engine_app, escopo.tenant_id) as tx:
                nova = carga_ficticia(escopo, item_ficticio("P", "Torta", 1200))
                catalogo.publicar(tx, nova, esperada=None, autor=AUTOR_FICTICIO)
            return carga_ficticia(escopo, item_ficticio("P", "Torta", 1100))

    atrasada = sincronizar_catalogo(engine_app, escopo, _FonteLenta())

    assert isinstance(atrasada, VersaoObsoleta)
    assert _publicado(engine_app, escopo) == (1, 1)


# --- Configuração e credencial, sem banco --------------------------------------------------------


def _configuracao(*catalogos_: dict[str, Any]) -> dict[str, Any]:
    instalacoes = (Instalacao(CONTA_A, "aaaa", 3001), Instalacao(CONTA_B, "bbbb", 3002))
    return {
        "celula": "celula-0001",
        "contas": [i.configuracao().model_dump() for i in instalacoes],
        "catalogos": list(catalogos_),
    }


def test_abas_diferentes_do_mesmo_arquivo_nao_separam_duas_empresas() -> None:
    outra = _catalogo(CONTA_B).model_dump()
    outra["planilha"]["aba"] = "Outra aba"
    with pytest.raises(ValueError, match="mesma planilha"):
        ConfiguracaoDoAtendimento.model_validate(_configuracao(_catalogo().model_dump(), outra))


def test_duas_lojas_com_planilhas_proprias_valem() -> None:
    outra = _catalogo(CONTA_B).model_dump()
    outra["planilha"]["id_da_planilha"] = "planilha-ficticia-0002"
    configurado = ConfiguracaoDoAtendimento.model_validate(
        _configuracao(_catalogo().model_dump(), outra)
    )
    assert [c.conta for c in configurado.catalogos] == [CONTA_A, CONTA_B]


@pytest.mark.parametrize(
    ("catalogos_", "motivo"),
    [
        ([_catalogo("conta-cccccccccccccccc0")], "não é atendida"),
        ([_catalogo(), _catalogo()], "duas planilhas"),
        ([_catalogo(), _catalogo(CONTA_B)], "mesma planilha"),
    ],
    ids=["conta-desconhecida", "loja-repetida", "planilha-de-duas-empresas"],
)
def test_catalogo_incoerente_e_recusado(catalogos_: list[CatalogoDaLoja], motivo: str) -> None:
    with pytest.raises(ValueError, match=motivo):
        ConfiguracaoDoAtendimento.model_validate(
            _configuracao(*(c.model_dump() for c in catalogos_))
        )


@pytest.mark.parametrize("loja", ["loja-norte", str(uuid.UUID(int=10)).upper()])
def test_loja_fora_da_forma_do_cadastro_e_recusada(loja: str) -> None:
    with pytest.raises(ValueError, match="cadastro"):
        _catalogo(loja=loja)


def test_forcar_em_loja_de_duas_marcas_exige_a_marca(tmp_path: Path) -> None:
    outra_marca = str(uuid.UUID(int=3))
    arquivo = tmp_path / "atendimento.json"
    arquivo.write_text(
        json.dumps(
            _configuracao(_catalogo().model_dump(), _catalogo(marca=outra_marca).model_dump())
        ),
        encoding="utf-8",
    )
    ambiente = {"FIZZIT_ATENDIMENTO_CONFIG": str(arquivo)}

    with pytest.raises(SystemExit, match="--marca"):
        servir.sincronizar_agora(ambiente, forcar=True, conta=CONTA_A, loja=LOJA)
    # Com a marca, a recusa passa: o que falta agora é a credencial deste ambiente vazio.
    with pytest.raises(SegredoAusente):
        servir.sincronizar_agora(ambiente, forcar=True, conta=CONTA_A, loja=LOJA, marca=MARCA)


def test_a_credencial_e_o_json_que_o_google_entrega() -> None:
    segredos = segredos_da_planilha(_catalogo(), {"FIZZIT_PLANILHA_TESTE": _credencial()})
    assert segredos.email_da_conta.get_secret_value() == simulado.EMAIL


@pytest.mark.parametrize(
    "conteudo",
    [
        "segredo-ficticio sem json",
        '["segredo-ficticio"]',
        '{"private_key": "segredo-ficticio"}',
        '{"client_email": "leitor@example.com", "private_key": "segredo-ficticio"}',
    ],
)
def test_credencial_invalida_nao_mostra_o_conteudo(conteudo: str) -> None:
    with pytest.raises(SegredoAusente) as erro:
        segredos_da_planilha(_catalogo(), {"FIZZIT_PLANILHA_TESTE": conteudo})
    assert erro.value.campo == REF
    assert erro.value.__context__ is None and "segredo-ficticio" not in str(erro.value)
