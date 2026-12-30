"""Fake do pagamento v1 e casos de contrato compartilhados. Contrato: pagamento v1.

- ``PagamentoFalso``: o provedor de uma empresa, em memória. ``provedor``, ``consulta`` e
  ``avisos`` são objetos separados; os outros métodos são ganchos do ensaio.
- ``casos_de_contrato``: para o conector, que os roda com respostas sintéticas e sem rede.
- ``casos_do_link``: os que o link de pagamento acrescenta (recusa neutra do e-mail e lista por
  período). Lista à parte, para o conector escrito antes dela seguir passando na primeira.
"""

from __future__ import annotations

import hashlib
import hmac
import json
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from typing import Any, Protocol

from contracts.conta import EmpresaRef
from contracts.dinheiro import Moeda, Money
from contracts.fakes.canal import CasoDeContrato
from contracts.pagamento import (
    COBRANCA_CONTESTADA,
    EMAIL_DO_PAGADOR_AUSENTE,
    EMAIL_DO_PAGADOR_INVALIDO,
    LISTA_INCOMPLETA,
    AvisoDePagamento,
    CapacidadesDePagamento,
    Cobranca,
    CobrancaIlegivel,
    ConsultaDePagamento,
    EmpresaDivergente,
    ErroDePagamento,
    EstadoDaCobranca,
    EstadoDoEstorno,
    Estorno,
    EstornoPorPessoa,
    LeitorDeAvisoDePagamento,
    ListagemDeCobrancas,
    Pagador,
    PedidoDeCancelamento,
    PedidoDeCobranca,
    PedidoDeEstorno,
    PeriodoDeCobrancas,
    ProvedorDePagamento,
)
from contracts.pedido import PedidoRef
from contracts.provedor import (
    AvisoNaoAutenticado,
    ChaveDeOperacaoReutilizada,
    ConsultaIndisponivel,
    ErroDeProvedor,
    NaoLocalizado,
    OperacaoDesconhecida,
    OperacaoRecusada,
)

EMPRESA_FICTICIA = EmpresaRef(tenant_id="conta-aaaaaaaaaaaaaaaag", id="empresa-0001")
_E = EstadoDaCobranca


def cobranca_ficticia(chave: str = "cobranca-0001", centavos: int = 4800) -> PedidoDeCobranca:
    """Pedido em BRL, com pagador e vencimento do ensaio (não é sugestão para loja)."""
    return PedidoDeCobranca(
        chave=chave,
        empresa=EMPRESA_FICTICIA,
        pedido=PedidoRef(tenant_id=EMPRESA_FICTICIA.tenant_id, id="pedido-0001"),
        revisao=2,
        valor=Money(centavos=centavos, moeda=Moeda.BRL),
        expira_em=datetime(2027, 1, 15, 12, 30, tzinfo=UTC),
        pagador=Pagador(email="cliente@example.com"),
    )


@dataclass(frozen=True)
class AvisoRecebido:
    """O que chega pela rota do webhook, na ordem dos parâmetros de ``ler``."""

    cabecalhos: Mapping[str, str]
    corpo: bytes
    consulta: Mapping[str, str]


@dataclass
class _Estado:
    empresa: EmpresaRef
    localiza_cobranca: bool
    localiza_estorno: bool
    exige_email: bool
    agora: datetime
    segredo: bytes = b"segredo-ficticio"
    cobrancas: dict[str, Cobranca] = field(default_factory=dict)
    estornos: dict[str, Estorno] = field(default_factory=dict)
    pedidos: dict[str, object] = field(default_factory=dict)
    proxima: str | None = None
    leitura_fora: bool = False
    lista: bool = True
    lista_cortada: bool = False
    criadas: dict[str, datetime] = field(default_factory=dict)
    por_fora: int = 0
    sem_traducao: dict[str, str] = field(default_factory=dict)

    def antes(self, pedido: Any) -> bool:
        """Confere empresa e chave; devolve se a chave é repetida."""
        if pedido.empresa != self.empresa:
            raise EmpresaDivergente("pedido de outra empresa")
        anterior = self.pedidos.get(pedido.chave)
        if anterior is not None and anterior != pedido:
            raise ChaveDeOperacaoReutilizada("chave já usada com outra operação")
        if anterior is None and self.proxima == "recusar":
            self.proxima = None
            raise OperacaoRecusada("recusa_simulada", definitiva=True)
        if anterior is None and self.proxima == "recusar_email":
            self.proxima = None
            raise OperacaoRecusada(EMAIL_DO_PAGADOR_INVALIDO, definitiva=True)
        return anterior is not None

    def depois(self, pedido: Any) -> None:
        """Registra a operação feita e, se o ensaio pediu, perde a resposta."""
        self.pedidos[pedido.chave] = pedido
        if self.proxima == "perder":
            self.proxima = None
            raise OperacaoDesconhecida

    def ler(self) -> None:
        if self.leitura_fora:
            raise ConsultaIndisponivel("fora_do_ar")

    def traduzir(self, cobranca: Cobranca | None) -> Cobranca | None:
        """Cobrança que o contrato não sabe dizer é falha de leitura, nunca a mais parecida."""
        if cobranca is not None and cobranca.id_externo in self.sem_traducao:
            raise ConsultaIndisponivel(self.sem_traducao[cobranca.id_externo])
        return cobranca


