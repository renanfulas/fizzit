"""Conferência antes do envio: campos do canal v1 e o que os casos de contrato reprovam (C0.19)."""

from __future__ import annotations

from typing import Any

import pytest
from pydantic import ValidationError

from contracts.canal import (
    CODIGO_CONVERSA_MUDOU,
    CapacidadesDoCanal,
    DeliveryStatus,
    Envio,
    Recibo,
    RecusadoPeloProvedor,
)
from contracts.examples import canal as exemplos_canal
from contracts.examples import leitura as exemplos
from contracts.fakes.canal import (
    CASO_CONFERE_ANTES_DE_ENVIAR,
    CONVERSA_FICTICIA,
    CONVERSAS_ALHEIAS,
    INSTANTE_PADRAO,
    OUTRA_CONVERSA_FICTICIA,
    CasoDeContrato,
    TransporteFalso,
    capacidades_completas,
    descricao_ficticia,
)
from contracts.fakes.canal import casos_de_contrato as casos_do_canal
from contracts.leitura import AutorDaMensagem


def test_ultima_vista_nao_aparece_no_repr_nem_no_erro_do_envio() -> None:
    envio = Envio.model_validate(exemplos.ENVIO_COM_ULTIMA_VISTA)
    vista = exemplos.MENSAGEM_DO_CLIENTE["id"]
    assert envio.ultima_vista == vista
    assert vista not in repr(envio) + str(envio)
    invalidos: tuple[dict[str, Any], ...] = (
        exemplos.ENVIO_COM_ULTIMA_VISTA | {"ultima_vista": "vista secreta"},
        exemplos_canal.ENVIO_TEXTO | {"ultima_vista": "vista-secreta"},
    )
    for payload in invalidos:
        with pytest.raises(ValidationError) as erro:
            Envio.model_validate(payload)
        assert "secreta" not in str(erro.value) + repr(erro.value)


@pytest.mark.parametrize("valor", [None, False, True])
def test_capacidade_de_conferir_vai_e_volta(valor: bool | None) -> None:
    capacidades = CapacidadesDoCanal.model_validate(
        exemplos_canal.CAPACIDADES_WHATSAPP | {"confere_antes_de_enviar": valor}
    )
    assert capacidades.confere_antes_de_enviar is valor


def _caso_da_conferencia() -> CasoDeContrato:
    def armar(impl: TransporteFalso) -> None:
        impl.programar_falha(RecusadoPeloProvedor("429", definitivo=False))

    casos = casos_do_canal(
        relogio=lambda: INSTANTE_PADRAO,
        provocar_recusa_transitoria=armar,
        conversa=CONVERSA_FICTICIA,
        outra_conversa=OUTRA_CONVERSA_FICTICIA,
        conversas_alheias=CONVERSAS_ALHEIAS,
        chegar_mensagem=TransporteFalso.chega_mensagem,
    )
    (caso,) = [c for c in casos if c.nome == CASO_CONFERE_ANTES_DE_ENVIAR]
    return caso


CONFERE = descricao_ficticia(
    capacidades=capacidades_completas().model_copy(update={"confere_antes_de_enviar": True})
)
MUDOU = RecusadoPeloProvedor(CODIGO_CONVERSA_MUDOU, definitivo=True)


class _OlhaSoAMaisNova(TransporteFalso):
    """A saudação automática depois da mensagem do cliente a esconde."""

    def _conferir_ultima_vista(self, envio: Envio) -> None:
        assert envio.conversa is not None
        if self.mensagens[envio.conversa.id][-1][1] in (
            AutorDaMensagem.CLIENTE,
            AutorDaMensagem.HUMANO,
        ):
            super()._conferir_ultima_vista(envio)


