"""Modelos da leitura de conversas v1 e contato para responder (C0.19)."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from contracts.classificacao import ClasseDeDado, classe_do_campo
from contracts.examples import leitura as exemplos
from contracts.fakes.interpretacao import InterpretadorFalso, corpo_ficticio
from contracts.fakes.rotas import origem_ficticia
from contracts.interpretacao import MensagemInvalida, MensagemRecebida
from contracts.leitura import (
    ConversaLida,
    FalhaDeLeitura,
    MensagemLida,
    PaginaDeConversas,
    PaginaDeMensagens,
)


def test_exemplos_validam() -> None:
    pagina = PaginaDeMensagens.model_validate(exemplos.PAGINA_DE_MENSAGENS)
    assert pagina.itens[0].recebida is not None
    assert pagina.itens[0].recebida.contato == "contato-ficticio-0001"
    sem_conteudo = MensagemLida.model_validate(exemplos.MENSAGEM_SEM_CONTEUDO).recebida
    assert sem_conteudo is not None
    assert (sem_conteudo.texto, sem_conteudo.midias) == (None, ())
    itens = [exemplos.CONVERSA_EM_ESPERA, exemplos.CONVERSA_RESPONDIDA]
    conversas = PaginaDeConversas.model_validate({"itens": itens})
    assert PaginaDeConversas.model_validate_json(conversas.model_dump_json()) == conversas
    assert conversas.itens[1].esperando_desde is None


def test_leitura_repetida_reconhece_a_mensagem_pelo_id() -> None:
    primeira = PaginaDeMensagens.model_validate(exemplos.PAGINA_DE_MENSAGENS)
    relida = PaginaDeMensagens.model_validate(exemplos.PAGINA_RELIDA)
    assert {m.id for m in primeira.itens} < {m.id for m in relida.itens}
    assert relida.itens[1:] == primeira.itens


@pytest.mark.parametrize("nome", list(exemplos.MENSAGENS_INVALIDAS))
def test_mensagens_invalidas_sem_eco(nome: str) -> None:
    payload = exemplos.MENSAGENS_INVALIDAS[nome]
    with pytest.raises(ValidationError) as erro:
        MensagemLida.model_validate(payload)
    for valor in (payload["id"], "wamid.ficticio-0001", "Resposta da equipe"):
        assert valor not in str(erro.value) + repr(erro.value)


def test_conversa_lida_exige_fuso() -> None:
    for campo in ("alterada_em", "esperando_desde"):
        with pytest.raises(ValidationError):
            ConversaLida.model_validate(
                exemplos.CONVERSA_EM_ESPERA | {campo: "2027-01-04T11:50:00"}
            )


def test_cursor_de_mensagens_e_pessoal_e_nao_aparece() -> None:
    assert classe_do_campo(PaginaDeMensagens, "proxima") is ClasseDeDado.PESSOAL
    pagina = PaginaDeMensagens.model_validate(exemplos.PAGINA_DE_MENSAGENS)
    assert exemplos.PAGINA_DE_MENSAGENS["proxima"] not in repr(pagina) + str(pagina)


def test_mensagem_sem_contato_serializa_como_antes() -> None:
    com_contato = exemplos.MENSAGEM_DO_CLIENTE["recebida"]
    sem_contato = {campo: valor for campo, valor in com_contato.items() if campo != "contato"}
    for dados in (com_contato, sem_contato):
        mensagem = MensagemRecebida.model_validate(dados)
        assert mensagem.model_dump() == dados
        assert MensagemRecebida.model_validate_json(mensagem.model_dump_json()) == mensagem


def test_interpretador_falso_le_o_contato() -> None:
    falso = InterpretadorFalso()
    for contato in ("contato-ficticio-0001", None):
        mensagem = falso.interpretar(origem_ficticia(), corpo_ficticio(contato=contato))
        assert mensagem is not None and mensagem.contato == contato


def test_contato_invalido_diz_so_o_nome_do_campo() -> None:
    recebida = exemplos.MENSAGEM_DO_CLIENTE["recebida"]
    for invalido in ("", "contato secreto", 17):
        with pytest.raises(MensagemInvalida) as erro:
            MensagemRecebida.model_validate(recebida | {"contato": invalido})
        assert erro.value.campo == "contato"


def test_falha_de_leitura_diz_so_o_codigo() -> None:
    assert str(FalhaDeLeitura("503", definitiva=False)) == "falha de leitura: 503"