class _ProvedorFalso:
    def __init__(self, estado: _Estado) -> None:
        self._estado = estado

    def descrever(self) -> CapacidadesDePagamento:
        return CapacidadesDePagamento(
            localiza_cobranca_por_chave=self._estado.localiza_cobranca,
            localiza_estorno_por_chave=self._estado.localiza_estorno,
            exige_email_do_pagador=self._estado.exige_email,
            cancela=True,
            estorna=True,
            estorna_em_parte=True,
            validade_minima=None,
            validade_maxima=None,
            lista_cobrancas_por_periodo=self._estado.lista,
        )

    def cobrar(self, pedido: PedidoDeCobranca) -> Cobranca:
        e = self._estado
        if e.antes(pedido):
            return next(c for c in e.cobrancas.values() if c.chave == pedido.chave)
        if e.exige_email and pedido.pagador is None:
            raise OperacaoRecusada(EMAIL_DO_PAGADOR_AUSENTE, definitiva=True)
        if pedido.expira_em <= e.agora:
            raise OperacaoRecusada("vencimento_no_passado", definitiva=True)
        numero = len(e.cobrancas) + 1
        cobranca = Cobranca(
            chave=pedido.chave,
            empresa=pedido.empresa,
            id_externo=f"prov-{numero:04}",
            estado=_E.ABERTA,
            valor=pedido.valor,
            pix=f"PIX-FICTICIO-{numero:04}",
            expira_em=pedido.expira_em,
            lida_em=e.agora,
        )
        e.cobrancas[cobranca.id_externo] = cobranca
        e.criadas[cobranca.id_externo] = e.agora
        e.depois(pedido)
        return cobranca

    def cancelar(self, pedido: PedidoDeCancelamento) -> Cobranca:
        e = self._estado
        repetida = e.antes(pedido)
        cobranca = e.cobrancas.get(pedido.cobranca)
        if cobranca is None:
            raise OperacaoRecusada("cobranca_inexistente", definitiva=True)
        if cobranca.estado is _E.ABERTA:
            cobranca = cobranca.model_copy(update={"estado": _E.CANCELADA})
            e.cobrancas[pedido.cobranca] = cobranca
        if not repetida:
            e.depois(pedido)
        return cobranca

    def estornar(self, pedido: PedidoDeEstorno) -> Estorno:
        e = self._estado
        if e.antes(pedido):
            return e.estornos[pedido.chave]
        cobranca = e.cobrancas.get(pedido.cobranca)
        pago = cobranca.valor_pago if cobranca else None
        if cobranca is None or pago is None:
            raise OperacaoRecusada("sem_pagamento", definitiva=True)
        total = pedido.valor.somar(cobranca.valor_estornado or Money.zero(pago.moeda))
        if total.centavos > pago.centavos:
            raise OperacaoRecusada("acima_do_pago", definitiva=True)
        estado = _E.ESTORNADA if total == pago else _E.ESTORNADA_EM_PARTE
        e.cobrancas[pedido.cobranca] = cobranca.model_copy(
            update={"estado": estado, "valor_estornado": total}
        )
        estorno = Estorno(
            chave=pedido.chave,
            empresa=pedido.empresa,
            cobranca=pedido.cobranca,
            id_externo=f"est-{len(e.estornos) + 1:04}",
            estado=EstadoDoEstorno.EFETIVADO,
            valor=pedido.valor,
            lido_em=e.agora,
        )
        e.estornos[pedido.chave] = estorno
        e.depois(pedido)
        return estorno


class _ConsultaFalsa:
    def __init__(self, estado: _Estado) -> None:
        self._estado = estado

    def consultar(self, cobranca: str) -> Cobranca | None:
        self._estado.ler()
        return self._estado.traduzir(self._estado.cobrancas.get(cobranca))

    def consultar_por_chave(self, chave: str) -> Cobranca | NaoLocalizado:
        e = self._estado
        if not e.localiza_cobranca:
            return NaoLocalizado(conclusiva=False)
        e.ler()
        achadas = [c for c in e.cobrancas.values() if c.chave == chave]
        if len(achadas) > 1:
            raise ConsultaIndisponivel("chave_duplicada")
        return e.traduzir(next(iter(achadas), None)) or NaoLocalizado(conclusiva=True)

    def consultar_estorno(self, cobranca: str, chave: str) -> Estorno | NaoLocalizado:
        e = self._estado
        if not e.localiza_estorno:
            return NaoLocalizado(conclusiva=False)
        e.ler()
        achado = e.estornos.get(chave)
        if achado is None or achado.cobranca != cobranca:
            return NaoLocalizado(conclusiva=True)
        return achado


class _ListagemFalsa:
    def __init__(self, estado: _Estado) -> None:
        self._estado = estado

    def listar(self, periodo: PeriodoDeCobrancas) -> tuple[Cobranca | CobrancaIlegivel, ...]:
        e = self._estado
        e.ler()
        if e.lista_cortada or not e.lista:
            raise ConsultaIndisponivel(LISTA_INCOMPLETA)
        return tuple(
            CobrancaIlegivel(id_externo=c.id_externo, chave=c.chave, codigo=e.sem_traducao[id_])
            if id_ in e.sem_traducao
            else c
            for id_, c in e.cobrancas.items()
            if periodo.desde <= e.criadas[id_] < periodo.ate
        )


