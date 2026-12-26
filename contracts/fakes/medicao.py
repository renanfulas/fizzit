"""Fake do registro de fatos de medição v1 e casos de contrato. Contrato: medição v1."""

from __future__ import annotations

from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from functools import partial
from threading import Lock
from typing import Any, Protocol

from contracts.conta import ContaDivergente, TenantContext
from contracts.examples import medicao as exemplos
from contracts.fakes.canal import CasoDeContrato
from contracts.medicao import (
    ConversaAtribuida,
    ErroDeMedicao,
    FatoDeMedicao,
    GrupoDaConversa,
    GrupoDivergente,
    OrigemReutilizada,
    RegistroDeFatos,
    ResultadoDoRegistro,
    SugestaoElegivel,
)

CONTA = TenantContext(tenant_id="conta-aaaaaaaaaaaaaaaag", fuso_horario="America/Sao_Paulo")
OUTRA_CONTA = TenantContext(tenant_id="conta-bbbbbbbbbbbbbbbbr", fuso_horario="America/Sao_Paulo")


class RegistroDeFatosFalso:
    """``RegistroDeFatos`` em memória. ``total`` é gancho do ensaio."""

    def __init__(self) -> None:
        self._trava = Lock()
        self._fatos: dict[tuple[str, str, str], FatoDeMedicao] = {}
        self._grupos: dict[tuple[str, str], GrupoDaConversa] = {}

    def registrar(self, contexto: TenantContext, fato: FatoDeMedicao) -> ResultadoDoRegistro:
        if fato.tenant_id != contexto.tenant_id:
            raise ContaDivergente(contexto.tenant_id, fato.tenant_id)
        chave = (fato.tenant_id, fato.tipo, fato.origem)
        with self._trava:
            anterior = self._fatos.get(chave)
            if anterior is not None:
                if anterior != fato:
                    raise OrigemReutilizada
                return ResultadoDoRegistro.REPETIDO
            grupo = self._grupos.setdefault((fato.tenant_id, fato.conversa), fato.grupo)
            if grupo is not fato.grupo:
                raise GrupoDivergente
            self._fatos[chave] = fato
            return ResultadoDoRegistro.REGISTRADO

    def total(self, contexto: TenantContext) -> int:
        return sum(1 for conta, _, _ in self._fatos if conta == contexto.tenant_id)


class ImplementacaoDeMedicao(RegistroDeFatos, Protocol):
    """O registro mais a contagem que o ensaio lê."""

    def total(self, contexto: TenantContext) -> int:
        """Quantos fatos a conta tem gravados."""
        ...


def _tentar(acao: Callable[[], Any]) -> Any:
    try:
        return acao()
    except (ErroDeMedicao, ContaDivergente) as erro:
        return erro


def _exigir(condicao: bool, mensagem: str) -> None:
    if not condicao:
        raise AssertionError(mensagem)


def casos_de_contrato() -> list[CasoDeContrato]:
    """Casos de todo ``RegistroDeFatos``. Cada um recebe uma ``ImplementacaoDeMedicao`` vazia.

    A implementação precisa aceitar as contas ``CONTA`` e ``OUTRA_CONTA``.
    """
    atribuida = ConversaAtribuida.model_validate(exemplos.ATRIBUIDA)
    elegivel = SugestaoElegivel.model_validate(exemplos.ELEGIVEL)
    registrado, repetido = ResultadoDoRegistro.REGISTRADO, ResultadoDoRegistro.REPETIDO

    def tentar_e_contar(impl: Any, *chamadas: tuple[TenantContext, FatoDeMedicao]) -> Any:
        saidas = [_tentar(partial(impl.registrar, conta, fato)) for conta, fato in chamadas]
        return saidas, impl.total(CONTA), impl.total(OUTRA_CONTA)

    def verificar_repeticao(saida: Any) -> None:
        _exigir(saida == ([registrado, repetido], 1, 0), f"repetição contou de novo: {saida}")

    def verificar_reuso(saida: Any) -> None:
        (_, segundo, terceiro), total, _ = saida
        _exigir(isinstance(segundo, OrigemReutilizada), "origem reutilizada aceita")
        _exigir(terceiro is repetido and total == 1, "o primeiro fato não foi mantido")

    def verificar_tipos(saida: Any) -> None:
        _exigir(saida == ([registrado, registrado], 2, 0), "a origem não é por tipo de fato")

    def verificar_grupo(saida: Any) -> None:
        (_, segundo), total, _ = saida
        _exigir(isinstance(segundo, GrupoDivergente), "a conversa mudou de grupo")
        _exigir(total == 1, "fato do outro grupo gravado")

    def verificar_contas(saida: Any) -> None:
        _exigir(saida == ([registrado, registrado], 1, 1), "contas compartilham origem ou grupo")

    def verificar_conta_trocada(saida: Any) -> None:
        (erro,), total, outra = saida
        _exigir(isinstance(erro, ContaDivergente), "fato de outra conta aceito")
        _exigir((total, outra) == (0, 0), "fato de outra conta gravado")

    def concorrente(impl: Any) -> Any:
        with ThreadPoolExecutor(8) as executor:
            saidas = list(executor.map(lambda _: impl.registrar(CONTA, atribuida), range(16)))
        return saidas.count(registrado), saidas.count(repetido), impl.total(CONTA)

    def verificar_concorrente(saida: Any) -> None:
        _exigir(saida == (1, 15, 1), f"concorrência duplicou o fato: {saida}")

    sem_sugestao = GrupoDaConversa.SEM_SUGESTAO
    outro_conteudo = atribuida.model_copy(update={"conversa": elegivel.sugestao})
    outra_conta = atribuida.model_copy(
        update={"tenant_id": OUTRA_CONTA.tenant_id, "grupo": sem_sugestao}
    )
    mesma_origem = elegivel.model_copy(update={"origem": atribuida.origem})
    outro_grupo = elegivel.model_copy(update={"grupo": sem_sugestao})

    def caso(
        nome: str, verificar: Callable[[Any], None], *chamadas: tuple[TenantContext, FatoDeMedicao]
    ) -> CasoDeContrato:
        return CasoDeContrato(nome, lambda impl: tentar_e_contar(impl, *chamadas), verificar)

    primeiro = (CONTA, atribuida)
    return [
        caso("repetição não conta de novo", verificar_repeticao, primeiro, primeiro),
        caso(
            "origem reutilizada é recusada",
            verificar_reuso,
            primeiro,
            (CONTA, outro_conteudo),
            primeiro,
        ),
        caso("origem é por tipo de fato", verificar_tipos, primeiro, (CONTA, mesma_origem)),
        caso("conversa não muda de grupo", verificar_grupo, primeiro, (CONTA, outro_grupo)),
        caso("contas são independentes", verificar_contas, primeiro, (OUTRA_CONTA, outra_conta)),
        caso("fato de outra conta é recusado", verificar_conta_trocada, (OUTRA_CONTA, atribuida)),
        CasoDeContrato("concorrência grava um só", concorrente, verificar_concorrente),
    ]
