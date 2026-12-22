"""Propriedades do saneador com semente fixa: idempotência, vazamento, diferencial e falso positivo.

- Idempotência: sanear duas vezes dá o mesmo texto que uma.
- Vazamento: valor sintético gerado de forma independente da implementação nunca sobrevive.
- Diferencial: contra a cópia congelada do saneador anterior (`saneador_v1_congelado.py`), o texto
  novo nunca deixa visível um caractere que o antigo mascarava.
- Falso positivo: o que as regras novas alteram em texto comum, medido e travado.
- Pureza: o módulo não importa banco, rede, relógio, aleatório nem cifra.
"""

from __future__ import annotations

import ast
import random
import re
import sys
from collections.abc import Callable
from pathlib import Path

import pytest

from core.base.api import TipoDado, sanear_texto
from core.base.tests import saneador_v1_congelado as anterior

SEMENTE = 20261218
MARCAS = re.compile(r"\[(?:email|cnpj|cpf|telefone|numero|segredo|ip|cartao)\]")

FRAGMENTOS = [
    "token=", "senha: ", "password=", "api_key=", '"senha": "', "Authorization: Bearer ", "Bearer ",
    "Authorization: Digest ", 'nonce="', 'response=\\"', ", ", '"',
    "https://", "http://", "www.", "ftp://", "example.com", "/a", "/b/c", "?x=1", "?", "#f", "#",
    "@", "a" + "@b" + ".cc", "cliente.teste" + "@example.com", "user:pass@", "192.0.2.1",
    "1.2.3.4", "255.255",
    "::1", "2001:db8::1", "fe80::", "::ffff:192.0.2.1", ":", "::", ".", " ", "  ", "\n", "\t",
    "ghp_" + "TESTE" * 6, "sk-", "TESTE" * 5, "ey" + "JTESTEABC.TESTEABC.TESTEABC", "AKIA", "EAA",
    "-----BEGIN " + "PRIVATE KEY-----", "-----END " + "PRIVATE KEY-----", '"', "'", "\\", "\\\"",
    "[", "]", "(", ")", ",", ";", "&", "=", "<", ">", "-", "_", "/",
    "1", "9", "0", "12", "123", "11" + "99999" + "0000", "4111",
    "\u2800", "\u0301", "\u20e3", "\ufe58", "4111\u28001111", "\u3164", "\u200b", "abc", "xyz",
    "a1b2",
]  # fmt: skip

ALFABETO_ANTIGO = "0123456789" * 4 + "abcxyz\u00e3\u00e9@._-+/()| \t\n,*\u200b\u2013\u00b7"


def _texto_de_fragmentos(gerador: random.Random) -> str:
    return "".join(gerador.choice(FRAGMENTOS) for _ in range(gerador.randint(0, 14)))


def test_sanear_duas_vezes_e_igual_a_sanear_uma_vez_com_o_escopo_novo() -> None:
    gerador = random.Random(SEMENTE)
    for _ in range(30_000):
        texto = _texto_de_fragmentos(gerador)
        uma_vez = sanear_texto(texto).texto
        assert sanear_texto(uma_vez).texto == uma_vez, repr(texto)


def _visivel(texto: str) -> str:
    return MARCAS.sub("", texto)


def _subsequencia(menor: str, maior: str) -> bool:
    restante = iter(maior)
    return all(caractere in restante for caractere in menor)


def _entradas_do_diferencial(gerador: random.Random, quantas: int) -> list[str]:
    textos = []
    for indice in range(quantas):
        if indice % 2:
            textos.append(
                "".join(gerador.choice(ALFABETO_ANTIGO) for _ in range(gerador.randint(0, 40)))
            )
        else:
            textos.append(_texto_de_fragmentos(gerador))
    return textos


def _cpf_gerado(g: random.Random) -> str:
    base = [g.randint(0, 9) for _ in range(9)]
    for tamanho in (10, 11):
        resto = sum(d * p for d, p in zip(base, range(tamanho, 1, -1), strict=False)) % 11
        base.append(0 if resto < 2 else 11 - resto)
    s = "".join(map(str, base))
    return g.choice([s, f"{s[:3]}.{s[3:6]}.{s[6:9]}-{s[9:]}"])