class _AvisosFalsos:
    def __init__(self, segredo: bytes, assina_consulta: bool) -> None:
        self._segredo = segredo
        self.assina_consulta = assina_consulta

    def assinar(self, corpo: bytes, consulta: Mapping[str, str]) -> str:
        assinado = consulta.get("cobranca", "").encode() if self.assina_consulta else corpo
        return hmac.new(self._segredo, assinado, hashlib.sha256).hexdigest()

    def ler(
        self, cabecalhos: Mapping[str, str], corpo: bytes, consulta: Mapping[str, str]
    ) -> AvisoDePagamento | None:
        certa = self.assinar(corpo, consulta)
        if not hmac.compare_digest(certa, cabecalhos.get("x-assinatura", "")):
            raise AvisoNaoAutenticado("assinatura não confere")
        assinado = consulta if self.assina_consulta else json.loads(corpo)
        cobranca = assinado.get("cobranca")
        return AvisoDePagamento(cobranca=cobranca) if cobranca else None


class PagamentoFalso:
    """Provedor de pagamento de uma empresa, em memória. Contrato: pagamento v1.

    ``localiza_cobranca_por_chave`` e ``localiza_estorno_por_chave`` em ``False`` simulam o
    provedor que não busca pela nossa chave. ``aviso_assina_consulta=True`` assina a query da URL
    em vez do corpo. ``lista_cobrancas_por_periodo=False`` é o provedor sem lista: ``listagem``
    então só falha.
    """

    def __init__(
        self,
        empresa: EmpresaRef = EMPRESA_FICTICIA,
        *,
        localiza_cobranca_por_chave: bool = True,
        localiza_estorno_por_chave: bool = True,
        exige_email_do_pagador: bool = False,
        aviso_assina_consulta: bool = False,
        lista_cobrancas_por_periodo: bool = True,
        agora: datetime = datetime(2027, 1, 15, 12, 0, tzinfo=UTC),
    ) -> None:
        self._estado = _Estado(
            empresa,
            localiza_cobranca_por_chave,
            localiza_estorno_por_chave,
            exige_email_do_pagador,
            agora,
            lista=lista_cobrancas_por_periodo,
        )
        self._avisos = _AvisosFalsos(self._estado.segredo, aviso_assina_consulta)
        self.provedor: ProvedorDePagamento = _ProvedorFalso(self._estado)
        self.consulta: ConsultaDePagamento = _ConsultaFalsa(self._estado)
        self.listagem: ListagemDeCobrancas = _ListagemFalsa(self._estado)
        self.avisos: LeitorDeAvisoDePagamento = self._avisos

    def perder_resposta(self) -> None:
        self._estado.proxima = "perder"

    def recusar(self) -> None:
        self._estado.proxima = "recusar"

    def recusar_email(self) -> None:
        self._estado.proxima = "recusar_email"

    def derrubar_consulta(self) -> None:
        self._estado.leitura_fora = True

    def agora(self) -> datetime:
        return self._estado.agora

    def cortar_lista(self) -> None:
        self._estado.lista_cortada = True

    def duplicar(self, cobranca: str) -> str:
        e = self._estado
        novo = f"prov-{len(e.cobrancas) + 1:04}"
        e.cobrancas[novo] = e.cobrancas[cobranca].model_copy(update={"id_externo": novo})
        e.criadas[novo] = e.criadas[cobranca]
        return novo

    def vender_por_fora(self) -> None:
        # A venda sem chave nossa nunca chega às portas: só se conta.
        self._estado.por_fora += 1

    def tornar_ilegivel(self, cobranca: str) -> None:
        self._estado.sem_traducao[cobranca] = "estado_sem_traducao"

    def contestar(self, cobranca: str) -> None:
        self._estado.sem_traducao[cobranca] = COBRANCA_CONTESTADA

    def pagar(self, cobranca: str, centavos: int | None = None) -> None:
        atual = self._estado.cobrancas[cobranca]
        pago = atual.valor if centavos is None else Money(centavos=centavos, moeda=Moeda.BRL)
        self._estado.cobrancas[cobranca] = atual.model_copy(
            update={"estado": _E.PAGA, "valor_pago": pago}
        )

    def vencer(self, cobranca: str) -> None:
        atual = self._estado.cobrancas[cobranca]
        self._estado.cobrancas[cobranca] = atual.model_copy(update={"estado": _E.EXPIRADA})

    def cobrancas_criadas(self) -> int:
        return len(self._estado.cobrancas)

    def estornos_criados(self) -> int:
        return len(self._estado.estornos)

    def aviso(self, cobranca: str) -> AvisoRecebido:
        corpo = json.dumps({"cobranca": cobranca, "estado": "paga"}).encode()
        consulta = {"cobranca": cobranca}
        return AvisoRecebido(
            {"x-assinatura": self._avisos.assinar(corpo, consulta)}, corpo, consulta
        )

    def aviso_adulterado(self, cobranca: str) -> AvisoRecebido:
        certo = self.aviso(cobranca)
        if self._avisos.assina_consulta:
            return replace(certo, consulta={"cobranca": f"{cobranca}9"})
        return replace(certo, corpo=certo.corpo + b" ")


# ---------------------------------------------------------------------------------------------
# Casos de contrato
# ---------------------------------------------------------------------------------------------


