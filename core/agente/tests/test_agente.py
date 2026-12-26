"""Aceite da C1.7: falha ou teto do modelo leva ao modo sem LLM ou a uma pessoa. Sem banco."""

from __future__ import annotations

import json
import threading
import time
from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
from typing import Any

import pytest

from contracts.catalogo import EscopoDoCatalogo, ItensConsultados, SemCatalogo
from contracts.examples.proposta import PROPOSTA
from contracts.fakes.catalogo import (
    AUTOR_FICTICIO,
    CatalogoFalso,
    carga_ficticia,
    escopo_ficticio,
)
from contracts.fakes.informacoes import HORARIO_FICTICIO, InformacoesFalsas
from contracts.fakes.pack import INTENCAO_DE_INFORMACAO, INTENCAO_DE_ITEM, PackFalso
from contracts.fakes.provedor_de_modelo import (
    CHAMADA_FICTICIA,
    MODELO_FICTICIO,
    PROPOSTA_FICTICIA,
    USO_FICTICIO,
    ProvedorFalso,
)
from contracts.ferramentas import FERRAMENTAS, ChamadaDeFerramenta
from contracts.pack import Encaminhamento, EntradaDoPack, Sugestao
from contracts.proposta import IntencaoProposta, ItemProposto, MotivoDePessoa, Proposta
from contracts.provedor_de_modelo import (
    CodigoDaFalhaDoModelo,
    FalaDoCliente,
    FalhaDoModelo,
    PedidoAoModelo,
    RespostaDaFerramenta,
    RespostaDoModelo,
)
from core.agente.api import (
    Agente,
    LimitesDoAgente,
    MotivoSemSugestao,
    RegrasDoTurno,
    ResultadoDoAgente,
    Saida,
)

ESCOPO = escopo_ficticio()
FALAS = (FalaDoCliente(texto="Quanto custa a torta grande?"),)
Codigo = CodigoDaFalhaDoModelo


def chamada(numero: int, nome: str = "buscar_itens", argumentos: str = "{}") -> ChamadaDeFerramenta:
    return ChamadaDeFerramenta(id=f"chamada-{numero:04d}", nome=nome, argumentos=argumentos)


def sobre(*candidatos: str) -> Proposta:
    item = ItemProposto(candidatos=candidatos)
    return Proposta(intencoes=(IntencaoProposta(nome=INTENCAO_DE_ITEM, itens=(item,)),))


class Tempo:
    def __init__(self) -> None:
        self.agora = 0.0

    def __call__(self) -> float:
        return self.agora


class ConsultaQueCai:
    def obter(self, escopo: EscopoDoCatalogo, ids: Sequence[str]) -> ItensConsultados | SemCatalogo:
        raise RuntimeError("fora do ar")

    def buscar(self, escopo: Any, filtro: Any, cursor: str | None = None) -> Any:
        raise RuntimeError("fora do ar")


def agente(provedor: Any, **mudancas: Any) -> Agente:
    catalogo = CatalogoFalso([ESCOPO])
    catalogo.publicacao.publicar(carga_ficticia(ESCOPO), esperada=None, autor=AUTOR_FICTICIO)
    partes: dict[str, Any] = {
        "provedor": provedor,
        "catalogo": catalogo.consulta,
        "informacoes": InformacoesFalsas({ESCOPO: [HORARIO_FICTICIO]}),
        "pack": PackFalso(),
        "limites": LimitesDoAgente(),
    }
    return Agente(**{**partes, **mudancas})


def regras(**mudancas: Any) -> RegrasDoTurno:
    campos: dict[str, Any] = {
        "escopo": ESCOPO,
        "modelo": MODELO_FICTICIO,
        "instrucoes": "Regras publicadas.",
        "maximo_de_tokens": 500,
        "prazo_em_segundos": 5.0,
        "maximo_de_chamadas": 4,
    }
    return RegrasDoTurno(**{**campos, **mudancas})


def propor(provedor: Any, **mudancas: Any) -> ResultadoDoAgente:
    return agente(provedor, **mudancas).propor(regras(), FALAS)


# --- Caminho feliz -------------------------------------------------------------------------------