def _telefone_gerado(g: random.Random) -> str:
    def d(n: int) -> str:
        return "".join(g.choice("0123456789") for _ in range(n))

    return g.choice(
        [
            f"({d(2)}) 9{d(4)}-{d(4)}",
            f"+55 {d(2)} 9{d(4)}-{d(4)}",
            f"{d(2)}9{d(8)}",
            f"9{d(4)}-{d(4)}",
            "+44 20 7946 " + f"00{d(2)}",
            f"{d(2)} 9{d(4)} {d(4)}",
            f"55{d(2)}9{d(8)}",
        ]
    )


def _email_gerado(g: random.Random) -> str:
    local = g.choice(["cliente", "a.b", "x_1", "o'hara"])
    return local + "".join(g.choice("0123456789") for _ in range(g.randint(0, 3))) + "@example.com"


CONTEXTOS_DO_DIFERENCIAL = [
    "token=", "senha: ", "password=", "Bearer ", "Authorization: Token ", "Authorization: Digest ",
    "http://h.example.com/",
    "https://h.example.com/p?", "?x=", "#", "www.", "www.x.com/", ":", "::", ":a:b:", ".", "@",
    "=", "/", "[", "]", "192.0.2.1", "1.2.3.4", "::1", "fe80::", "a", "ff", "x", "1", "12", " ",
    "-", "_", '"', "'", "\\", "\u3164", "sk-", "eyJ", "AIza", "ghp_", ",", ";", "&",
]  # fmt: skip


def test_nada_que_o_saneador_anterior_mascarava_deixa_de_ser_mascarado() -> None:
    """Dado pessoal plantado entre gatilhos de regra nova não vaza mais que no saneador anterior.

    O saneador antigo recebe o texto ORIGINAL, não o que a etapa de segredo, URL e IP devolve, para
    um número cortado ao meio por regra nova aparecer como vazamento. Vazamento: seis dígitos
    seguidos do dado plantado visíveis no novo e escondidos no antigo, ou a parte local do e-mail.
    """
    gerador = random.Random(SEMENTE + 1)
    modelos = [_cpf_gerado, _telefone_gerado, _email_gerado]
    for _ in range(30_000):
        partes: list[str] = []
        plantados: list[str] = []
        for _ in range(gerador.randint(1, 8)):
            if gerador.random() < 0.35:
                valor = gerador.choice(modelos)(gerador)
                plantados.append(valor)
                partes.append(valor)
            else:
                partes.append(gerador.choice(CONTEXTOS_DO_DIFERENCIAL))
        texto = "".join(partes)
        novo = MARCAS.sub("", sanear_texto(texto).texto)
        antigo = MARCAS.sub("", anterior.sanear_texto(texto).texto)
        digitos_novos = "".join(c for c in novo if c.isdigit())
        digitos_antigos = "".join(c for c in antigo if c.isdigit())
        for valor in plantados:
            digitos = "".join(c for c in valor if c.isdigit())
            for k in range(len(digitos) - 5):
                janela = digitos[k : k + 6]
                assert janela not in digitos_novos or janela in digitos_antigos, (texto, novo)
            if "@" in valor and valor.split("@")[0] in novo:
                assert valor.split("@")[0] in antigo, (texto, novo, antigo)


def test_sem_gatilho_novo_o_resultado_e_identico_ao_do_saneador_anterior() -> None:
    iguais = 0
    escopo_novo = {TipoDado.SEGREDO, TipoDado.IP, TipoDado.URL, TipoDado.CARTAO}
    for texto in _entradas_do_diferencial(random.Random(SEMENTE + 2), 60_000):
        novo = sanear_texto(texto)
        if escopo_novo & set(novo.achados):
            continue
        assert novo.texto == anterior.sanear_texto(texto).texto, repr(texto)
        iguais += 1
    assert iguais > 30_000


# --- Vazamento: valor gerado de forma independente ------------------------------------------------

LETRAS = "abcdefghijklmnopqrstuvwxyz"
ALFANUMERICO = LETRAS + LETRAS.upper() + "0123456789"
CONTEXTOS = [
    "{} ", " {}", "({})", "[{}]", ", {}, ", "= {}", "{}.", "{};", "valor {} fim", "\n{}\n",
    "\"{}\"",
]  # fmt: skip