class ImplementacaoDePagamento(Protocol):
    """As portas de uma empresa sob teste e os ganchos do provedor simulado."""

    @property
    def provedor(self) -> ProvedorDePagamento: ...

    @property
    def consulta(self) -> ConsultaDePagamento: ...

    @property
    def avisos(self) -> LeitorDeAvisoDePagamento: ...

    def perder_resposta(self) -> None:
        """O provedor faz a próxima operação, e a resposta não chega ao conector."""

    def recusar(self) -> None:
        """O provedor recusa a próxima operação, com prova de que não a fez."""

    def derrubar_consulta(self) -> None:
        """Toda leitura falha daqui em diante."""

    def pagar(self, cobranca: str, centavos: int | None = None) -> None:
        """O cliente paga o valor da cobrança, ou outro, mesmo depois de vencida."""

    def vencer(self, cobranca: str) -> None:
        """A cobrança aberta vence no provedor."""

    def cobrancas_criadas(self) -> int:
        """Quantas cobranças existem no provedor."""

    def estornos_criados(self) -> int:
        """Quantos estornos existem no provedor."""

    def aviso(self, cobranca: str) -> AvisoRecebido:
        """Um aviso autêntico sobre a cobrança, que pode não existir."""

    def aviso_adulterado(self, cobranca: str) -> AvisoRecebido:
        """O mesmo aviso, com os mesmos cabeçalhos e o que a assinatura cobre alterado."""


class ImplementacaoDoLink(ImplementacaoDePagamento, Protocol):
    """O que ``casos_do_link`` pede além de ``ImplementacaoDePagamento``."""

    @property
    def listagem(self) -> ListagemDeCobrancas: ...

    def agora(self) -> datetime:
        """O instante, parado, em que o provedor simulado cria as cobranças."""

    def recusar_email(self) -> None:
        """O provedor recusa a próxima cobrança, com prova de que foi só pelo e-mail."""

    def cortar_lista(self) -> None:
        """Daqui em diante a lista do provedor vem incompleta, e ele mostra que falta parte."""

    def duplicar(self, cobranca: str) -> str:
        """O provedor passa a ter outra cobrança com a mesma chave, e devolve o id dela."""

    def vender_por_fora(self) -> None:
        """A empresa faz uma venda sem chave nossa na mesma conta do provedor."""

    def tornar_ilegivel(self, cobranca: str) -> None:
        """O provedor passa a mostrar a cobrança num estado que o contrato não traduz."""

    def contestar(self, cobranca: str) -> None:
        """O pagador abre uma disputa sobre a cobrança paga."""


def _exigir(condicao: bool, mensagem: str) -> None:
    if not condicao:
        raise AssertionError(mensagem)


def _tentar(acao: Callable[[], Any]) -> Any:
    try:
        return acao()
    except (ErroDeProvedor, ErroDePagamento) as erro:
        return erro


def _sem_cadeia(erro: BaseException) -> bool:
    return erro.__cause__ is None and erro.__context__ is None


