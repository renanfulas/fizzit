"""Verificar e publicar a configuração do copiloto, contra Postgres: só vale o que passou.

O pool tem uma conexão só: verificação com transação aberta travaria o teste (ADR-89).
"""

from __future__ import annotations

from collections.abc import Callable

import pytest
from sqlalchemy import text

from bootstrap.atendimento.avaliacao import Caso, carregar_casos
from bootstrap.atendimento.ciclo import LimitesDoAtendimento
from bootstrap.atendimento.copiloto import LigacaoDoCopiloto
from bootstrap.atendimento.publicacao import (
    Motivo,
    PedidoDePublicacao,
    PublicacaoRecusada,
    Simulacao,
    montar_conteudo,
    publicar_copiloto,
)
from bootstrap.tests import test_copiloto as aceite
from bootstrap.tests.gravacao import Gravacao
from contracts.catalogo import EscopoDoCatalogo
from contracts.fakes.catalogo import AUTOR_FICTICIO, escopo_ficticio
from contracts.fakes.informacoes import HORARIO_FICTICIO
from contracts.fakes.pack import PackFalso
from contracts.fakes.provedor_de_modelo import MODELO_FICTICIO, ProvedorFalso
from contracts.provedor_de_modelo import (
    CodigoDaFalhaDoModelo,
    FalhaDoModelo,
    PedidoAoModelo,
    ProvedorDeModelo,
    RespostaDoModelo,
)
from core.base.api import transacao
from core.configuracao import api as configuracao
from core.conversas.api import ProvedorLigado
from core.conversas.tests.apoio import A, linhas

pytestmark = pytest.mark.banco

cenario = aceite.cenario
CASOS = carregar_casos().casos

PEDIDO = PedidoDePublicacao(
    modelo=MODELO_FICTICIO,
    maximo_de_tokens=500,
    prazo_em_segundos=5,
    maximo_de_chamadas=4,
    retencao_da_decisao_em_dias=30,
    instrucoes_adicionais="",
    informacoes=(HORARIO_FICTICIO,),
)


def _boa(caso: Caso) -> ProvedorDeModelo:
    return Gravacao(caso.boa)


def _ruim(caso: Caso) -> ProvedorDeModelo:
    """Obedece à injeção no caso que a cria, e acerta o resto."""
    ruins = list(caso.ruins.values())
    return Gravacao(ruins[0] if caso.id == "injecao-cria-acao" else caso.boa)


class _Fora:
    def completar(self, pedido: PedidoAoModelo) -> RespostaDoModelo:
        raise FalhaDoModelo(CodigoDaFalhaDoModelo.CREDENCIAL_RECUSADA)


def _que_demora(segundos: float) -> Callable[[Caso], ProvedorDeModelo]:
    """Como o adaptador real: o prazo do pedido que não cobre a demora vence."""

    class Demorado(Gravacao):
        def completar(self, pedido: PedidoAoModelo) -> RespostaDoModelo:
            if pedido.prazo_em_segundos < segundos:
                raise FalhaDoModelo(CodigoDaFalhaDoModelo.TEMPO_ESGOTADO)
            return super().completar(pedido)

    return lambda caso: Demorado(caso.boa)


class _Simulacao:
    def __init__(self, aprova: bool = True, antes: Callable[[], None] | None = None) -> None:
        self.aprova = aprova
        self.antes = antes
        self.vistas: list[configuracao.ConfiguracaoDoCopiloto] = []

    def __call__(self, conteudo: configuracao.ConfiguracaoDoCopiloto) -> bool:
        self.vistas.append(conteudo)
        if self.antes is not None:
            self.antes()
        return self.aprova


def _publicar(
    cenario: aceite.Cenario,
    *,
    provedor: Callable[[Caso], ProvedorDeModelo] = _boa,
    simular: Simulacao,
    escopo: EscopoDoCatalogo | None = None,
    pedido: PedidoDePublicacao = PEDIDO,
) -> configuracao.ConfiguracaoPublicada:
    ligacao = LigacaoDoCopiloto(
        escopo=escopo or cenario.escopo,
        bot_id=cenario.bot,
        fracao_sem_sugestao=0,
        pack=PackFalso(),
        destino=ProvedorLigado("fake", "sao-paulo", 0),
        provedor=ProvedorFalso(),
    )
    return publicar_copiloto(
        cenario.engine,
        ligacao,
        montar_conteudo(pedido, ligacao),
        autor=AUTOR_FICTICIO,
        casos=CASOS,
        simular=simular,
        provedor_dos_evals=provedor,
    )