def test_proposta_vira_sugestao_com_o_preco_do_catalogo() -> None:
    provedor = ProvedorFalso((CHAMADA_FICTICIA,), PROPOSTA_FICTICIA)
    saida = propor(provedor)
    assert saida.saida is Saida.SUGESTAO and saida.motivo is None and saida.falha is None
    assert isinstance(saida.resposta, Sugestao) and "R$ 22,00" in saida.resposta.texto
    assert saida.itens is not None and saida.itens.versao == 1
    assert saida.uso is not None and saida.uso.entrada == 2 * USO_FICTICIO.entrada
    primeiro, segundo = provedor.pedidos
    assert primeiro.instrucoes == "Regras publicadas." and primeiro.ferramentas == FERRAMENTAS
    assert primeiro.mensagens == FALAS
    resposta = segundo.mensagens[-1]
    assert isinstance(resposta, RespostaDaFerramenta) and not resposta.erro
    assert "preco" not in resposta.conteudo and "2200" not in resposta.conteudo


def test_repr_do_resultado_nao_mostra_conteudo() -> None:
    texto = repr(propor(ProvedorFalso(PROPOSTA_FICTICIA)))
    assert "torta" not in texto.lower() and "R$" not in texto


# --- Falha do modelo -----------------------------------------------------------------------------


@pytest.mark.parametrize("codigo", list(Codigo))
def test_toda_falha_do_modelo_tem_saida(codigo: CodigoDaFalhaDoModelo) -> None:
    saida = propor(ProvedorFalso(codigo))
    pessoa = codigo in (Codigo.RECUSA, Codigo.SAIDA_INVALIDA)
    assert saida.saida is (Saida.PESSOA if pessoa else Saida.SEM_LLM)
    assert saida.falha is codigo and saida.motivo is MotivoSemSugestao.FALHA_DO_MODELO
    assert saida.resposta is None and saida.proposta is None


def test_excecao_fora_do_contrato_vira_modo_sem_llm() -> None:
    class Quebrado:
        def completar(self, pedido: PedidoAoModelo) -> RespostaDoModelo:
            raise RuntimeError("MARCADOR")

    saida = propor(Quebrado())
    assert (saida.saida, saida.falha) == (Saida.SEM_LLM, Codigo.INDISPONIVEL)
    assert "MARCADOR" not in repr(saida)


def test_provedor_que_ignora_o_prazo_e_abandonado() -> None:
    solto = threading.Event()

    class Preso:
        def completar(self, pedido: PedidoAoModelo) -> RespostaDoModelo:
            solto.wait(10)
            raise RuntimeError

    inicio = time.monotonic()
    saida = agente(Preso(), limites=LimitesDoAgente(folga_do_provedor=0.05)).propor(
        regras(prazo_em_segundos=0.05), FALAS
    )
    assert time.monotonic() - inicio < 5
    solto.set()
    assert (saida.saida, saida.falha) == (Saida.SEM_LLM, Codigo.TEMPO_ESGOTADO)


def test_o_prazo_e_do_turno_inteiro() -> None:
    tempo = Tempo()

    class Demorado(ProvedorFalso):
        def completar(self, pedido: PedidoAoModelo) -> RespostaDoModelo:
            tempo.agora += 3
            return super().completar(pedido)

    provedor = Demorado((chamada(1),), (chamada(2),), PROPOSTA_FICTICIA)
    saida = agente(provedor, relogio=tempo).propor(regras(), FALAS)
    assert (saida.saida, saida.falha) == (Saida.SEM_LLM, Codigo.TEMPO_ESGOTADO)
    assert [p.prazo_em_segundos for p in provedor.pedidos] == [5, 2]


def test_prazo_vencido_no_meio_das_tools_nao_consulta_a_proxima() -> None:
    tempo, buscas = Tempo(), []

    class Lenta(ConsultaQueCai):
        def buscar(self, escopo: Any, filtro: Any, cursor: str | None = None) -> Any:
            buscas.append(tempo.agora)
            tempo.agora += 3
            return super().buscar(escopo, filtro, cursor)

    provedor = ProvedorFalso((chamada(1), chamada(2), chamada(3)), PROPOSTA_FICTICIA)
    saida = agente(provedor, relogio=tempo, catalogo=Lenta()).propor(regras(), FALAS)
    assert (saida.saida, saida.falha) == (Saida.SEM_LLM, Codigo.TEMPO_ESGOTADO)
    assert buscas == [0, 3] and len(provedor.pedidos) == 1