def casos_de_contrato(pedido: PedidoDeCobranca | None = None) -> list[CasoDeContrato]:
    """Verificações das três portas de pagamento v1.

    Cada caso recebe uma ``ImplementacaoDePagamento`` da empresa de ``pedido``, sem cobranças.
    ``pedido`` leva o pagador se o provedor exige o e-mail. As
    operações que ``descrever`` não declara são puladas.
    """
    p = pedido or cobranca_ficticia()
    pessoa = EstornoPorPessoa(pessoa="pessoa-0001")

    def estorno(cobranca: str, chave: str, centavos: int) -> PedidoDeEstorno:
        return PedidoDeEstorno(
            chave=chave,
            empresa=p.empresa,
            cobranca=cobranca,
            valor=Money(centavos=centavos, moeda=p.valor.moeda),
            autorizacao=pessoa,
        )

    def cancelamento(cobranca: str) -> PedidoDeCancelamento:
        return PedidoDeCancelamento(chave="cancela-0001", empresa=p.empresa, cobranca=cobranca)

    def cobra(impl: ImplementacaoDePagamento) -> Any:
        criada = impl.provedor.cobrar(p)
        return criada, impl.consulta.consultar(criada.id_externo)

    def verificar_cobra(saida: Any) -> None:
        criada, lida = saida
        _exigir((criada.chave, criada.valor) == (p.chave, p.valor), "cobrança diferente do pedido")
        _exigir(criada.estado is _E.ABERTA and criada.pix is not None, "cobrança sem código Pix")
        _exigir(criada.expira_em == p.expira_em, "vencimento trocado em silêncio")
        _exigir(lida is not None and lida.id_externo == criada.id_externo, "não se consulta")

    def timeout(impl: ImplementacaoDePagamento) -> Any:
        impl.perder_resposta()
        perdida = _tentar(lambda: impl.provedor.cobrar(p))
        achada = impl.consulta.consultar_por_chave(p.chave)
        repetida = _tentar(lambda: impl.provedor.cobrar(p))
        localiza = impl.provedor.descrever().localiza_cobranca_por_chave
        return perdida, achada, repetida, localiza, impl.cobrancas_criadas()

    def verificar_timeout(saida: Any) -> None:
        perdida, achada, repetida, localiza, criadas = saida
        _exigir(isinstance(perdida, OperacaoDesconhecida), f"resposta perdida virou {perdida!r}")
        _exigir(_sem_cadeia(perdida), "erro com a cadeia original")
        _exigir(criadas == 1, "o tempo esgotado gerou outra cobrança")
        if localiza:
            _exigir(isinstance(achada, Cobranca), f"cobrança perdida não localizada: {achada!r}")
            _exigir(achada.chave == p.chave and achada.pix is not None, "leitura incompleta")
        else:
            _exigir(achada == NaoLocalizado(conclusiva=False), "afirmou sem poder localizar")
        if isinstance(repetida, Cobranca):
            _exigir(repetida.chave == p.chave, "a repetição devolveu outra cobrança")
        else:
            _exigir(isinstance(repetida, OperacaoDesconhecida), f"repetição: {repetida!r}")

    def repete(impl: ImplementacaoDePagamento) -> Any:
        primeira = impl.provedor.cobrar(p)
        segunda = _tentar(lambda: impl.provedor.cobrar(p))
        outro = p.model_copy(update={"valor": Money(centavos=1, moeda=p.valor.moeda)})
        return primeira, segunda, _tentar(lambda: impl.provedor.cobrar(outro)), impl

    def verificar_repete(saida: Any) -> None:
        primeira, segunda, outra, impl = saida
        if isinstance(segunda, Cobranca):
            _exigir(segunda.id_externo == primeira.id_externo, "a chave criou outra cobrança")
        else:
            _exigir(isinstance(segunda, OperacaoDesconhecida), f"repetição: {segunda!r}")
        _exigir(
            isinstance(outra, ChaveDeOperacaoReutilizada | OperacaoDesconhecida),
            f"a chave serviu a outro valor: {outra!r}",
        )
        _exigir(impl.cobrancas_criadas() == 1, "a mesma chave cobrou duas vezes")

    def recusa(impl: ImplementacaoDePagamento) -> Any:
        impl.recusar()
        return _tentar(lambda: impl.provedor.cobrar(p)), impl.cobrancas_criadas()

    def verificar_recusa(saida: Any) -> None:
        _exigir(isinstance(saida[0], OperacaoRecusada), f"recusa virou {saida[0]!r}")
        _exigir(_sem_cadeia(saida[0]) and saida[1] == 0, "recusa com cobrança ou com cadeia")

    def sem_email(impl: ImplementacaoDePagamento) -> Any:
        if not impl.provedor.descrever().exige_email_do_pagador:
            return None
        # Se algo for enviado, o provedor simulado cobra e a contagem denuncia.
        impl.perder_resposta()
        anonimo = p.model_copy(update={"pagador": None})
        return _tentar(lambda: impl.provedor.cobrar(anonimo)), impl.cobrancas_criadas()

    def verificar_sem_email(saida: Any) -> None:
        if saida is None:
            return
        erro, criadas = saida
        _exigir(isinstance(erro, OperacaoRecusada), f"cobrou sem o e-mail exigido: {erro!r}")
        _exigir(erro.codigo == EMAIL_DO_PAGADOR_AUSENTE and erro.definitiva, "recusa sem o motivo")
        _exigir(_sem_cadeia(erro) and criadas == 0, "enviou sem o e-mail, ou erro com cadeia")

    def ausente(impl: ImplementacaoDePagamento) -> Any:
        localiza = impl.provedor.descrever().localiza_cobranca_por_chave
        por_id = impl.consulta.consultar("inexistente-0001")
        por_chave = impl.consulta.consultar_por_chave("chave-inexistente")
        impl.derrubar_consulta()
        fora = (
            _tentar(lambda: impl.consulta.consultar("inexistente-0001")),
            _tentar(lambda: impl.consulta.consultar_por_chave("chave-inexistente")),
        )
        return localiza, por_id, por_chave, fora

    def verificar_ausente(saida: Any) -> None:
        localiza, por_id, por_chave, fora = saida
        _exigir(por_id is None, "cobrança inexistente apareceu")
        _exigir(isinstance(por_chave, NaoLocalizado), "chave inexistente apareceu")
        _exigir(localiza or not por_chave.conclusiva, "afirmou sem poder localizar")
        _exigir(isinstance(fora[0], ConsultaIndisponivel), "falha de leitura virou resposta")
        _exigir(
            isinstance(fora[1], ConsultaIndisponivel) or fora[1] == NaoLocalizado(conclusiva=False),
            "falha de leitura autorizou cobrar de novo",
        )

    def pago(impl: ImplementacaoDePagamento) -> Any:
        aberta = impl.provedor.cobrar(p)
        impl.vencer(aberta.id_externo)
        vencida = impl.consulta.consultar(aberta.id_externo)
        impl.pagar(aberta.id_externo)
        return aberta, vencida, impl.consulta.consultar(aberta.id_externo)

    def verificar_pago(saida: Any) -> None:
        aberta, vencida, paga = saida
        _exigir(vencida.estado is _E.EXPIRADA, "vencimento não lido")
        _exigir(paga.quitada, "pagamento depois do vencimento foi ignorado")
        _exigir(aberta.avancar(vencida).avancar(paga) == paga, "o estado não avançou")
        for antiga in (aberta, vencida):
            _exigir(paga.avancar(antiga) == paga, "leitura atrasada fez o estado voltar")

    def valor_errado(impl: ImplementacaoDePagamento) -> Any:
        aberta = impl.provedor.cobrar(p)
        impl.pagar(aberta.id_externo, p.valor.centavos - 1)
        return impl.consulta.consultar(aberta.id_externo)

    def verificar_valor_errado(paga: Any) -> None:
        _exigir(paga.estado is _E.PAGA and not paga.quitada, "pagamento a menos deu por quitado")
        _exigir(paga.valor_pago.centavos == p.valor.centavos - 1, "valor pago errado")

    def cancela(impl: ImplementacaoDePagamento) -> Any:
        if not impl.provedor.descrever().cancela:
            return None
        aberta = impl.provedor.cobrar(p)
        fechada = impl.provedor.cancelar(cancelamento(aberta.id_externo))
        return fechada, _tentar(lambda: impl.provedor.cancelar(cancelamento(aberta.id_externo)))

    def verificar_cancela(saida: Any) -> None:
        if saida is not None:
            fechada, de_novo = saida
            _exigir(fechada.estado in (_E.CANCELADA, _E.EXPIRADA), "a cobrança continuou aberta")
            _exigir(
                isinstance(de_novo, OperacaoDesconhecida) or de_novo.estado is fechada.estado,
                "repetir o cancelamento mudou o resultado",
            )

    def cancela_paga(impl: ImplementacaoDePagamento) -> Any:
        if not impl.provedor.descrever().cancela:
            return None
        aberta = impl.provedor.cobrar(p)
        impl.pagar(aberta.id_externo)
        return impl.provedor.cancelar(cancelamento(aberta.id_externo))

    def verificar_cancela_paga(saida: Any) -> None:
        _exigir(saida is None or saida.estado is _E.PAGA, "cancelar escondeu o pagamento")

    def estorna(impl: ImplementacaoDePagamento) -> Any:
        capacidades = impl.provedor.descrever()
        if not capacidades.estorna:
            return None
        aberta = impl.provedor.cobrar(p)
        impl.pagar(aberta.id_externo)
        tudo = estorno(aberta.id_externo, "estorno-0001", p.valor.centavos)
        impl.perder_resposta()
        perdido = _tentar(lambda: impl.provedor.estornar(tudo))
        achado = impl.consulta.consultar_estorno(aberta.id_externo, tudo.chave)
        repetido = _tentar(lambda: impl.provedor.estornar(tudo))
        demais = _tentar(lambda: impl.provedor.estornar(estorno(aberta.id_externo, "e-2", 1)))
        return capacidades, perdido, achado, repetido, demais, impl.estornos_criados()

    def verificar_estorna(saida: Any) -> None:
        if saida is None:
            return
        capacidades, perdido, achado, repetido, demais, criados = saida
        _exigir(isinstance(perdido, OperacaoDesconhecida), f"resposta perdida virou {perdido!r}")
        _exigir(criados == 1, "o tempo esgotado gerou outro estorno")
        _exigir(
            isinstance(achado, Estorno)
            if capacidades.localiza_estorno_por_chave
            else achado == NaoLocalizado(conclusiva=False),
            f"estorno perdido: {achado!r}",
        )
        _exigir(isinstance(repetido, Estorno | OperacaoDesconhecida), f"repetição: {repetido!r}")
        _exigir(isinstance(demais, OperacaoRecusada), "devolveu mais do que recebeu")

    def outra_empresa(impl: ImplementacaoDePagamento) -> Any:
        alheia = EmpresaRef(tenant_id=p.empresa.tenant_id, id="empresa-9999")
        pedido_alheio = p.model_copy(update={"empresa": alheia})
        return _tentar(lambda: impl.provedor.cobrar(pedido_alheio)), impl.cobrancas_criadas()

    def verificar_outra_empresa(saida: Any) -> None:
        _exigir(isinstance(saida[0], EmpresaDivergente), "cobrou com a credencial de outra empresa")
        _exigir(saida[1] == 0, "criou cobrança para outra empresa")

    def aviso(impl: ImplementacaoDePagamento) -> Any:
        aberta = impl.provedor.cobrar(p)
        certo = impl.aviso(aberta.id_externo)
        outro = impl.aviso(f"{aberta.id_externo}1")
        adulterado = impl.aviso_adulterado(aberta.id_externo)
        _exigir(
            adulterado.cabecalhos == certo.cabecalhos and adulterado != certo,
            "o ensaio não adulterou o que a assinatura cobre",
        )

        def ler(recebido: AvisoRecebido) -> Any:
            return _tentar(
                lambda: impl.avisos.ler(recebido.cabecalhos, recebido.corpo, recebido.consulta)
            )

        falsos = (
            ler(adulterado),
            ler(replace(certo, cabecalhos={})),
            ler(replace(outro, cabecalhos=certo.cabecalhos)),
        )
        # Trocar só uma parte pode passar se a assinatura não a cobre, mas nunca muda a resposta.
        trocados = (
            ler(replace(certo, corpo=outro.corpo)),
            ler(replace(certo, consulta=outro.consulta)),
        )
        return aberta, ler(certo), falsos, trocados, impl.consulta.consultar(aberta.id_externo)

    def verificar_aviso(saida: Any) -> None:
        aberta, lido, falsos, trocados, atual = saida
        _exigir(lido == AvisoDePagamento(cobranca=aberta.id_externo), "aviso de outra cobrança")
        for trocado in trocados:
            _exigir(
                trocado == lido or isinstance(trocado, AvisoNaoAutenticado),
                f"a parte não assinada mudou a resposta: {trocado!r}",
            )
        for falso in falsos:
            _exigir(isinstance(falso, AvisoNaoAutenticado), f"aviso falso aceito: {falso!r}")
            _exigir(_sem_cadeia(falso), "erro com a cadeia original")
        _exigir(atual.estado is _E.ABERTA, "o aviso mudou o estado")

    return [
        CasoDeContrato("cobra o valor pedido, com o Pix", cobra, verificar_cobra),
        CasoDeContrato("tempo esgotado é desconhecido e se consulta", timeout, verificar_timeout),
        CasoDeContrato("a mesma chave não cobra duas vezes", repete, verificar_repete),
        CasoDeContrato("recusa provada não cobra", recusa, verificar_recusa),
        CasoDeContrato("sem o e-mail exigido não envia", sem_email, verificar_sem_email),
        CasoDeContrato("ausência e falha de leitura", ausente, verificar_ausente),
        CasoDeContrato("pagamento tardio avança e não volta", pago, verificar_pago),
        CasoDeContrato("pagamento a menos não quita", valor_errado, verificar_valor_errado),
        CasoDeContrato("cancela a cobrança aberta", cancela, verificar_cancela),
        CasoDeContrato("cancelar mostra o pagamento", cancela_paga, verificar_cancela_paga),
        CasoDeContrato("estorno não se repete", estorna, verificar_estorna),
        CasoDeContrato("não cobra por outra empresa", outra_empresa, verificar_outra_empresa),
        CasoDeContrato("aviso só aponta a cobrança", aviso, verificar_aviso),
    ]


