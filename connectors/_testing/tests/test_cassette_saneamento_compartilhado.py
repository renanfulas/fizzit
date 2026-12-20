"""Confere os vetores comuns de saneamento da ADR-106 no cassete HTTP."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from connectors._testing import CasseteHTTP, sanitizar
from contracts.examples.saneamento import CASOS, INTACTOS, CasoDeSaneamento

_JWT_SINTETICO = ".".join(("eyJTESTE", "CARGA", "ASSINATURA"))


def _sanear_texto_no_cassete(texto: str) -> str:
    resultado = sanitizar({"text": texto})["text"]
    assert isinstance(resultado, str)
    return resultado


@pytest.mark.parametrize("caso", CASOS, ids=[caso.nome for caso in CASOS])
def test_casos_compartilhados_redigem_sensiveis_e_preservam_contexto(
    caso: CasoDeSaneamento,
) -> None:
    resultado = _sanear_texto_no_cassete(caso.entrada)

    for sensivel in caso.sensiveis:
        assert sensivel.valor not in resultado, (caso.nome, sensivel.categoria)
    for preservado in caso.preservados:
        assert preservado in resultado, (caso.nome, preservado)


@pytest.mark.parametrize("texto", INTACTOS)
def test_textos_intactos_compartilhados_nao_sao_alterados(texto: str) -> None:
    assert _sanear_texto_no_cassete(texto) == texto


@pytest.mark.parametrize("caso", CASOS, ids=[caso.nome for caso in CASOS])
def test_casos_compartilhados_nao_sobrevivem_ao_cassete_serializado(
    caso: CasoDeSaneamento, tmp_path: Path
) -> None:
    cassete = CasseteHTTP()
    cassete.registrar(
        contexto="saneamento-compartilhado",
        metodo="POST",
        url="https://example.com/events",
        corpo_requisicao={"text": caso.entrada},
        status=200,
        cabecalhos={},
        corpo_resposta={"text": caso.entrada},
    )
    caminho = tmp_path / f"{caso.nome}.json"
    cassete.salvar(caminho)

    serializado = json.loads(caminho.read_text(encoding="utf-8"))
    textos = " ".join(_textos(serializado))
    for sensivel in caso.sensiveis:
        assert sensivel.valor not in textos, (caso.nome, sensivel.categoria)
    for preservado in caso.preservados:
        assert preservado in textos, (caso.nome, preservado)


def _textos(valor: object) -> list[str]:
    if isinstance(valor, str):
        return [valor]
    if isinstance(valor, dict):
        return [texto for item in valor.values() for texto in _textos(item)]
    if isinstance(valor, list):
        return [texto for item in valor for texto in _textos(item)]
    return []


def test_erro_de_pan_estruturado_nao_eco_a_entrada_compartilhada() -> None:
    caso = next(c for c in CASOS if c.nome == "cartao-de-teste-agrupado")
    pan = next(s.valor for s in caso.sensiveis if s.categoria == "cartao")

    with pytest.raises(ValueError) as erro:
        sanitizar({"number": pan})

    assert pan not in str(erro.value)


@pytest.mark.parametrize(
    "tipo",
    ["PRIVATE KEY", "RSA PRIVATE KEY", "ENCRYPTED PRIVATE KEY"],
)
def test_bloco_pem_completo_redige_cabecalho_corpo_e_rodape(tipo: str) -> None:
    entrada = f"antes -----BEGIN {tipo}-----\nCORPOBASE64FICTICIO\n-----END {tipo}----- depois"

    resultado = _sanear_texto_no_cassete(entrada)

    assert resultado == "antes <redigido> depois"
    assert "CORPOBASE64FICTICIO" not in resultado


def test_bloco_pem_truncado_redige_tudo_apos_o_cabecalho() -> None:
    rotulo = ("PRIVATE", "KEY")
    tipo = " ".join(rotulo)
    entrada = f"antes -----BEGIN {tipo}-----\nCORPOFICTICIO e texto ambíguo"

    resultado = _sanear_texto_no_cassete(entrada)

    assert resultado == "antes <redigido>"
    assert "CORPOFICTICIO" not in resultado

@pytest.mark.parametrize("tipo", ["rsa private key", "RsA PrIvAtE kEy"])
def test_rotulo_pem_sem_diferenciar_caso_redige_texto_json_e_cassete(
    tipo: str, tmp_path: Path
) -> None:
    pem = f"-----BEGIN {tipo}-----\nCONTEUDOPEMFICTICIO\n-----END {tipo}-----"
    json_embutido = json.dumps({"text": pem})

    assert sanitizar(pem) == "<redigido>"
    resultado_json = json.loads(sanitizar(json_embutido))
    assert resultado_json["text"] == "<redigido>"

    cassete = CasseteHTTP()
    cassete.registrar(
        contexto="pem-sintetico",
        metodo="POST",
        url="https://example.com/events",
        corpo_requisicao={"text": json_embutido},
        status=200,
        cabecalhos={},
        corpo_resposta={"text": pem},
    )
    caminho = tmp_path / "pem-sanitizado.json"
    cassete.salvar(caminho)

    serializado = caminho.read_text(encoding="utf-8")
    assert "CONTEUDOPEMFICTICIO" not in serializado
    assert tipo not in serializado
    valores = json.loads(serializado)
    assert all("CONTEUDOPEMFICTICIO" not in item for item in _textos(valores))


def test_proxy_authorization_digest_redige_texto_json_e_cassete(tmp_path: Path) -> None:
    nonce = "nonce-ficticio-privado"
    resposta = "resposta-ficticia-privada"
    texto = (
        "Proxy-Authorization: Digest nonce=" + nonce + ",\r\n response=" + resposta
        + "\r\nX-Next: contexto-publico"
    )

    resultado = sanitizar(texto)
    assert resultado == "Proxy-Authorization: Digest <redigido>\r\nX-Next: contexto-publico"
    resultado_json = json.loads(sanitizar(json.dumps({"text": texto})))
    assert resultado_json["text"] == resultado

    cassete = CasseteHTTP()
    cassete.registrar(
        contexto="proxy-auth-ficticio",
        metodo="POST",
        url="https://example.com/events",
        corpo_requisicao={"text": texto},
        status=200,
        cabecalhos={"Proxy-Authorization": f"Digest nonce={nonce}, response={resposta}"},
        corpo_resposta={},
    )
    caminho = tmp_path / "proxy-auth-sanitizado.json"
    cassete.salvar(caminho)

    serializado = caminho.read_text(encoding="utf-8")
    assert nonce not in serializado
    assert resposta not in serializado


@pytest.mark.parametrize(
    ("nome_cabecalho", "esquema", "valor", "segredos", "esquema_preservado"),
    [
        (
            "Authorization",
            "Bearer",
            "token-ficticio-privado, cauda-ficticia-privada",
            ("token-ficticio-privado", "cauda-ficticia-privada"),
            True,
        ),
        (
            "Authorization",
            "Bearer",
            _JWT_SINTETICO + " segredo-ficticio-privado",
            (_JWT_SINTETICO, "segredo-ficticio-privado"),
            True,
        ),
        (
            "Authorization",
            "Basic",
            "credencial-ficticia\r\n cauda-dobrada-ficticia",
            ("credencial-ficticia", "cauda-dobrada-ficticia"),
            True,
        ),
        ("Authorization", "Negotiate", "material-ficticio", ("material-ficticio",), True),
        ("Authorization", "NTLM", "material-ntlm-ficticio", ("material-ntlm-ficticio",), True),
        ("Authorization", "Hawk", 'id="id-publico", mac="mac-secreto"', ("mac-secreto",), True),
        (
            "Proxy-Authorization",
            "CustomScheme",
            "q9",
            ("CustomScheme", "q9"),
            False,
        ),
    ],
    ids=[
        "bearer-cauda",
        "bearer-jwt-cauda",
        "basic-fold",
        "negotiate",
        "ntlm",
        "hawk",
        "proxy-esquema-curto",
    ],
)
def test_authorization_redige_cauda_e_esquemas_nao_listados_em_todas_as_formas(
    nome_cabecalho: str,
    esquema: str,
    valor: str,
    segredos: tuple[str, ...],
    esquema_preservado: bool,
    tmp_path: Path,
) -> None:
    texto = f"{nome_cabecalho}: {esquema} {valor}\r\nX-Next: contexto-publico"
    scheme = f"{esquema} " if esquema_preservado else ""
    esperado = f"{nome_cabecalho}: {scheme}<redigido>\r\nX-Next: contexto-publico"

    assert sanitizar(texto) == esperado
    resultado_json = json.loads(sanitizar(json.dumps({"text": texto})))
    assert resultado_json["text"] == esperado

    cassete = CasseteHTTP()
    cassete.registrar(
        contexto="probe-ficticio",
        metodo="POST",
        url="https://example.com/events",
        corpo_requisicao={"text": texto},
        status=200,
        cabecalhos={nome_cabecalho: f"{esquema} {valor}"},
        corpo_resposta={},
    )
    caminho = tmp_path / "authorization-sanitizado.json"
    cassete.salvar(caminho)

    serializado = caminho.read_text(encoding="utf-8")
    for segredo in segredos:
        assert segredo not in serializado


@pytest.mark.parametrize(
    ("texto", "segredos"),
    [
        (
            "authorization=Bearer shorttoken-ficticio",
            ("shorttoken-ficticio",),
        ),
        (
            "authorization=Digest nonce=nonce-ficticio, response=resposta-ficticia",
            ("nonce-ficticio", "resposta-ficticia"),
        ),
        ("Authorization Bearer token-ficticio", ("token-ficticio",)),
        ("Proxy-Authorization=CustomScheme q9", ("CustomScheme", "q9")),
    ],
    ids=["atribuicao-bearer", "atribuicao-digest", "sem-separador", "proxy-curto"],
)
def test_autorizacao_sem_dois_pontos_redige_valor_e_cauda_em_todas_as_formas(
    texto: str, segredos: tuple[str, ...], tmp_path: Path
) -> None:
    resultado = sanitizar(texto)
    assert "<redigido>" in resultado
    for segredo in segredos:
        assert segredo not in resultado

    resultado_json = json.loads(sanitizar(json.dumps({"text": texto})))
    for segredo in segredos:
        assert segredo not in resultado_json["text"]

    cassete = CasseteHTTP()
    cassete.registrar(
        contexto="atribuicao-ficticia",
        metodo="POST",
        url="https://example.com/events",
        corpo_requisicao={"text": texto},
        status=200,
        cabecalhos={},
        corpo_resposta={},
    )
    caminho = tmp_path / "authorization-atribuicao-sanitizado.json"
    cassete.salvar(caminho)

    serializado = caminho.read_text(encoding="utf-8")
    for segredo in segredos:
        assert segredo not in serializado


@pytest.mark.parametrize(
    "nome_cabecalho", ["Authentication-Info", "Proxy-Authentication-Info"]
)
def test_authentication_info_redige_valor_e_continuacoes_em_todas_as_formas(
    nome_cabecalho: str, tmp_path: Path
) -> None:
    rspauth = "rspauth-ficticio-privado"
    nextnonce = "nextnonce-ficticio-privado"
    valor = f"rspauth={rspauth},\r\n nextnonce={nextnonce}, qop=auth"
    texto = f"{nome_cabecalho}: {valor}\r\nX-Next: contexto-publico"

    assert sanitizar(texto) == f"{nome_cabecalho}: <redigido>\r\nX-Next: contexto-publico"
    resultado_json_textual = json.loads(sanitizar(json.dumps({"text": texto})))
    assert rspauth not in resultado_json_textual["text"]
    assert nextnonce not in resultado_json_textual["text"]
    resultado_json_estruturado = sanitizar({nome_cabecalho: valor})
    assert resultado_json_estruturado[nome_cabecalho] == "<redigido>"
    resultado_json_embutido = json.loads(sanitizar(json.dumps({nome_cabecalho: valor})))
    assert resultado_json_embutido[nome_cabecalho] == "<redigido>"

    cassete = CasseteHTTP()
    cassete.registrar(
        contexto="auth-info-ficticio",
        metodo="POST",
        url="https://example.com/events",
        corpo_requisicao={"text": texto},
        status=200,
        cabecalhos={nome_cabecalho: valor},
        corpo_resposta={"headers": {nome_cabecalho: valor}},
    )
    caminho = tmp_path / "auth-info-sanitizado.json"
    cassete.salvar(caminho)

    serializado = caminho.read_text(encoding="utf-8")
    assert rspauth not in serializado
    assert nextnonce not in serializado

