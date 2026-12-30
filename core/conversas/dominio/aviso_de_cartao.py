"""Aviso fixo para o cliente que manda número de cartão no chat (ADR-103, ADR-24). Sem banco."""

from __future__ import annotations

import re
from collections.abc import Iterable, Sequence
from itertools import accumulate, islice
from typing import TYPE_CHECKING, Final

from contracts.privacidade import MARCADOR_CARTAO, parece_numero_de_cartao
from core.midia.api import SEPARADOR_DE_DITADO, termina_em_cartao

if TYPE_CHECKING:  # só tipos: o domínio não carrega a api da entrada (que fala com o banco)
    from contracts.provedor_de_modelo import FalaDoCliente
    from core.entrada.api import Envelope

AVISO_DE_CARTAO: Final = (
    "Para sua segurança, não envie dados de cartão por aqui. "
    "Se você enviou, apague a mensagem. O pagamento é feito por Pix."
)
"""Só muda com aprovação de quem orienta o projeto. Não pede o cartão de novo nem ensina formato."""

_GRUPO: Final = re.compile("[0-9]+")
# Ponta de uma fala transcrita: só algarismos e o que não separa um ditado.
_PONTA: Final = re.compile(rf"(?:[0-9]|{SEPARADOR_DE_DITADO})*")
_NUMERICO: Final = "0123456789 \t\r\n./-"
# Onde terminam os grupos do cartão impresso (4-4-4-4, 4-6-5 e 4-6-4), por tamanho do número.
_FINS_DOS_GRUPOS: Final = {16: {4, 8, 12, 16}, 15: {4, 10, 15}, 14: {4, 10, 14}}


def _dividido(textos: list[str]) -> bool:
    """Cartão em até quatro mensagens seguidas, cortado entre os grupos impressos.

    Juntar o texto todo confundiria com cartão o cadastro mandado em mensagens curtas (celular, CPF
    e CEP): os números deles não terminam onde os grupos do cartão terminam. Amex e Diners exigem os
    três grupos separados: colados dois a dois, têm a forma de número da casa seguido de celular. O
    que a regra deixa passar está no README do módulo.
    """
    for i, primeiro in enumerate(textos):
        grupos = _GRUPO.findall(primeiro[len(primeiro.rstrip(_NUMERICO)) :])
        if not 1 <= len(grupos) <= 3:
            continue
        for texto in textos[i + 1 : i + 4]:
            grupos += _GRUPO.findall(texto[: len(texto) - len(texto.lstrip(_NUMERICO))])
            digitos, fins = "".join(grupos), set(accumulate(map(len, grupos)))
            for tamanho, permitidos in _FINS_DOS_GRUPOS.items():
                cortes = {fim for fim in fins if fim <= tamanho}
                if (
                    tamanho in fins
                    and (cortes <= permitidos if tamanho == 16 else cortes == permitidos)
                    and parece_numero_de_cartao(digitos[:tamanho])
                ):
                    return True
            if texto.strip(_NUMERICO):
                break
    return False


def _atravessa(grupos: list[str], corte: int) -> bool:
    """Há cartão com algarismos dos dois lados de `corte`. Começa no começo de um grupo e termina no
    fim de um, ou antes do CVV ou da validade colados a ele."""
    for inicio in range(max(0, corte - 19), corte):
        numero = ""
        for posicao in range(inicio, len(grupos)):
            antes = len(numero)
            numero += grupos[posicao]
            if posicao >= corte and termina_em_cartao(numero, antes):
                return True
            if len(numero) >= 19:
                break
    return False


def _ditado_dividido(textos: list[str]) -> bool:
    """Cartão dividido entre áudios, em turno com fala transcrita.

    A pontuação é a que o provedor escolher ao escrever o ditado, então a regra do escrito não
    serve: aqui vale qualquer corte, qualquer agrupamento e qualquer número de falas, desde que não
    haja palavra entre os algarismos (`SEPARADOR_DE_DITADO`). Fala sem algarismo nenhum ("hum",
    "peraí") não interrompe.
    """
    textos = [texto for texto in textos if _GRUPO.search(texto)]
    for i, primeiro in enumerate(textos):
        cauda = _PONTA.match(primeiro[::-1])
        grupos = _GRUPO.findall(cauda[0][::-1]) if cauda else []
        corte = len(grupos)
        if not corte:
            continue
        depois = 0  # algarismos já vistos depois do corte: um cartão não passa de 19
        for posterior in range(i + 1, len(textos)):
            texto = textos[posterior]
            cabeca = _PONTA.match(texto)
            ponta = cabeca[0] if cabeca else ""
            novos = _GRUPO.findall(ponta)
            grupos += novos
            depois += sum(map(len, novos))
            if novos and _atravessa(grupos, corte):
                return True
            if len(ponta) < len(texto) or depois >= 19:
                break
    return False


def aviso_de_cartao(
    envelopes: Iterable[Envelope], transcritas: Sequence[FalaDoCliente] = ()
) -> str | None:
    """O aviso, se alguma mensagem do turno trazia número com forma de cartão; senão, `None`.

    A entrada troca o número por `MARCADOR_CARTAO` antes de gravar, mensagem a mensagem. O cartão
    dividido em mensagens seguidas passa por ela, e é procurado aqui. Quem digita o marcador recebe
    o aviso, sem outro efeito.

    `transcritas` são as falas dos anexos, uma por anexo, na ordem: o cartão também pode vir falado,
    ou parte escrito e parte falado.
    """
    por_anexo = iter(transcritas)
    textos = []
    for envelope in envelopes:
        textos.append(envelope.texto or "")
        textos += [fala.texto for fala in islice(por_anexo, len(envelope.midias))]
    if transcritas:  # a mensagem só de áudio não tem texto e não pode afastar as partes
        textos = [texto for texto in textos if texto.strip()]
    if (
        any(MARCADOR_CARTAO in texto for texto in textos)
        or _dividido(textos)
        or (bool(transcritas) and _ditado_dividido(textos))
    ):
        return AVISO_DE_CARTAO
    return None