def casos_do_link(pedido: PedidoDeCobranca | None = None) -> list[CasoDeContrato]:
    """Verificações da recusa neutra do e-mail e de ``ListagemDeCobrancas`` v1.

    Cada caso recebe uma ``ImplementacaoDoLink`` da empresa de ``pedido``, sem cobranças. O da
    recusa é pulado se o provedor não exige o e-mail; os da lista reprovam quem não a declara.
    """
    p = pedido or cobranca_ficticia()
    segundo = p.model_copy(update={"chave": f"{p.chave}-b"})
    um_segundo = timedelta(seconds=1)

    def periodo(impl: ImplementacaoDoLink) -> PeriodoDeCobrancas:
        return PeriodoDeCobrancas(desde=impl.agora(), ate=impl.agora() + um_segundo)

    def listar(impl: ImplementacaoDoLink) -> Any:
        _exigir(impl.provedor.descrever().lista_cobrancas_por_periodo, "a lista não foi declarada")
        return _tentar(lambda: impl.listagem.listar(periodo(impl)))

    def email(impl: ImplementacaoDoLink) -> Any:
        if not impl.provedor.descrever().exige_email_do_pagador:
            return None
        impl.recusar_email()
        neutra = _tentar(lambda: impl.provedor.cobrar(p))
        antes = impl.cobrancas_criadas()
        impl.recusar()
        outra = _tentar(lambda: impl.provedor.cobrar(segundo))
        corrigido = p.model_copy(
            update={"chave": f"{p.chave}-c", "pagador": Pagador(email="outro@example.com")}
        )
        return neutra, antes, outra, impl.provedor.cobrar(corrigido), impl.cobrancas_criadas()

    def verificar_email(saida: Any) -> None:
        if saida is None:
            return
        neutra, antes, outra, corrigida, depois = saida
        _exigir(isinstance(neutra, OperacaoRecusada), f"e-mail recusado virou {neutra!r}")
        _exigir(neutra.codigo == EMAIL_DO_PAGADOR_INVALIDO, "a recusa não é a neutra")
        _exigir(neutra.definitiva and _sem_cadeia(neutra) and antes == 0, "recusa malfeita")
        _exigir(
            p.pagador is None or p.pagador.email not in f"{neutra!r}{neutra}{vars(neutra)}",
            "a recusa mostra o e-mail",
        )
        _exigir(isinstance(outra, OperacaoRecusada), f"recusa virou {outra!r}")
        _exigir(outra.codigo != EMAIL_DO_PAGADOR_INVALIDO, "outra recusa pediu novo e-mail")
        _exigir(corrigida.estado is _E.ABERTA and depois == 1, "o e-mail corrigido não cobrou")

    def lista(impl: ImplementacaoDoLink) -> Any:
        aberta, paga = impl.provedor.cobrar(p), impl.provedor.cobrar(segundo)
        impl.pagar(paga.id_externo)
        impl.vender_por_fora()
        antes = PeriodoDeCobrancas(desde=impl.agora() - um_segundo, ate=impl.agora())
        ids = {aberta.id_externo, paga.id_externo}
        return ids, paga.id_externo, listar(impl), impl.listagem.listar(antes)

    def verificar_lista(saida: Any) -> None:
        ids, paga, itens, antes = saida
        _exigir(isinstance(itens, tuple), f"a lista falhou: {itens!r}")
        _exigir(all(isinstance(i, Cobranca) for i in itens), "item legível veio marcado")
        _exigir(sorted(i.id_externo for i in itens) == sorted(ids), "não são as nossas cobranças")
        estados = {i.id_externo: i.estado for i in itens}
        _exigir(estados[paga] is _E.PAGA, "a lista não mostra o pagamento")
        _exigir(antes == (), "cobrança de fora do período")

    def duplicada(impl: ImplementacaoDoLink) -> Any:
        primeira = impl.provedor.cobrar(p)
        ids = {primeira.id_externo, impl.duplicar(primeira.id_externo)}
        localiza = impl.provedor.descrever().localiza_cobranca_por_chave
        por_chave = _tentar(lambda: impl.consulta.consultar_por_chave(primeira.chave))
        return ids, primeira.chave, listar(impl), localiza, por_chave

    def verificar_duplicada(saida: Any) -> None:
        ids, chave, itens, localiza, por_chave = saida
        _exigir(isinstance(itens, tuple), f"a lista falhou: {itens!r}")
        _exigir(sorted(i.id_externo for i in itens) == sorted(ids), "perdeu a duplicata")
        _exigir(
            all(isinstance(i, Cobranca) and i.chave == chave for i in itens),
            "a duplicata perdeu a chave ou veio marcada",
        )
        if localiza:
            _exigir(
                isinstance(por_chave, ConsultaIndisponivel)
                and por_chave.codigo == "chave_duplicada",
                f"duas com a mesma chave viraram resposta: {por_chave!r}",
            )
        else:
            _exigir(por_chave == NaoLocalizado(conclusiva=False), "afirmou sem poder localizar")

    def incompleta(impl: ImplementacaoDoLink) -> Any:
        impl.provedor.cobrar(p)
        impl.provedor.cobrar(segundo)
        impl.cortar_lista()
        cortada = listar(impl)
        impl.derrubar_consulta()
        return cortada, listar(impl)

    def verificar_incompleta(saida: Any) -> None:
        for falha in saida:
            _exigir(isinstance(falha, ConsultaIndisponivel), f"faltou e virou lista: {falha!r}")
            _exigir(_sem_cadeia(falha), "erro com a cadeia original")
        _exigir(saida[0].codigo == LISTA_INCOMPLETA, "lista cortada sem o código próprio")

    def ler_dos_dois_jeitos(impl: ImplementacaoDoLink, cobranca: Cobranca) -> Any:
        return (
            impl.provedor.descrever().localiza_cobranca_por_chave,
            _tentar(lambda: impl.consulta.consultar(cobranca.id_externo)),
            _tentar(lambda: impl.consulta.consultar_por_chave(cobranca.chave)),
        )

    def ilegivel(impl: ImplementacaoDoLink) -> Any:
        estranha, boa = impl.provedor.cobrar(p), impl.provedor.cobrar(segundo)
        impl.tornar_ilegivel(estranha.id_externo)
        return (estranha, boa, listar(impl)), ler_dos_dois_jeitos(impl, estranha)

    def contestada(impl: ImplementacaoDoLink) -> Any:
        disputa, boa = impl.provedor.cobrar(p), impl.provedor.cobrar(segundo)
        impl.pagar(disputa.id_externo)
        impl.contestar(disputa.id_externo)
        return (disputa, boa, listar(impl)), ler_dos_dois_jeitos(impl, disputa)

    def conferir_marca(saida: Any) -> str:
        marcada, boa, itens = saida
        _exigir(isinstance(itens, tuple), f"um item ilegível derrubou a lista: {itens!r}")
        _exigir(len(itens) == 2, "item omitido ou repetido")
        marcas = [i for i in itens if isinstance(i, CobrancaIlegivel)]
        legiveis = [i.id_externo for i in itens if isinstance(i, Cobranca)]
        _exigir(legiveis == [boa.id_externo] and len(marcas) == 1, "marcou o item errado")
        _exigir(marcas[0].id_externo in (None, marcada.id_externo), "marca de outra cobrança")
        return marcas[0].codigo

    def verificar_ilegivel(saida: Any) -> None:
        listada, (localiza, por_id, por_chave) = saida
        codigo = conferir_marca(listada)
        lidas = [por_id]
        if localiza or not isinstance(por_chave, NaoLocalizado):
            lidas.append(por_chave)
        else:
            _exigir(not por_chave.conclusiva, "afirmou sem poder localizar")
        for lida in lidas:
            _exigir(isinstance(lida, ConsultaIndisponivel), f"ilegível virou resposta: {lida!r}")
            _exigir(lida.codigo == codigo, "a consulta e a lista dizem códigos diferentes")
            _exigir(_sem_cadeia(lida), "erro com a cadeia original")

    def verificar_contestada(saida: Any) -> None:
        verificar_ilegivel(saida)
        _exigir(conferir_marca(saida[0]) == COBRANCA_CONTESTADA, "não diz que é disputa")

    return [
        CasoDeContrato("e-mail recusado é a recusa neutra", email, verificar_email),
        CasoDeContrato("lista as nossas cobranças do período", lista, verificar_lista),
        CasoDeContrato("lista as duas da mesma chave", duplicada, verificar_duplicada),
        CasoDeContrato("lista incompleta é erro", incompleta, verificar_incompleta),
        CasoDeContrato("item ilegível vem marcado", ilegivel, verificar_ilegivel),
        CasoDeContrato("cobrança contestada tem código próprio", contestada, verificar_contestada),
    ]