class _ComparaPelaOrdemDoId(TransporteFalso):
    """Procura só ids maiores que o da última vista: não nota que ela não está na conversa."""

    def _conferir_ultima_vista(self, envio: Envio) -> None:
        assert envio.conversa is not None and envio.ultima_vista is not None
        for id_mensagem, autor in self.mensagens[envio.conversa.id]:
            if id_mensagem > envio.ultima_vista and autor in (
                AutorDaMensagem.CLIENTE,
                AutorDaMensagem.HUMANO,
            ):
                raise MUDOU


class _HumanoNaoConta(TransporteFalso):
    def _conferir_ultima_vista(self, envio: Envio) -> None:
        originais = self.mensagens
        self.mensagens = {
            conversa: [m for m in mensagens if m[1] is not AutorDaMensagem.HUMANO]
            for conversa, mensagens in originais.items()
        }
        try:
            super()._conferir_ultima_vista(envio)
        finally:
            self.mensagens = originais


class _ContaOProprioBot(TransporteFalso):
    def _conferir_ultima_vista(self, envio: Envio) -> None:
        super()._conferir_ultima_vista(envio)
        assert envio.conversa is not None
        if self.mensagens[envio.conversa.id][-1][1] is AutorDaMensagem.BOT:
            raise MUDOU


class _RecusaTransitoria(TransporteFalso):
    def _conferir_ultima_vista(self, envio: Envio) -> None:
        try:
            super()._conferir_ultima_vista(envio)
        except RecusadoPeloProvedor:
            raise RecusadoPeloProvedor(CODIGO_CONVERSA_MUDOU, definitivo=False) from None


class _ConfereAntesDaChave(TransporteFalso):
    """A repetição de um envio concluído vira recusa: o core refaria uma resposta já entregue."""

    def enviar(self, envio: Envio) -> Recibo:
        self._conferir_ultima_vista(envio)
        return super().enviar(envio)


@pytest.mark.parametrize(
    "quebrado",
    [
        _OlhaSoAMaisNova,
        _ComparaPelaOrdemDoId,
        _HumanoNaoConta,
        _ContaOProprioBot,
        _RecusaTransitoria,
        _ConfereAntesDaChave,
    ],
)
def test_caso_da_conferencia_reprova(quebrado: type[TransporteFalso]) -> None:
    caso = _caso_da_conferencia()
    caso.verificar(caso.executar(TransporteFalso(descricao=CONFERE)))
    with pytest.raises(AssertionError):
        caso.verificar(caso.executar(quebrado(descricao=CONFERE)))


def test_falha_transitoria_permite_repetir_a_chave_e_confere_de_novo() -> None:
    fake = TransporteFalso(descricao=CONFERE)
    vista = fake.chega_mensagem(CONVERSA_FICTICIA, AutorDaMensagem.CLIENTE)
    conversa = {"canal": exemplos_canal.CANAL, "id": CONVERSA_FICTICIA}
    envio = Envio.model_validate(
        exemplos_canal.ENVIO_TEXTO | {"conversa": conversa, "ultima_vista": vista}
    )
    fake.programar_falha(RecusadoPeloProvedor("conferencia-indisponivel", definitivo=False))
    with pytest.raises(RecusadoPeloProvedor, match="conferencia-indisponivel"):
        fake.enviar(envio)
    fake.chega_mensagem(CONVERSA_FICTICIA, AutorDaMensagem.CLIENTE)
    with pytest.raises(RecusadoPeloProvedor, match=CODIGO_CONVERSA_MUDOU):
        fake.enviar(envio)
    assert fake.enviadas == []


def test_envio_feito_entra_na_conversa_como_mensagem_do_bot() -> None:
    fake = TransporteFalso()
    conversa = {"canal": exemplos_canal.CANAL, "id": CONVERSA_FICTICIA}
    recibo = fake.enviar(Envio.model_validate(exemplos_canal.ENVIO_TEXTO | {"conversa": conversa}))
    assert recibo.status is DeliveryStatus.ENVIADA
    assert fake.mensagens == {CONVERSA_FICTICIA: [(recibo.id_externo, AutorDaMensagem.BOT)]}
