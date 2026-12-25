"""Executa as tools do modelo pelas portas de consulta, no escopo do turno (ADR-86, ADR-88)."""

from __future__ import annotations

from collections.abc import Callable

from contracts.catalogo import (
    ConsultaDeCatalogo,
    CursorInvalido,
    EscopoDoCatalogo,
    PaginaDeCatalogo,
    SemCatalogo,
)
from contracts.ferramentas import (
    Argumentos,
    ArgumentosDeBuscarItens,
    ChamadaDeFerramenta,
    CodigoDeErroDaFerramenta,
    ErroDeFerramenta,
    NomeDaFerramenta,
    ResultadoDeBuscarItens,
    ResultadoDeListarInformacoes,
    ler_argumentos,
)
from contracts.informacoes import ConsultaDeInformacoes
from contracts.provedor_de_modelo import RespostaDaFerramenta
from core.agente.servicos.limites import Disjuntor
from core.observabilidade.api import iniciar_span

type _Resultado = ResultadoDeBuscarItens | ResultadoDeListarInformacoes | ErroDeFerramenta

_INDISPONIVEL = ErroDeFerramenta(erro=CodigoDeErroDaFerramenta.INDISPONIVEL)


class Ferramentas:
    """O escopo vem do turno, nunca do modelo. Erro volta ao modelo como resultado."""

    def __init__(
        self,
        catalogo: ConsultaDeCatalogo,
        informacoes: ConsultaDeInformacoes,
        novo_disjuntor: Callable[[], Disjuntor],
    ) -> None:
        self._catalogo = catalogo
        self._informacoes = informacoes
        self._disjuntores = {nome: novo_disjuntor() for nome in NomeDaFerramenta}

    def executar(
        self, escopo: EscopoDoCatalogo, chamada: ChamadaDeFerramenta
    ) -> RespostaDaFerramenta:
        # O nome escrito pelo modelo só vai ao span se for de uma tool que existe.
        conhecida = chamada.nome in list(NomeDaFerramenta)
        with iniciar_span(
            f"agente.{chamada.nome if conhecida else 'ferramenta_desconhecida'}",
            {
                "fizzit.modulo": "agente",
                "fizzit.etapa": "tool",
                "fizzit.tenant": escopo.tenant_id,
                "gen_ai.operation.name": "execute_tool",
            },
        ) as span:
            argumentos = ler_argumentos(chamada)
            resultado = (
                argumentos
                if isinstance(argumentos, ErroDeFerramenta)
                else self._com_disjuntor(NomeDaFerramenta(chamada.nome), escopo, argumentos)
            )
            erro = isinstance(resultado, ErroDeFerramenta)
            span.definir_atributo("fizzit.resultado", "erro" if erro else "ok")
        return RespostaDaFerramenta(
            chamada=chamada.id, conteudo=resultado.model_dump_json(exclude_none=True), erro=erro
        )

    def _com_disjuntor(
        self, nome: NomeDaFerramenta, escopo: EscopoDoCatalogo, argumentos: Argumentos
    ) -> _Resultado:
        disjuntor = self._disjuntores[nome]
        if not disjuntor.permite():
            return _INDISPONIVEL
        try:
            resultado = self._consultar(escopo, argumentos)
        except Exception:  # noqa: BLE001 - a consulta que cai vira erro para o modelo, sem detalhe
            disjuntor.registrar(ok=False)
            return _INDISPONIVEL
        disjuntor.registrar(ok=True)
        return resultado

    def _consultar(self, escopo: EscopoDoCatalogo, argumentos: Argumentos) -> _Resultado:
        if not isinstance(argumentos, ArgumentosDeBuscarItens):
            return ResultadoDeListarInformacoes.de(self._informacoes.listar(escopo))
        try:
            pagina = self._catalogo.buscar(escopo, argumentos.filtro, argumentos.cursor)
        except CursorInvalido:
            return ErroDeFerramenta(erro=CodigoDeErroDaFerramenta.RECOMECE_A_BUSCA)
        if isinstance(pagina, PaginaDeCatalogo):
            return ResultadoDeBuscarItens.de(pagina)
        if isinstance(pagina, SemCatalogo):
            return ErroDeFerramenta(erro=CodigoDeErroDaFerramenta.SEM_CATALOGO)
        return ErroDeFerramenta(erro=CodigoDeErroDaFerramenta.RECOMECE_A_BUSCA)
