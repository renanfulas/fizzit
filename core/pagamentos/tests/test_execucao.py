"""As chamadas ao provedor, sem banco: o que se conclui de cada resposta, e o que nunca sai."""

from __future__ import annotations

from dataclasses import replace
from typing import Any
from uuid import uuid4

import pytest

from contracts.fakes.pagamento import EMPRESA_FICTICIA, PagamentoFalso, cobranca_ficticia
from contracts.pagamento import EstornoAutomatico, MotivoDoEstorno, PedidoDeEstorno
from contracts.provedor import ConsultaIndisponivel, NaoLocalizado
from core.pagamentos.api import (
    Conexao,
    DestinoDaCobranca,
    Falha,
    FalhaDoEstorno,
    Tentativa,
    TentativaDeEstorno,
    executar_estorno,
    executar_etapa,
)
from core.pagamentos.dominio.modelos import Modo, ModoDoEstorno

DESTINO = DestinoDaCobranca("provedor_falso", "recebedor-0001", EMPRESA_FICTICIA)
PEDIDO = cobranca_ficticia()


def conectar(falso: PagamentoFalso) -> Conexao:
    return Conexao(falso.provedor, falso.consulta, falso.listagem)


def cobrar(**mudancas: Any) -> Tentativa:
    base = Tentativa(
        id=uuid4(),
        admissao=uuid4(),
        modo=Modo.COBRAR,
        destino=DESTINO,
        chave=PEDIDO.chave,
        chaves=(PEDIDO.chave, "cobranca-0002"),
        inedita=True,
        pedido=PEDIDO,
    )
    return replace(base, **mudancas)


def test_emite_depois_de_provar_que_nenhuma_chave_foi_usada() -> None:
    falso = PagamentoFalso()
    resultado = executar_etapa(cobrar(), conectar(falso))
    assert resultado.leitura is not None and resultado.enviada
    repetido = executar_etapa(cobrar(inedita=False), conectar(falso))
    assert repetido.leitura == resultado.leitura and not repetido.enviada
    assert falso.cobrancas_criadas() == 1


def test_busca_que_nao_responde_nao_emite(monkeypatch: pytest.MonkeyPatch) -> None:
    falso = PagamentoFalso()
    monkeypatch.setattr(
        falso.consulta, "consultar_por_chave", lambda _chave: NaoLocalizado(conclusiva=False)
    )
    assert executar_etapa(cobrar(), conectar(falso)).falha is Falha.NAO_ENVIADA
    monkeypatch.undo()
    falso.derrubar_consulta()
    assert executar_etapa(cobrar(), conectar(falso)).falha is Falha.NAO_ENVIADA
    assert falso.cobrancas_criadas() == 0


@pytest.mark.parametrize("erro", [RuntimeError("x"), ConsultaIndisponivel("chave_duplicada")])
def test_erro_antes_do_envio_nao_emite(erro: Exception, monkeypatch: pytest.MonkeyPatch) -> None:
    falso = PagamentoFalso()

    def falhar(_chave: str) -> Any:
        raise erro

    monkeypatch.setattr(falso.consulta, "consultar_por_chave", falhar)
    resultado = executar_etapa(cobrar(), conectar(falso))
    assert falso.cobrancas_criadas() == 0
    # Duas com a mesma chave provam que há cobrança: não volta à fila como nunca enviada.
    esperada = Falha.NAO_ENVIADA if isinstance(erro, RuntimeError) else Falha.INCERTA
    assert resultado.falha is esperada


def test_duas_tentativas_ja_no_provedor_nao_se_escolhe() -> None:
    falso = PagamentoFalso()
    falso.provedor.cobrar(PEDIDO)
    falso.provedor.cobrar(PEDIDO.model_copy(update={"chave": "cobranca-0002"}))
    assert executar_etapa(cobrar(), conectar(falso)).falha is Falha.CONFLITO
    assert falso.cobrancas_criadas() == 2