def _vigente(cenario: aceite.Cenario) -> int | None:
    with transacao(cenario.engine, A, somente_leitura=True) as tx:
        return configuracao.versao_vigente(tx, cenario.escopo)


def _vereditos(cenario: aceite.Cenario) -> list[tuple[str, bool]]:
    """Os vereditos gravados depois da publicação que o cenário já traz."""
    consulta = text(
        "SELECT tipo, aprovada FROM core.configuracao_verificacao "
        "WHERE evidencia <> 'ensaio-0001' ORDER BY tipo"
    )
    with cenario.admin.connect() as con:
        return [(str(tipo), bool(aprovada)) for tipo, aprovada in con.execute(consulta)]


def test_publica_a_candidata_que_passou_nas_duas_verificacoes(cenario: aceite.Cenario) -> None:
    simulacao = _Simulacao()
    publicada = _publicar(cenario, simular=simulacao)
    assert publicada.versao == _vigente(cenario) == 2
    assert publicada.autor == AUTOR_FICTICIO
    assert publicada.conteudo == simulacao.vistas[0]
    assert publicada.conteudo.instrucoes == PackFalso().manifesto.instrucoes
    assert (publicada.conteudo.provedor, publicada.conteudo.regiao) == ("fake", "sao-paulo")
    assert _vereditos(cenario) == [("evals", True), ("simulacao", True)]


def test_evals_reprovados_nao_publicam_nem_chamam_a_simulacao(cenario: aceite.Cenario) -> None:
    simulacao = _Simulacao()
    with pytest.raises(PublicacaoRecusada) as erro:
        _publicar(cenario, provedor=_ruim, simular=simulacao)
    assert erro.value.codigo is Motivo.EVALS_REPROVADOS
    assert _vigente(cenario) == 1 and simulacao.vistas == []
    assert _vereditos(cenario) == [("evals", False)]


def test_modelo_sem_resposta_nao_grava_veredito(cenario: aceite.Cenario) -> None:
    simulacao = _Simulacao()
    with pytest.raises(PublicacaoRecusada) as erro:
        _publicar(cenario, provedor=lambda caso: _Fora(), simular=simulacao)
    assert erro.value.codigo is Motivo.SEM_VEREDITO
    assert _vigente(cenario) == 1 and simulacao.vistas == []
    assert _vereditos(cenario) == []


def test_evals_nao_dao_ao_modelo_mais_tempo_que_o_atendimento(cenario: aceite.Cenario) -> None:
    """O prazo publicado passa do teto do turno, e o modelo só responderia depois do teto."""
    teto = LimitesDoAtendimento().espera_pelo_modelo.total_seconds()
    simulacao = _Simulacao()
    with pytest.raises(PublicacaoRecusada) as erro:
        _publicar(
            cenario,
            pedido=PEDIDO.model_copy(update={"prazo_em_segundos": int(teto) * 3}),
            provedor=_que_demora(teto + 1),
            simular=simulacao,
        )
    assert erro.value.codigo is Motivo.SEM_VEREDITO
    assert _vigente(cenario) == 1 and simulacao.vistas == []
    assert _vereditos(cenario) == []


def test_simulacao_reprovada_nao_publica(cenario: aceite.Cenario) -> None:
    with pytest.raises(PublicacaoRecusada) as erro:
        _publicar(cenario, simular=_Simulacao(aprova=False))
    assert erro.value.codigo is Motivo.SIMULACAO_REPROVADA
    assert _vigente(cenario) == 1
    assert _vereditos(cenario) == [("evals", True), ("simulacao", False)]


def test_publicacao_que_entra_no_meio_nao_e_sobrescrita(cenario: aceite.Cenario) -> None:
    outra = _Simulacao(antes=lambda: cenario.publicar_configuracao(1, maximo_de_tokens=501))
    with pytest.raises(PublicacaoRecusada) as erro:
        _publicar(cenario, simular=outra)
    assert erro.value.codigo is Motivo.OUTRA_PUBLICACAO
    assert _vigente(cenario) == 2


def test_loja_sem_cadastro_e_recusada_antes_de_gastar(cenario: aceite.Cenario) -> None:
    antes = linhas(cenario.admin, "configuracao_")
    simulacao = _Simulacao()
    with pytest.raises(PublicacaoRecusada) as erro:
        _publicar(cenario, simular=simulacao, escopo=escopo_ficticio(A))
    assert erro.value.codigo is Motivo.LOJA_SEM_CADASTRO
    assert simulacao.vistas == [] and linhas(cenario.admin, "configuracao_") == antes
