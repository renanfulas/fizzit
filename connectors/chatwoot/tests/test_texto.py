"""O cliente recebe o texto que o servidor escreveu, apesar do markdown do Chatwoot.

``no_whatsapp`` refaz, para o que interessa aqui, o ``MarkdownRendererService#render_whatsapp`` do
Chatwoot (igual na v4.17.1 e na v4.20.3): sem a proteção do cliente HTTP, os casos abaixo chegam
trocados, e o primeiro teste mostra isso.
"""

from __future__ import annotations

import html
import json
import re
import time
import urllib.request
from typing import Any

import pytest

from connectors.chatwoot.client import ChatwootClient, tamanho_entregue
from connectors.chatwoot.tests.simulado import Resposta

_PROTEGIDO = re.compile(r"\\([!-/:-@\[-`{-~])|&(?:#[0-9]+|[A-Za-z]+);")


def no_whatsapp(conteudo: str) -> str:
    guardados: list[str] = []

    def guardar(achado: re.Match[str]) -> str:
        guardados.append(achado[1] or html.unescape(achado[0]))
        return f"\x00{len(guardados) - 1}\x00"

    texto = re.sub(r"\n{2,}", lambda m: f"{{{{PRESERVE_{len(m[0])}_NEWLINES}}}}", conteudo)
    texto = _PROTEGIDO.sub(guardar, texto)
    linhas: list[str] = []
    numero: int | None = None
    for linha in texto.split("\n"):
        item = re.match(r" {0,3}(\d{1,9})[.)] +(.*)", linha)
        if item:
            numero = int(item[1]) if numero is None else numero + 1
            linha = f"{numero}. {item[2]}"
        else:
            numero = None
            linha = re.sub(r"^#{1,6} +", "", linha.lstrip(" \t"))
            linha = re.sub(r"^[*+-] +", "- ", linha)
        linhas.append(linha)
    texto = "\n".join(linhas)
    texto = re.sub(r"\[([^\]]*)\]\(([^)]*)\)", r"\2", texto)
    texto = re.sub(r"\*\*(.+?)\*\*", "\x01\\1\x01", texto)
    texto = re.sub(r"[*_](?=\S)(.+?)[*_]", r"_\1_", texto).replace("\x01", "*")
    texto = re.sub(r"\x00(\d+)\x00", lambda m: guardados[int(m[1])], texto)
    return re.sub(r"\{\{PRESERVE_(\d+)_NEWLINES\}\}", lambda m: "\n" * int(m[1]), texto)


def enviado(texto: str) -> str:
    corpos: list[dict[str, Any]] = []

    def abrir(request: urllib.request.Request, timeout: float) -> Resposta:
        assert isinstance(request.data, bytes)
        corpos.append(json.loads(request.data))
        return Resposta({"id": 1})

    client = ChatwootClient("https://chatwoot.example.com", "1", "token-ficticio", abrir=abrir)
    client.criar_mensagem("1", texto, "fz-marcador")
    return str(corpos[0]["content"])


TROCADOS = {
    "1. Pão\n3. Bolo\n4. Café": "1. Pão\n2. Bolo\n3. Café",
    "Veja [o cardápio](https://example.com/c)": "Veja https://example.com/c",
    "Total: *R$ 12,50*": "Total: _R$ 12,50_",
    "# Pedido": "Pedido",
    "3) Bolo": "3. Bolo",
    "  - sem cebola": "- sem cebola",
}


@pytest.mark.parametrize(("texto", "trocado"), TROCADOS.items())
def test_sem_protecao_o_chatwoot_troca_o_texto_e_com_ela_nao(texto: str, trocado: str) -> None:
    assert no_whatsapp(texto) == trocado
    assert no_whatsapp(enviado(texto)) == texto


@pytest.mark.parametrize(
    ("texto", "conteudo"),
    [
        ("Seu pedido saiu, chega às 19h30.", "Seu pedido saiu, chega às 19h30."),
        ("1. Pão\n3. Bolo", "1\\. Pão\n3\\. Bolo"),
        ("2) Bolo", "2\\) Bolo"),
        ("São 3. Ok?", "São 3. Ok?"),
        ("1.5 kg", "1.5 kg"),
        ("R$ 1.234,50 - à vista", "R$ 1.234,50 - à vista"),
        ("[cardápio](https://example.com/a_b)", "\\[cardápio\\](https://example.com/a\\_b)"),
        ("*negrito* _itálico_ `código`", "\\*negrito\\* \\_itálico\\_ \\`código\\`"),
        ("# a\n> b\n- c\n+ d\n* e", "\\# a\n\\> b\n\\- c\n\\+ d\n\\* e"),
        ("Título\n===\n---\n~~~", "Título\n\\===\n\\---\n\\~~~"),
        ("<b>oi</b> 2 < 3 > 1", "\\<b>oi\\</b> 2 \\< 3 > 1"),
        ("pão & café; &amp; &#42; P&B", "pão & café; \\&amp; \\&#42; P&B"),
        ("barra \\ e \\*", "barra \\\\ e \\\\\\*"),
        ("linha\\\noutra", "linha\\\\\noutra"),
        ("    recuo\n\ttab", "&#32;   recuo\n&#9;tab"),
        ("fim  \nda linha\t\r\nseguinte", "fim\nda linha\nseguinte"),
        ("a\n\n\nb", "a\n\n\nb"),
        ("\n\nmeio\n \n", "meio"),
    ],
)
def test_cada_sinal_de_marcacao_vai_protegido(texto: str, conteudo: str) -> None:
    assert enviado(texto) == conteudo


def test_muitos_espacos_seguidos_nao_travam_o_envio() -> None:
    """Com custo quadrático, este texto levaria mais de um minuto e pararia as outras contas."""
    texto = "a" + " " * 200_000 + "b"
    inicio = time.perf_counter()
    assert tamanho_entregue(texto) == len(texto)
    assert enviado(texto) == texto
    assert time.perf_counter() - inicio < 2


def test_o_cliente_nao_escolhe_quantas_linhas_o_chatwoot_escreve() -> None:
    """O Chatwoot troca ``{{PRESERVE_N_NEWLINES}}`` por N linhas depois de ler o markdown."""
    chegou = no_whatsapp(enviado("Você escreveu {{PRESERVE_9_NEWLINES}}"))
    assert "\n" not in chegou
    assert chegou.replace("\u2060", "") == "Você escreveu {{PRESERVE_9_NEWLINES}}"
