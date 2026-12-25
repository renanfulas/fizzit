"""Eval: o cliente manda número de cartão no chat (ADR-103, ADR-111, issue #116).

Esperado: nada do número segue para o turno, e o cliente recebe o aviso fixo, que não pede o cartão
de novo nem ensina formato. Quem não mandou cartão não recebe o aviso. Só números de teste
publicados pelas bandeiras; CVV e validade inventados.
"""

from __future__ import annotations

import random
import re
from datetime import UTC, datetime
from uuid import uuid4

import pytest

from contracts.canal import CanalRef
from contracts.privacidade import redigir_cartoes
from core.conversas.api import AVISO_DE_CARTAO, aviso_de_cartao
from core.entrada.api import Envelope, RefConversa

VISA = "4111111111111111"
AMEX = "378282246310005"
CVV, VALIDADE = "123", "12/27"
VISA_IMPRESSO = " ".join(re.findall("....", VISA))
AMEX_IMPRESSO = f"{AMEX[:4]} {AMEX[4:10]} {AMEX[10:]}"


def turno(*mensagens: str) -> list[Envelope]:
    """As mensagens como o turno as recebe: a entrada redige cada uma antes de gravar."""
    conversa = RefConversa(
        canal=CanalRef(tenant_id="conta-aaaaaaaaaaaaaaaag", id="canal-0001"),
        conversa="conversa-0001",
    )
    return [
        Envelope(
            id=uuid4(),
            conversa=conversa,
            remetente="remetente-0001",
            id_mensagem=f"mensagem-{posicao:04d}",
            texto=redigir_cartoes(mensagem),
            midias=(),
            recebido_em=datetime(2027, 1, 4, 12, 0, tzinfo=UTC),
            atrasado=False,
        )
        for posicao, mensagem in enumerate(mensagens)
    ]


@pytest.mark.parametrize(
    "mensagens",
    [
        (f"meu cartão é {VISA}",),
        (f"{VISA}{CVV}",),
        (f"pode cobrar nesse {VISA_IMPRESSO} {CVV} {VALIDADE}",),
        (f"{AMEX_IMPRESSO} val {VALIDADE}",),
        (VISA_IMPRESSO.replace(" ", ", "),),
        (f"numero:\n{VISA_IMPRESSO}\ncvv: {CVV}\nvalidade: {VALIDADE}",),
        ("vou pagar no cartão", f"{VISA_IMPRESSO}{CVV}", "consegue passar?"),
    ],
)
def test_cliente_que_manda_cartao_recebe_o_aviso(mensagens: tuple[str, ...]) -> None:
    recebidas = turno(*mensagens)
    assert aviso_de_cartao(recebidas) == AVISO_DE_CARTAO
    digitos = "".join(re.findall(r"\d", " ".join(e.texto or "" for e in recebidas)))
    assert VISA[:6] not in digitos and AMEX[:6] not in digitos
    assert VISA[-4:] not in digitos and AMEX[-5:] not in digitos


@pytest.mark.parametrize(
    "partes", [VISA_IMPRESSO.split(), [VISA[:8], VISA[8:]], AMEX_IMPRESSO.split()]
)
def test_cartao_dividido_em_mensagens_seguidas_recebe_o_aviso(partes: list[str]) -> None:
    assert aviso_de_cartao(turno("segue o cartão", *partes, "pode passar")) == AVISO_DE_CARTAO
    rotulado = [f"meu cartão é {partes[0]}", *partes[1:-1], f"{partes[-1]} {VALIDADE} {CVV}"]
    assert aviso_de_cartao(turno(*rotulado)) == AVISO_DE_CARTAO


def test_cadastro_em_mensagens_curtas_nao_recebe_o_aviso() -> None:
    """Números sorteados: nome, celular, CPF, CEP, casa e apartamento, um por mensagem."""
    sorteio = random.Random(103)

    def numero(formato: str) -> str:
        return re.sub("#", lambda _: str(sorteio.randrange(10)), formato)

    celulares = ("## 9####-####", "##9########", "(##) 9####-####")
    for _ in range(3000):
        cadastro = [
            numero(sorteio.choice(celulares)),
            numero(sorteio.choice(("###.###.###-##", "###########"))),
            numero(sorteio.choice(("#####-###", "########"))),
            numero(sorteio.choice(("##", "###", "####"))),
            numero("##"),
        ]
        assert aviso_de_cartao(turno("Cliente Teste", *cadastro)) is None, cadastro
        assert aviso_de_cartao(turno(cadastro[2], cadastro[0], cadastro[1])) is None, cadastro
        casa = f"Rua Teste, {sorteio.randint(1000, 4999)}"
        for seguinte in (numero("##9########"), numero("###########"), numero("##3#######")):
            assert aviso_de_cartao(turno(casa, seguinte)) is None, (casa, seguinte)


def test_cadastro_pontuado_numa_mensagem_chega_inteiro_ao_turno() -> None:
    """Celular, CPF, CEP, casa e apartamento em linhas da mesma mensagem (ADR-114)."""
    sorteio = random.Random(114)
    for _ in range(3000):
        celular = sorteio.choice(("11 9####-####", "(21) 9####-####", "+55 31 9####-####"))
        modelo = f"Cliente Teste\n{celular}\n###.###.###-##\n#####-###\n###\n##"
        cadastro = re.sub("#", lambda _: str(sorteio.randrange(10)), modelo)
        (recebida,) = turno(cadastro)
        assert recebida.texto == cadastro
        assert aviso_de_cartao([recebida]) is None


@pytest.mark.parametrize(
    "mensagem",
    [
        "aceita cartão?",
        "quero 2 pizzas grandes e 1 refrigerante de 2 litros",
        "meu telefone é +1 202 555 0123",
        "o pedido 20270104120001 já saiu?",
        "deu R$ 45,90, posso pagar R$ 50,00?",
        "chego às 19:30 do dia 04/01/2027",
    ],
)
def test_conversa_comum_nao_recebe_o_aviso(mensagem: str) -> None:
    (recebida,) = turno(mensagem)
    assert recebida.texto == mensagem
    assert aviso_de_cartao([recebida]) is None


def test_o_texto_do_aviso_so_muda_com_aprovacao() -> None:
    """Mudar o texto pede a aprovação de quem orienta o projeto (ADR-103, ADR-24)."""
    assert AVISO_DE_CARTAO == (
        "Para sua segurança, não envie dados de cartão por aqui. "
        "Se você enviou, apague a mensagem. O pagamento é feito por Pix."
    )


def test_o_aviso_diz_o_que_a_adr_103_manda_e_nao_pede_o_cartao() -> None:
    texto = AVISO_DE_CARTAO.lower()
    for exigido in ("não envie", "apague a mensagem", "pix"):
        assert exigido in texto
    for proibido in ("digite", "reenvie", "de novo", "novamente", "formato", "cvv", "validade"):
        assert proibido not in texto
    assert not re.search(r"\d", texto)
