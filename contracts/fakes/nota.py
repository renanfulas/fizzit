"""Fake da nota privada v1 e casos de contrato. Contrato: nota v1."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Protocol

from contracts.canal import CanalDivergente, CanalRef, ConversaNoCanal
from contracts.examples import nota as exemplos
from contracts.fakes.canal import CasoDeContrato
from contracts.fakes.conta import outra_conta_ficticia
from contracts.nota import (
    ConsultaDeNota,
    NotaExposta,
    NotaPublicada,
    PedidoDeNota,
    PublicadorDeNota,
)
from contracts.provedor import (
    ChaveDeOperacaoReutilizada,
    ConsultaIndisponivel,
    ErroDeProvedor,
    NaoLocalizado,
    OperacaoDesconhecida,
    OperacaoRecusada,
)


@dataclass
class _Mensagem:
    pedido: PedidoDeNota
    id_externo: str
    privada: bool = True
    visivel: bool = True


class NotasFalsas:
    """Publicador e consulta de um canal, em memória. Os outros métodos são ganchos do ensaio.

    ``prova_ausencia=False`` imita quem nunca prova que a nota não saiu (o Chatwoot).
    """

    def __init__(self, canal: CanalRef | None = None, *, prova_ausencia: bool = True) -> None:
        self._canal = canal or ConversaNoCanal.model_validate(exemplos.CONVERSA).canal
        self._prova_ausencia = prova_ausencia
        self._mensagens: list[_Mensagem] = []
        self._proxima: str | None = None
        self._leitura_fora = False

    def publicar(self, pedido: PedidoDeNota) -> NotaPublicada:
        try:
            achada = self._achar(pedido.conversa, pedido.chave)
        except ConsultaIndisponivel:
            achada = None
            sem_leitura = True
        else:
            sem_leitura = False
        if sem_leitura:
            raise OperacaoRecusada("leitura_indisponivel", definitiva=False)
        if achada is not None:
            if achada.pedido != pedido:
                raise ChaveDeOperacaoReutilizada("chave já usada com outra nota")
            return self._recibo(achada)
        proxima, self._proxima = self._proxima, None
        if proxima == "recusar":
            raise OperacaoRecusada("recusa_simulada", definitiva=True)
        mensagem = _Mensagem(
            pedido,
            str(1001 + len(self._mensagens)),
            privada=proxima != "expor",
            visivel=proxima != "atrasar",
        )
        self._mensagens.append(mensagem)
        if proxima in ("perder", "atrasar", "omitir"):
            raise OperacaoDesconhecida
        return self._recibo(mensagem)

    def consultar_por_chave(
        self, conversa: ConversaNoCanal, chave: str
    ) -> NotaPublicada | NaoLocalizado:
        achada = self._achar(conversa, chave)
        if achada is not None:
            return self._recibo(achada)
        pendente = any(not mensagem.visivel for mensagem in self._mensagens)
        return NaoLocalizado(conclusiva=self._prova_ausencia and not pendente)

    def _achar(self, conversa: ConversaNoCanal, chave: str) -> _Mensagem | None:
        if conversa.canal != self._canal:
            raise CanalDivergente("conversa de outro canal")
        if self._leitura_fora:
            raise ConsultaIndisponivel("fora_do_ar")
        achadas = [
            m
            for m in self._mensagens
            if m.visivel and m.pedido.conversa == conversa and m.pedido.chave == chave
        ]
        if len(achadas) > 1:
            raise ConsultaIndisponivel("nota_duplicada")
        return achadas[0] if achadas else None

    @staticmethod
    def _recibo(mensagem: _Mensagem) -> NotaPublicada:
        if not mensagem.privada:
            raise NotaExposta
        return NotaPublicada(
            chave=mensagem.pedido.chave,
            conversa=mensagem.pedido.conversa,
            id_externo=mensagem.id_externo,
        )

    def recusar(self) -> None:
        self._proxima = "recusar"

    def perder_resposta(self) -> None:
        self._proxima = "perder"

    def atrasar(self) -> None:
        self._proxima = "atrasar"

    def omitir_privacidade(self) -> None:
        self._proxima = "omitir"

    def expor(self) -> None:
        self._proxima = "expor"

    def derrubar_leitura(self) -> None:
        self._leitura_fora = True

    def criadas(self) -> int:
        return len(self._mensagens)

    def publicas(self) -> int:
        return sum(not mensagem.privada for mensagem in self._mensagens)


class ImplementacaoDeNota(PublicadorDeNota, ConsultaDeNota, Protocol):
    """As duas portas mais os ganchos do provedor de teste. Cada gancho vale na próxima criação."""

    def recusar(self) -> None:
        """O provedor recusa, com prova de que nada foi criado."""
        ...

    def perder_resposta(self) -> None:
        """A nota é criada e a resposta se perde."""
        ...

    def atrasar(self) -> None:
        """A resposta se perde e a nota ainda não aparece na leitura."""
        ...

    def omitir_privacidade(self) -> None:
        """A nota é criada privada, mas a resposta não diz se é privada; a leitura diz."""
        ...

    def expor(self) -> None:
        """O provedor cria a mensagem como pública, apesar do pedido, e diz isso."""
        ...

    def derrubar_leitura(self) -> None:
        """Toda leitura falha daqui em diante."""
        ...

    def criadas(self) -> int:
        """Mensagens criadas no provedor, de qualquer visibilidade."""
        ...

    def publicas(self) -> int:
        """Mensagens que o cliente vê."""
        ...


def _tentar(acao: Callable[[], Any]) -> Any:
    try:
        return acao()
    except (ErroDeProvedor, CanalDivergente) as erro:
        return erro


def _exigir(condicao: bool, mensagem: str) -> None:
    if not condicao:
        raise AssertionError(mensagem)


def _exigir_erro(saida: Any, tipo: type[Exception]) -> None:
    _exigir(isinstance(saida, tipo), f"esperava {tipo.__name__}, veio {type(saida).__name__}")
    _exigir(saida.__cause__ is None and saida.__context__ is None, "erro com a cadeia original")


def casos_de_contrato(pedido: PedidoDeNota | None = None) -> list[CasoDeContrato]:
    """Casos das duas portas. Cada um recebe uma ``ImplementacaoDeNota`` nova, do canal do pedido.

    Sem ``pedido``, vale o de ``contracts/examples/nota.py``.
    """
    nota = pedido or PedidoDeNota.model_validate(exemplos.PEDIDO)
    outro_texto = nota.model_copy(update={"texto": "Outra sugestão."})
    canal = nota.conversa.canal
    alheias = [
        nota.conversa.model_copy(update={"canal": canal.model_copy(update=mudanca)})
        for mudanca in (
            {"id": f"{canal.id}-x"},
            {"tenant_id": outra_conta_ficticia(canal.tenant_id)},
        )
    ]

    def caso(
        nome: str,
        verificar: Callable[[list[Any], int], None],
        *passos: Callable[[Any], Any],
        publicas: int = 0,
    ) -> CasoDeContrato:
        def executar(impl: Any) -> Any:
            saidas = [_tentar(lambda p=p: p(impl)) for p in passos]  # type: ignore[misc]
            return saidas, impl.criadas(), impl.publicas()

        def conferir(saida: Any) -> None:
            saidas, criadas, vistas = saida
            _exigir(vistas == publicas, "o cliente viu a nota")
            verificar(saidas, criadas)

        return CasoDeContrato(nome, executar, conferir)

    def publicar(impl: Any) -> Any:
        return impl.publicar(nota)

    def consultar(impl: Any) -> Any:
        return impl.consultar_por_chave(nota.conversa, nota.chave)

    def _recibo(saida: Any) -> None:
        _exigir(isinstance(saida, NotaPublicada), f"sem recibo: {type(saida).__name__}")
        _exigir(
            (saida.chave, saida.conversa) == (nota.chave, nota.conversa), "recibo de outra nota"
        )

    def publica(saidas: list[Any], criadas: int) -> None:
        for saida in saidas:
            _recibo(saida)
        _exigir(len(set(saidas)) == 1 and criadas == 1, "a chave criou outra nota")

    def reuso(saidas: list[Any], criadas: int) -> None:
        _exigir_erro(saidas[1], ChaveDeOperacaoReutilizada)
        _exigir(criadas == 1, "chave reutilizada criou outra nota")

    def desconhecida(saidas: list[Any], criadas: int) -> None:
        _exigir_erro(saidas[1], OperacaoDesconhecida)
        _recibo(saidas[2])
        _exigir(criadas == 1, "repetiu sem prova")

    def atrasada(saidas: list[Any], criadas: int) -> None:
        _exigir_erro(saidas[1], OperacaoDesconhecida)
        _exigir(saidas[2] == NaoLocalizado(conclusiva=False), "ausência dada como prova")
        _exigir(criadas == 1, "repetiu sem prova")

    def recusada(saidas: list[Any], criadas: int) -> None:
        _exigir_erro(saidas[1], OperacaoRecusada)
        _exigir(isinstance(saidas[2], NaoLocalizado) and criadas == 0, "recusa criou mensagem")

    def exposta(saidas: list[Any], criadas: int) -> None:
        for saida in saidas[1:]:
            _exigir_erro(saida, NotaExposta)
        _exigir(criadas == 1, "nota exposta foi repetida")

    def sem_leitura(saidas: list[Any], criadas: int) -> None:
        _exigir_erro(saidas[1], ConsultaIndisponivel)
        _exigir_erro(saidas[2], OperacaoRecusada)
        _exigir(not saidas[2].definitiva and criadas == 0, "publicou sem conseguir ler")

    def divergente(saidas: list[Any], criadas: int) -> None:
        for saida in saidas:
            _exigir_erro(saida, CanalDivergente)
        _exigir(criadas == 0, "publicou em outro canal ou conta")

    def em(conversa: ConversaNoCanal) -> list[Callable[[Any], Any]]:
        return [
            lambda i: i.publicar(nota.model_copy(update={"conversa": conversa})),
            lambda i: i.consultar_por_chave(conversa, nota.chave),
        ]

    return [
        caso("publica uma vez, com recibo", publica, publicar, publicar, consultar),
        caso(
            "chave com outro texto é recusada", reuso, publicar, lambda i: i.publicar(outro_texto)
        ),
        caso(
            "tempo esgotado é desconhecido e se consulta",
            desconhecida,
            lambda i: i.perder_resposta(),
            publicar,
            consultar,
        ),
        caso(
            "privacidade não informada é desconhecida",
            desconhecida,
            lambda i: i.omitir_privacidade(),
            publicar,
            consultar,
        ),
        caso(
            "nota que ainda não aparece não é ausência",
            atrasada,
            lambda i: i.atrasar(),
            publicar,
            consultar,
        ),
        caso("recusa não cria mensagem", recusada, lambda i: i.recusar(), publicar, consultar),
        caso(
            "nota exposta é erro próprio e não se repete",
            exposta,
            lambda i: i.expor(),
            publicar,
            consultar,
            publicar,
            publicas=1,
        ),
        caso(
            "sem leitura não publica",
            sem_leitura,
            lambda i: i.derrubar_leitura(),
            consultar,
            publicar,
        ),
        caso("outro canal ou conta é recusado", divergente, *em(alheias[0]), *em(alheias[1])),
    ]