def test_limite_do_turno_encurta_o_prazo_da_configuracao() -> None:
    provedor = ProvedorFalso(PROPOSTA_FICTICIA)
    agente(provedor, relogio=Tempo()).propor(regras(), FALAS, limite_em_segundos=2)
    assert provedor.pedidos[0].prazo_em_segundos == 2


# --- Tetos ---------------------------------------------------------------------------------------


def test_teto_de_chamadas_leva_a_uma_pessoa() -> None:
    provedor = ProvedorFalso((chamada(1), chamada(2)), (chamada(3), chamada(4), chamada(5)))
    saida = propor(provedor)
    assert saida.saida is Saida.PESSOA and saida.motivo is MotivoSemSugestao.TETO_DE_CHAMADAS
    assert len(provedor.pedidos) == 2


def test_modelo_desligado_ou_sem_verba_nao_e_chamado() -> None:
    def quebrada() -> bool:
        raise RuntimeError

    consultas: list[Callable[[], bool]] = [lambda: False, quebrada]
    for ligado in consultas:
        provedor = ProvedorFalso()
        saida = propor(provedor, modelo_ligado=ligado)
        assert saida.saida is Saida.SEM_LLM and saida.motivo is MotivoSemSugestao.MODELO_DESLIGADO
        assert provedor.pedidos == []


def test_disjuntor_para_de_chamar_o_provedor_e_volta_depois_da_pausa() -> None:
    tempo = Tempo()
    provedor = ProvedorFalso(*[Codigo.INDISPONIVEL] * 3, Codigo.INDISPONIVEL, PROPOSTA_FICTICIA)
    alvo = agente(provedor, relogio=tempo, limites=LimitesDoAgente(falhas=3, pausa_em_segundos=30))
    for _ in range(3):
        alvo.propor(regras(), FALAS)
    aberto = alvo.propor(regras(), FALAS)
    assert len(provedor.pedidos) == 3
    assert (aberto.saida, aberto.motivo) == (Saida.SEM_LLM, MotivoSemSugestao.DISJUNTOR_ABERTO)
    tempo.agora = 31
    alvo.propor(regras(), FALAS)  # o ensaio falha e abre de novo
    assert alvo.propor(regras(), FALAS).motivo is MotivoSemSugestao.DISJUNTOR_ABERTO
    tempo.agora = 62
    assert alvo.propor(regras(), FALAS).saida is Saida.SUGESTAO


def test_disjuntor_vale_para_turnos_simultaneos() -> None:
    """Quem já estava no provedor termina; depois disso ninguém chama, e um só ensaia a volta."""
    simultaneos = 4
    tempo, trava = Tempo(), threading.Lock()
    juntos = threading.Barrier(simultaneos)
    chamadas: list[bool] = []

    class ForaDoAr(ProvedorFalso):
        def completar(self, pedido: PedidoAoModelo) -> RespostaDoModelo:
            with trava:
                chamadas.append(fora_do_ar)
            if fora_do_ar:
                juntos.wait(5)
                raise FalhaDoModelo(Codigo.INDISPONIVEL)
            return RespostaDoModelo(
                modelo=pedido.modelo, uso=USO_FICTICIO, proposta=PROPOSTA_FICTICIA
            )

    def todos() -> list[ResultadoDoAgente]:
        with ThreadPoolExecutor(simultaneos) as threads:
            turnos = [threads.submit(alvo.propor, regras(), FALAS) for _ in range(simultaneos)]
            return [turno.result(10) for turno in turnos]

    fora_do_ar = True
    alvo = agente(
        ForaDoAr(), relogio=tempo, limites=LimitesDoAgente(falhas=3, pausa_em_segundos=30)
    )
    assert {r.motivo for r in todos()} == {MotivoSemSugestao.FALHA_DO_MODELO}
    assert {r.motivo for r in todos()} == {MotivoSemSugestao.DISJUNTOR_ABERTO}
    assert len(chamadas) == simultaneos

    # Depois da pausa, com o provedor ainda fora, um só ensaia a volta.
    tempo.agora, juntos = 31, threading.Barrier(1)
    assert (
        sorted(r.motivo for r in todos() if r.motivo).count(MotivoSemSugestao.FALHA_DO_MODELO) == 1
    )
    assert len(chamadas) == simultaneos + 1

    fora_do_ar, tempo.agora = False, 62
    assert Saida.SUGESTAO in {r.saida for r in todos()}
    assert {r.saida for r in todos()} == {Saida.SUGESTAO}