def _ipv4(g: random.Random) -> str:
    return ".".join(str(g.randint(0, 255)) for _ in range(4))


def _ipv6(g: random.Random) -> str:
    grupos = [format(g.randint(0, 0xFFFF), "x") for _ in range(8)]
    corte = g.randint(1, 6)
    if g.random() < 0.5:
        return ":".join(grupos)
    return ":".join(grupos[:corte]) + "::" + ":".join(grupos[corte + 2 :])


def _corpo(g: random.Random, tamanho: int, alfabeto: str = ALFANUMERICO) -> str:
    return "".join(g.choice(alfabeto) for _ in range(tamanho))


def _token(g: random.Random) -> str:
    modelos: list[Callable[[], str]] = [
        lambda: "gh" + g.choice("pousr") + "_" + _corpo(g, g.randint(20, 40)),
        lambda: "A" + g.choice("KS") + "IA" + _corpo(g, 16, "ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789"),
        lambda: "xox" + g.choice("abpr") + "-" + _corpo(g, g.randint(10, 30)),
        lambda: "sk-" + _corpo(g, g.randint(20, 48)),
        lambda: "EAA" + _corpo(g, g.randint(20, 60)),
        lambda: "AIza" + _corpo(g, 35),
        lambda: g.choice("spr") + "k_" + g.choice(["live", "test"]) + "_" + _corpo(g, 14),
        lambda: "eyJ" + _corpo(g, 8) + "." + _corpo(g, 10) + "." + _corpo(g, 12),
    ]
    return g.choice(modelos)()


def _casos_de_vazamento(g: random.Random) -> tuple[str, str]:
    """(texto, valor que não pode sobreviver)."""
    tipo = g.randint(0, 5)
    if tipo == 0:
        valor = _ipv4(g)
    elif tipo == 1:
        valor = _ipv6(g)
    elif tipo == 2:
        valor = _token(g)
    elif tipo == 3:
        valor = _corpo(g, g.randint(6, 24))
        chave = g.choice(["senha", "password", "token", "api_key", "secret", "X-Api-Key"])
        texto = f"antes {chave}{g.choice([': ', '=', ' = ', ':'])}{valor} depois"
        return texto, valor
    elif tipo == 4:
        valor = _corpo(g, g.randint(6, 24))
        caminho = "/".join(_corpo(g, 4, LETRAS) for _ in range(g.randint(0, 3)))
        consulta = g.choice(["?", "?x=1&", "#"]) + g.choice(["k=", "token=", "a="]) + valor
        return f"veja https://{_corpo(g, 6, LETRAS)}.example.com/{caminho}{consulta} ok", valor
    else:
        valor = _corpo(g, g.randint(6, 24))
        return f'{{"senha": "{valor}", "modo": "teste"}}', valor
    return g.choice(CONTEXTOS).format(valor), valor


def test_valor_sintetico_gerado_nunca_sobrevive() -> None:
    gerador = random.Random(SEMENTE + 3)
    for _ in range(40_000):
        texto, valor = _casos_de_vazamento(gerador)
        saneado = sanear_texto(texto).texto
        assert valor not in saneado, (texto, saneado)


# --- Falso positivo em texto comum ----------------------------------------------------------------


def _alteradas_pelas_regras_novas(gerar: Callable[[random.Random], str]) -> tuple[int, int]:
    """(textos que as regras novas alteram em relação ao saneador anterior, total)."""
    gerador = random.Random(SEMENTE + 4)
    total = 5_000
    alteradas = 0
    for _ in range(total):
        texto = gerar(gerador)
        if sanear_texto(texto).texto != anterior.sanear_texto(texto).texto:
            alteradas += 1
    return alteradas, total


def _data_barra(g: random.Random) -> str:
    return f"{g.randint(1, 28):02d}/{g.randint(1, 12):02d}/{g.randint(1990, 2030)}"


def _data_ponto(g: random.Random) -> str:
    return f"{g.randint(1, 28):02d}.{g.randint(1, 12):02d}.{g.randint(1990, 2030)}"