def test_buscar_devolve_a_antiga_e_nao_troca_a_disputa_dela_pela_desta() -> None:
    falso = PagamentoFalso()
    nova = falso.provedor.cobrar(PEDIDO)
    antiga = falso.provedor.cobrar(PEDIDO.model_copy(update={"chave": "cobranca-antiga"}))
    busca = cobrar(modo=Modo.BUSCAR, chaves_antigas=("cobranca-antiga",))
    resultado = executar_etapa(busca, conectar(falso))
    assert resultado.leitura == nova and resultado.antigas == (antiga,)
    falso.pagar(antiga.id_externo)
    falso.contestar(antiga.id_externo)
    # Sem ler a antiga, nada se conclui: a etapa repete e, no prazo, chama uma pessoa.
    assert executar_etapa(busca, conectar(falso)).falha is Falha.INCERTA


def test_provedor_que_nao_busca_so_emite_se_nada_saiu_antes() -> None:
    falso = PagamentoFalso(localiza_cobranca_por_chave=False)
    assert executar_etapa(cobrar(inedita=False), conectar(falso)).falha is Falha.INCERTA
    assert falso.cobrancas_criadas() == 0
    assert executar_etapa(cobrar(), conectar(falso)).leitura is not None


def test_erro_inesperado_no_envio_e_resultado_desconhecido(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    falso = PagamentoFalso()

    def falhar(_pedido: Any) -> Any:
        raise RuntimeError("conector com defeito")

    monkeypatch.setattr(falso.provedor, "cobrar", falhar)
    assert executar_etapa(cobrar(), conectar(falso)).falha is Falha.INCERTA


# --- Estorno -------------------------------------------------------------------------------------


def estorno(externo: str, **mudancas: Any) -> TentativaDeEstorno:
    base = TentativaDeEstorno(
        id=uuid4(),
        admissao=uuid4(),
        modo=ModoDoEstorno.ESTORNAR,
        destino=DESTINO,
        inedita=True,
        pedido=PedidoDeEstorno(
            chave="estorno-0001",
            empresa=EMPRESA_FICTICIA,
            cobranca=externo,
            valor=PEDIDO.valor,
            autorizacao=EstornoAutomatico(
                motivo=MotivoDoEstorno.PAGAMENTO_TARDIO_SEM_RECURSO, teto=PEDIDO.valor
            ),
        ),
    )
    return replace(base, **mudancas)


def test_so_devolve_o_que_o_provedor_mostra_pago_e_inteiro() -> None:
    falso = PagamentoFalso()
    externo = falso.provedor.cobrar(PEDIDO).id_externo
    aberta = executar_estorno(estorno(externo), conectar(falso), None)
    assert aberta.falha is FalhaDoEstorno.RECUSADO
    falso.pagar(externo, PEDIDO.valor.centavos - 1)
    outro_valor = executar_estorno(estorno(externo), conectar(falso), None)
    assert outro_valor.falha is FalhaDoEstorno.RECUSADO
    falso.pagar(externo)
    assert executar_estorno(estorno(externo), conectar(falso), None).leitura is not None
    assert executar_estorno(estorno(externo), conectar(falso), None).leitura is not None
    assert falso.estornos_criados() == 1


def test_provedor_que_nao_busca_estorno_nao_repete_o_envio() -> None:
    falso = PagamentoFalso(localiza_estorno_por_chave=False)
    externo = falso.provedor.cobrar(PEDIDO).id_externo
    falso.pagar(externo)
    falso.perder_resposta()
    assert executar_estorno(estorno(externo), conectar(falso), None).falha is FalhaDoEstorno.INCERTO
    repetido = executar_estorno(estorno(externo, inedita=False), conectar(falso), None)
    assert repetido.falha is FalhaDoEstorno.INCERTO
    consulta = estorno(externo, modo=ModoDoEstorno.CONSULTAR, inedita=False)
    lido = executar_estorno(consulta, conectar(falso), None)
    assert lido.falha is FalhaDoEstorno.JA_DEVOLVIDA
    assert falso.estornos_criados() == 1


def test_leitura_fora_do_ar_nao_devolve() -> None:
    falso = PagamentoFalso()
    externo = falso.provedor.cobrar(PEDIDO).id_externo
    falso.pagar(externo)
    falso.derrubar_consulta()
    lido = executar_estorno(estorno(externo), conectar(falso), None)
    assert lido.falha is FalhaDoEstorno.NAO_ENVIADO and falso.estornos_criados() == 0
