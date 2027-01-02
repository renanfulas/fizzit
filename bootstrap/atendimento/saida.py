"""O único arquivo do atendimento que escreve na saída do processo (ADR-112; C0.9).

Quem monta o processo cuida do que a trava de log não vê: o log das bibliotecas, os avisos do Python
e a exceção que ninguém captura. De tudo isso sai só de onde veio e o tipo do erro, nunca a
mensagem, que pode trazer o que o cliente escreveu, o corpo de um pedido ou um cabeçalho.

As linhas do próprio Fizzit são montadas aqui, com ids e vocabulário fechado. A única exceção são
as linhas `simulacao_*` (ADR-139): a fala que quem opera escreveu no roteiro e a resposta que ele
precisa ler para aprovar. Saem só com uma pessoa no terminal, e nunca levam mensagem de cliente.
"""

from __future__ import annotations

import logging
import sys
import threading
import uuid
from collections.abc import Iterable, Mapping
from pathlib import Path
from types import TracebackType
from typing import TextIO

from connectors.anthropic import MedidaDaChamada
from connectors.openai import MedidaDaTranscricao

_RAIZ_PROPRIA = "fizzit."
_processo = logging.getLogger("fizzit.atendimento")
_alerta = logging.getLogger("fizzit.alerta")


def alerta(
    modulo: str, motivo: str, conta: str, referencia: uuid.UUID | None, id: uuid.UUID
) -> None:
    _alerta.error(
        "alerta modulo=%s motivo=%s conta=%s referencia=%s id=%s",
        modulo,
        motivo,
        conta,
        referencia,
        id,
    )


def falha(etapa: str, conta: str, tipo: str) -> None:
    _processo.error("%s da conta %s falhou: %s", etapa, conta, tipo)


def caixa_divergente(conta: str, canal: str) -> None:
    """Diz qual canal conferir, que o alerta não leva. Sem os nomes das caixas."""
    _processo.error("a caixa do canal %s da conta %s não tem o nome declarado", canal, conta)


def sem_transcricao(conta: str, detalhe: str) -> None:
    """Por que o áudio não virou sugestão: motivo e código fechados, sem nada da conversa."""
    _processo.info("áudio sem sugestão: conta=%s motivo=%s", conta, detalhe)


def conta_nova(conta: str) -> None:
    """O id que o comando `novo-id` gerou, para quem opera copiar na configuração (ADR-105)."""
    _processo.info("id de conta novo: %s", conta)


def avisos(contagem: Mapping[str, int]) -> None:
    _processo.info("avisos desde a partida: %s", dict(contagem))


def chamada_ao_modelo(conta: str, medida: MedidaDaChamada) -> None:
    """Uma linha por chamada, para latência e custo. `entrada` é o que não passou pelo cache."""
    _processo.info(
        "chamada ao modelo: conta=%s modelo=%s resultado=%s ms=%d "
        "entrada=%s cache_gravado=%s cache_lido=%s saida=%s",
        conta,
        medida.modelo,
        medida.falha or "ok",
        medida.segundos * 1000,
        *(
            "-" if tokens is None else tokens
            for tokens in (medida.entrada, medida.cache_gravado, medida.cache_lido, medida.saida)
        ),
    )


def chamada_de_transcricao(conta: str, medida: MedidaDaTranscricao) -> None:
    """Uma linha por áudio mandado ao provedor, para latência e custo. Sem o texto."""
    _processo.info(
        "transcrição: conta=%s modelo=%s resultado=%s ms=%d bytes=%d segundos_de_audio=%s",
        conta,
        medida.modelo,
        medida.falha or "ok",
        medida.segundos * 1000,
        medida.bytes_do_audio,
        "-" if medida.segundos_de_audio is None else medida.segundos_de_audio,
    )


def evals_iniciados(conta: str, modelo: str, ensaios: int) -> None:
    _processo.info(
        "evals da conta %s: %s ensaios com o modelo %s, gastando na chave da conta",
        conta,
        ensaios,
        modelo,
    )


def modelo_sem_resposta(conta: str, codigo: str) -> None:
    """Nos evals ou na simulação: nada foi verificado."""
    _processo.error("conta %s: o modelo não respondeu (%s)", conta, codigo)


def evals_concluidos(
    conta: str,
    evidencia: str,
    aprovados: bool,
    acerto: Mapping[str, float],
    falhas: Mapping[str, Iterable[str]],
    entrada: int,
    saida: int,
) -> None:
    """Caso e tipo de falha, em vocabulário fechado. Nunca a fala nem a resposta."""
    _processo.info(
        "evals da conta %s: %s, evidencia=%s entrada=%s saida=%s acerto %s",
        conta,
        "aprovados" if aprovados else "reprovados",
        evidencia,
        entrada,
        saida,
        " ".join(f"{suite}={taxa:.0%}" for suite, taxa in sorted(acerto.items())),
    )
    for caso, achadas in sorted(falhas.items()):
        if achadas:
            _processo.error("  caso=%s falhas=%s", caso, ",".join(sorted(achadas)))


def simulacao_sugestao(numero: int, total: int, fala: str, texto: str) -> None:
    _simulacao(numero, total, fala)
    for linha in texto.splitlines():
        _processo.info("  sugestão: %s", _visivel(linha))