# --- Tools ---------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("pedida", "erro"),
    [
        (chamada(1, "confirmar_pedido"), "ferramenta_desconhecida"),
        (chamada(1, argumentos='{"loja": "loja-sul"}'), "argumentos_invalidos"),
        (chamada(1, argumentos='{"cursor": "inventado"}'), "recomece_a_busca"),
    ],
)
def test_erro_de_tool_volta_ao_modelo(pedida: ChamadaDeFerramenta, erro: str) -> None:
    provedor = ProvedorFalso((pedida,), PROPOSTA_FICTICIA)
    assert propor(provedor).saida is Saida.SUGESTAO
    resposta = provedor.pedidos[1].mensagens[-1]
    assert isinstance(resposta, RespostaDaFerramenta) and resposta.erro
    assert json.loads(resposta.conteudo)["erro"] == erro


def test_tool_que_cai_vira_indisponivel_e_a_conferencia_final_leva_a_pessoa() -> None:
    provedor = ProvedorFalso((chamada(1),), PROPOSTA_FICTICIA)
    saida = propor(provedor, catalogo=ConsultaQueCai())
    resposta = provedor.pedidos[1].mensagens[-1]
    assert isinstance(resposta, RespostaDaFerramenta)
    assert json.loads(resposta.conteudo)["erro"] == "indisponivel"
    assert saida.saida is Saida.PESSOA and saida.motivo is MotivoSemSugestao.CONSULTA_FALHOU


def test_id_de_chamada_repetido_e_saida_invalida() -> None:
    saida = propor(ProvedorFalso((chamada(1),), (chamada(1),)))
    assert (saida.saida, saida.falha) == (Saida.PESSOA, Codigo.SAIDA_INVALIDA)


# --- Proposta ------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "proposta",
    [
        sobre("item-de-outra-loja"),
        sobre("G", "item-de-outra-loja"),
        Proposta(
            intencoes=(IntencaoProposta(nome=INTENCAO_DE_INFORMACAO, informacoes=("frete",)),)
        ),
    ],
)
def test_id_fora_do_escopo_nao_chega_ao_pack(proposta: Proposta) -> None:
    class Vigiado(PackFalso):
        def avaliar(self, entrada: EntradaDoPack) -> Any:
            raise AssertionError("o pack não podia ser chamado")

    saida = propor(ProvedorFalso(proposta), pack=Vigiado())
    assert saida.saida is Saida.PESSOA and saida.motivo is MotivoSemSugestao.FORA_DO_ESCOPO
    assert saida.resposta is None


def test_intencao_nao_declarada_leva_a_pessoa() -> None:
    saida = propor(ProvedorFalso(Proposta(intencoes=(IntencaoProposta(nome="dar_desconto"),))))
    assert saida.saida is Saida.PESSOA and saida.motivo is MotivoSemSugestao.PROPOSTA_INVALIDA


def test_pedido_de_pessoa_nao_depende_de_consulta() -> None:
    proposta = Proposta.model_validate({**PROPOSTA, "pessoa": "seguranca"})
    saida = propor(ProvedorFalso(proposta), catalogo=ConsultaQueCai())
    assert saida.saida is Saida.PESSOA and saida.motivo is MotivoSemSugestao.ENCAMINHADO
    assert saida.resposta == Encaminhamento(motivo=MotivoDePessoa.SEGURANCA)


@pytest.mark.parametrize("defeito", ["excecao", "fora_do_escopo", "outro_tipo", "preso"])
def test_defeito_do_pack_leva_a_pessoa(defeito: str) -> None:
    solto = threading.Event()

    class ComDefeito(PackFalso):
        def avaliar(self, entrada: EntradaDoPack) -> Any:
            if defeito == "excecao":
                raise RuntimeError("MARCADOR")
            if defeito == "preso":
                solto.wait(10)
            if defeito == "outro_tipo":
                return "texto solto"
            return Sugestao(texto="Tem outro", itens=("P",))

    limites = LimitesDoAgente(tempo_do_pack=0.05 if defeito == "preso" else 2)
    saida = propor(ProvedorFalso(sobre("G")), pack=ComDefeito(), limites=limites)
    solto.set()
    assert saida.saida is Saida.PESSOA and saida.motivo is MotivoSemSugestao.PACK_FALHOU
    assert saida.resposta is None