def _data_iso_com_hora(g: random.Random) -> str:
    return (
        f"{g.randint(1990, 2030)}-{g.randint(1, 12):02d}-{g.randint(1, 28):02d}"
        f"T{g.randint(0, 23):02d}:{g.randint(0, 59):02d}:{g.randint(0, 59):02d}"
        f".{g.randint(0, 999):03d}Z"
    )


def _versao(g: random.Random, partes: int) -> str:
    return "versão " + ".".join(str(g.randint(0, 99)) for _ in range(partes)) + " publicada"


def _preco(g: random.Random) -> str:
    return f"total R$ {g.randint(1, 999)}.{g.randint(0, 999):03d},{g.randint(0, 99):02d}"


def _numero(g: random.Random) -> str:
    return "pedido " + str(g.randint(1, 10 ** g.randint(1, 7)))


def _hora(g: random.Random) -> str:
    return f"às {g.randint(0, 23):02d}:{g.randint(0, 59):02d}:{g.randint(0, 59):02d}"


def _milhar_com_quatro_grupos(g: random.Random) -> str:
    grupos = [g.randint(1, 999)] + [g.randint(0, 999) for _ in range(3)]
    return "população " + ".".join(f"{n:03d}" if i else str(n) for i, n in enumerate(grupos))


@pytest.mark.parametrize(
    "gerar",
    [_data_barra, _data_ponto, _data_iso_com_hora, _preco, _numero, _hora]
    + [lambda g: _versao(g, 2), lambda g: _versao(g, 3)],
    ids=["data-barra", "data-ponto", "data-iso", "preco", "pedido", "hora", "versao-2", "versao-3"],
)
def test_texto_comum_nao_e_alterado_pelas_regras_novas(
    gerar: Callable[[random.Random], str],
) -> None:
    alteradas, _ = _alteradas_pelas_regras_novas(gerar)

    assert alteradas == 0


def test_falso_positivo_medido_versao_com_quatro_numeros() -> None:
    alteradas, total = _alteradas_pelas_regras_novas(lambda g: _versao(g, 4))

    # Todo `A.B.C.D` com A a D de 0 a 99 é um IP v4 válido: o falso positivo conhecido.
    assert alteradas == total


def test_falso_positivo_medido_numero_com_milhar_em_quatro_grupos() -> None:
    alteradas, total = _alteradas_pelas_regras_novas(_milhar_com_quatro_grupos)

    # Só vira `[ip]` (em vez de `[telefone]`) o número cujos quatro grupos fecham em 255.
    assert 0 < alteradas / total < 0.1


# --- Pureza ---------------------------------------------------------------------------------------

PROIBIDOS = {
    "time", "datetime", "random", "secrets", "os", "socket", "ssl", "urllib", "http", "uuid",
    "subprocess", "logging", "threading", "asyncio", "sqlalchemy", "psycopg", "cryptography",
}  # fmt: skip
ARQUIVOS = sorted((Path(__file__).resolve().parents[1] / "dominio").glob("saneamento*.py"))


def test_ha_dois_modulos_do_saneador() -> None:
    assert [a.name for a in ARQUIVOS] == ["saneamento.py", "saneamento_estruturado.py"]


@pytest.mark.parametrize("arquivo", ARQUIVOS, ids=[a.name for a in ARQUIVOS])
def test_saneador_nao_importa_banco_rede_relogio_aleatorio_nem_cifra(arquivo: Path) -> None:
    arvore = ast.parse(arquivo.read_text(encoding="utf-8"))
    importados: set[str] = set()
    for no in ast.walk(arvore):
        if isinstance(no, ast.Import):
            importados.update(alias.name for alias in no.names)
        elif isinstance(no, ast.ImportFrom) and no.module and no.level == 0:
            importados.add(no.module)
    assert not {m for m in importados if m.split(".")[0] in PROIBIDOS}, importados
    permitidos = sys.stdlib_module_names | {"pydantic", "contracts", "core"}
    assert {m for m in importados if m.split(".")[0] not in permitidos} == set()
    cifra = {
        m
        for m in importados
        if m.startswith("core.") and m != "core.base.dominio.saneamento_estruturado"
    }
    assert cifra == set()