def simulacao_para_pessoa(numero: int, total: int, fala: str, motivo: str) -> None:
    _simulacao(numero, total, fala)
    _processo.info("  chama uma pessoa (%s)", motivo)


def simulacao_sem_sugestao(numero: int, total: int, fala: str, motivo: str) -> None:
    _simulacao(numero, total, fala)
    _processo.info("  sem sugestão (%s)", motivo)


def _simulacao(numero: int, total: int, fala: str) -> None:
    _processo.info("simulação %s de %s", numero, total)
    _processo.info("  cliente: %s", _visivel(fala))


def _visivel(texto: str) -> str:
    """Caractere de controle sai escrito: um ANSI colado num texto não apaga a linha que a pessoa
    vai aprovar."""
    return "".join(
        letra if letra.isprintable() or letra in "\u200d\xa0" else ascii(letra)[1:-1]
        for letra in texto
    )


def simulacao_pergunta(aprova: str, reprova: str) -> None:
    _processo.info(
        'leu as respostas? digite "%s" para publicar ou "%s" para reprovar', aprova, reprova
    )


def copiloto_publicado(conta: str, marca: str, loja: str, versao: int, identificador: str) -> None:
    _processo.info(
        "copiloto da conta %s, marca %s, loja %s: versão %s publicada (%s)",
        conta,
        marca,
        loja,
        versao,
        identificador,
    )


def copiloto_sem_cracha(conta: str, loja: str) -> None:
    _processo.error(
        "conta %s, loja %s: o bot não tem crachá nesta loja e o copiloto não vai sugerir nada",
        conta,
        loja,
    )


def loja_cadastrada(conta: str, marca: uuid.UUID, loja: uuid.UUID) -> None:
    """Os ids que quem opera copia para o catálogo na configuração."""
    _processo.info("conta %s: marca=%s loja=%s", conta, marca, loja)


def catalogo_publicado(conta: str, marca: str, loja: str, versao: int, itens: int) -> None:
    _processo.info(
        "catálogo da conta %s, marca %s, loja %s: versão %s publicada com %s itens",
        conta,
        marca,
        loja,
        versao,
        itens,
    )


def catalogo_sem_mudanca(conta: str, marca: str, loja: str) -> None:
    _processo.info(
        "catálogo da conta %s, marca %s, loja %s: a planilha não mudou", conta, marca, loja
    )


def catalogo_indisponivel(conta: str, marca: str, loja: str, codigo: str) -> None:
    _processo.error(
        "catálogo da conta %s, marca %s, loja %s: planilha sem publicar (%s)",
        conta,
        marca,
        loja,
        codigo,
    )


def catalogo_recusado(
    conta: str,
    marca: str,
    loja: str,
    erros: Iterable[tuple[int | None, str | None, str]],
    total: int,
) -> None:
    """Onde corrigir: linha, campo e motivo, em vocabulário fechado. Nunca o que está na célula."""
    _processo.error(
        "catálogo da conta %s, marca %s, loja %s: recusado, erros=%s", conta, marca, loja, total
    )
    for linha, campo, motivo in erros:
        _processo.error("  linha=%s campo=%s motivo=%s", linha or "-", campo or "-", motivo)


class _SemTextoDeFora(logging.Filter):
    """Registro que não é do Fizzit perde a mensagem, os argumentos e o traceback."""

    def filter(self, record: logging.LogRecord) -> bool:
        if not record.name.startswith(_RAIZ_PROPRIA):
            tipo = record.exc_info[0] if record.exc_info else None
            record.msg = "a biblioteca registrou um evento (erro=%s)"
            record.args = ("nenhum" if tipo is None else tipo.__name__,)
            record.exc_info, record.exc_text, record.stack_info = None, None, None
        return True


def manipulador(fluxo: TextIO | None = None) -> logging.Handler:
    saida = logging.StreamHandler(fluxo)
    saida.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s %(message)s"))
    saida.addFilter(_SemTextoDeFora())
    return saida


def _onde(rastro: TracebackType | None) -> str:
    """Arquivo e linha do ponto que levantou: é código, não dado."""
    while rastro is not None and rastro.tb_next is not None:
        rastro = rastro.tb_next
    if rastro is None:
        return "?"
    return f"{Path(rastro.tb_frame.f_code.co_filename).name}:{rastro.tb_lineno}"


def _solta(nome_do_tipo: str, rastro: TracebackType | None) -> None:
    _processo.error("exceção não tratada: %s em %s", nome_do_tipo, _onde(rastro))


def instalar(fluxo: TextIO | None = None) -> None:
    """Deixa este manipulador como único destino do log e cobre as exceções soltas."""
    raiz = logging.getLogger()
    raiz.handlers[:] = [manipulador(fluxo)]
    raiz.setLevel(logging.INFO)
    logging.captureWarnings(True)
    sys.excepthook = lambda tipo, valor, rastro: _solta(tipo.__name__, rastro)
    threading.excepthook = lambda dados: _solta(dados.exc_type.__name__, dados.exc_traceback)
    sys.unraisablehook = lambda dados: _solta(dados.exc_type.__name__, dados.exc_traceback)
