"""Fake da entrega v1 e casos de contrato compartilhados. Contrato: entrega v1.

- ``EntregaFalsa``: o provedor de uma loja, em memória. ``provedor``, ``consulta`` e ``avisos`` são
  objetos separados; os outros métodos são ganchos do ensaio.
- ``casos_de_contrato``: para o conector, que os roda com respostas sintéticas e sem rede.
"""

from __future__ import annotations

import hashlib
import hmac
import json
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from typing import Any, Protocol

from contracts.conta import LojaRef
from contracts.dinheiro import Moeda, Money
from contracts.entrega import (
    AvisoDeEntrega,
    CapacidadesDeEntrega,
    ConsultaDeEntrega,
    Cotacao,
    CotacaoVencida,
    Endereco,
    Entrega,
    ErroDeEntrega,
    EstadoDaEntrega,
    ItemDaEntrega,
    LeitorDeAvisoDeEntrega,
    LojaDivergente,
    MotivoSemCobertura,
    PedidoDeCancelamentoDaEntrega,
    PedidoDeCotacao,
    PedidoDeDespacho,
    PontoDaEntrega,
    ProvedorDeEntrega,
    ResultadoDoCancelamento,
    SemCobertura,
)
from contracts.fakes.canal import CasoDeContrato
from contracts.fakes.pagamento import AvisoRecebido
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

LOJA_FICTICIA = LojaRef(tenant_id="conta-aaaaaaaaaaaaaaaag", id="loja-norte")
VALIDADE_DO_ENSAIO = timedelta(minutes=10)
"""Validade das cotações do fake. É do ensaio; a real vem do provedor."""

_E = EstadoDaEntrega


def ponto_ficticio(nome: str = "Cliente Teste", numero: str = "100") -> PontoDaEntrega:
    """Ponto inventado."""
    return PontoDaEntrega(
        nome=nome,
        telefone="+5511999990000",
        endereco=Endereco(
            logradouro="Rua Exemplo",
            numero=numero,
            bairro="Bairro Exemplo",
            cidade="Cidade Exemplo",
            uf="SP",
            cep="00000000",
        ),
    )


def cotacao_ficticia() -> PedidoDeCotacao:
    """Pedido de cotação da loja fictícia."""
    return PedidoDeCotacao(
        loja=LOJA_FICTICIA,
        coleta=ponto_ficticio("Loja Teste", "1"),
        destino=ponto_ficticio(),
        valor_dos_itens=Money(centavos=4200, moeda=Moeda.BRL),
    )


def despacho_ficticio(
    cotado: PedidoDeCotacao, cotacao: Cotacao, chave: str = "despacho-0001", ordem: int = 1
) -> PedidoDeDespacho:
    """Despacho do que foi cotado."""
    return PedidoDeDespacho(
        chave=chave,
        loja=cotado.loja,
        pedido=PedidoRef(tenant_id=cotado.loja.tenant_id, id="pedido-0001"),
        revisao=2,
        ordem=ordem,
        cotacao=cotacao,
        coleta=cotado.coleta,
        destino=cotado.destino,
        itens=(ItemDaEntrega(nome="Torta pequena", quantidade=2),),
        valor_dos_itens=cotado.valor_dos_itens,
    )


@dataclass
class _Estado:
    loja: LojaRef
    localiza: bool
    agora: datetime
    segredo: bytes = b"segredo-ficticio"
    entregas: dict[str, Entrega] = field(default_factory=dict)
    pedidos: dict[str, object] = field(default_factory=dict)
    proxima: str | None = None
    leitura_fora: bool = False
    sem_cobertura: bool = False
    cotacoes: int = 0

    def antes(self, pedido: Any) -> bool:
        """Confere loja e chave; devolve se a chave é repetida."""
        if pedido.loja != self.loja:
            raise LojaDivergente("pedido de outra loja")
        anterior = self.pedidos.get(pedido.chave)
        if anterior is not None and anterior != pedido:
            raise ChaveDeOperacaoReutilizada("chave já usada com outra operação")
        if anterior is None and self.proxima == "recusar":
            self.proxima = None
            raise OperacaoRecusada("recusa_simulada", definitiva=True)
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


class _ProvedorFalso:
    def __init__(self, estado: _Estado) -> None:
        self._estado = estado

    def descrever(self) -> CapacidadesDeEntrega:
        return CapacidadesDeEntrega(localiza_por_chave=self._estado.localiza, cancela=True)

    def despachar(self, pedido: PedidoDeDespacho) -> Entrega:
        e = self._estado
        if e.antes(pedido):
            return next(x for x in e.entregas.values() if x.chave == pedido.chave)
        if e.agora >= pedido.cotacao.expira_em:
            raise CotacaoVencida("cotação vencida")
        entrega = Entrega(
            chave=pedido.chave,
            loja=pedido.loja,
            id_externo=f"ent-{len(e.entregas) + 1:04}",
            estado=_E.SOLICITADA,
            custo=pedido.cotacao.custo,
            lida_em=e.agora,
        )
        e.entregas[entrega.id_externo] = entrega
        e.depois(pedido)
        return entrega

    def cancelar(self, pedido: PedidoDeCancelamentoDaEntrega) -> ResultadoDoCancelamento:
        e = self._estado
        repetida = e.antes(pedido)
        entrega = e.entregas.get(pedido.entrega)
        if entrega is None:
            raise OperacaoRecusada("entrega_inexistente", definitiva=True)
        if entrega.estado in (_E.SOLICITADA, _E.A_CAMINHO_DA_COLETA):
            entrega = entrega.model_copy(update={"estado": _E.CANCELADA})
            e.entregas[pedido.entrega] = entrega
        if not repetida:
            e.depois(pedido)
        return ResultadoDoCancelamento(cancelada=entrega.estado is _E.CANCELADA, entrega=entrega)


class _ConsultaFalsa:
    def __init__(self, estado: _Estado) -> None:
        self._estado = estado

    def cotar(self, pedido: PedidoDeCotacao) -> Cotacao | SemCobertura:
        e = self._estado
        if pedido.loja != e.loja:
            raise LojaDivergente("pedido de outra loja")
        e.ler()
        if e.sem_cobertura:
            return SemCobertura(motivo=MotivoSemCobertura.DESTINO_FORA_DA_AREA)
        e.cotacoes += 1
        return Cotacao(
            id_externo=f"cot-{e.cotacoes:04}",
            custo=Money(centavos=900, moeda=Moeda.BRL),
            expira_em=e.agora + VALIDADE_DO_ENSAIO,
        )

    def consultar(self, entrega: str) -> Entrega | None:
        self._estado.ler()
        return self._estado.entregas.get(entrega)

    def consultar_por_chave(self, chave: str) -> Entrega | NaoLocalizado:
        e = self._estado
        if not e.localiza:
            return NaoLocalizado(conclusiva=False)
        e.ler()
        achada = next((x for x in e.entregas.values() if x.chave == chave), None)
        return achada or NaoLocalizado(conclusiva=True)


class _AvisosFalsos:
    def __init__(self, segredo: bytes, assina_consulta: bool) -> None:
        self._segredo = segredo
        self.assina_consulta = assina_consulta

    def assinar(self, corpo: bytes, consulta: Mapping[str, str]) -> str:
        assinado = consulta.get("entrega", "").encode() if self.assina_consulta else corpo
        return hmac.new(self._segredo, assinado, hashlib.sha256).hexdigest()

    def ler(
        self, cabecalhos: Mapping[str, str], corpo: bytes, consulta: Mapping[str, str]
    ) -> AvisoDeEntrega | None:
        certa = self.assinar(corpo, consulta)
        if not hmac.compare_digest(certa, cabecalhos.get("x-assinatura", "")):
            raise AvisoNaoAutenticado("assinatura não confere")
        assinado = consulta if self.assina_consulta else json.loads(corpo)
        entrega = assinado.get("entrega")
        return AvisoDeEntrega(entrega=entrega) if entrega else None


class EntregaFalsa:
    """Provedor de entrega de uma loja, em memória. Contrato: entrega v1.

    ``localiza_por_chave=False`` simula o provedor que não busca pela nossa chave.
    ``aviso_assina_consulta=True`` assina a query da URL em vez do corpo.
    """

    def __init__(
        self,
        loja: LojaRef = LOJA_FICTICIA,
        *,
        localiza_por_chave: bool = True,
        aviso_assina_consulta: bool = False,
        agora: datetime = datetime(2027, 1, 15, 12, 0, tzinfo=UTC),
    ) -> None:
        self._estado = _Estado(loja, localiza_por_chave, agora)
        self._avisos = _AvisosFalsos(self._estado.segredo, aviso_assina_consulta)
        self.provedor: ProvedorDeEntrega = _ProvedorFalso(self._estado)
        self.consulta: ConsultaDeEntrega = _ConsultaFalsa(self._estado)
        self.avisos: LeitorDeAvisoDeEntrega | None = self._avisos

    def perder_resposta(self) -> None:
        self._estado.proxima = "perder"

    def recusar(self) -> None:
        self._estado.proxima = "recusar"

    def derrubar_consulta(self) -> None:
        self._estado.leitura_fora = True

    def tirar_cobertura(self) -> None:
        self._estado.sem_cobertura = True

    def vencer(self, cotacao: Cotacao) -> None:
        self._estado.agora = cotacao.expira_em

    def mover(self, entrega: str, estado: EstadoDaEntrega) -> None:
        e = self._estado
        e.agora += timedelta(seconds=1)
        e.entregas[entrega] = e.entregas[entrega].model_copy(
            update={"estado": estado, "lida_em": e.agora}
        )

    def entregas_criadas(self) -> int:
        return len(self._estado.entregas)

    def aviso(self, entrega: str) -> AvisoRecebido:
        corpo = json.dumps({"entrega": entrega, "estado": "entregue"}).encode()
        consulta = {"entrega": entrega}
        return AvisoRecebido(
            {"x-assinatura": self._avisos.assinar(corpo, consulta)}, corpo, consulta
        )

    def aviso_adulterado(self, entrega: str) -> AvisoRecebido:
        certo = self.aviso(entrega)
        if self._avisos.assina_consulta:
            return replace(certo, consulta={"entrega": f"{entrega}9"})
        return replace(certo, corpo=certo.corpo + b" ")


# ---------------------------------------------------------------------------------------------
# Casos de contrato
# ---------------------------------------------------------------------------------------------


class ImplementacaoDeEntrega(Protocol):
    """As portas de uma loja sob teste e os ganchos do provedor simulado."""

    @property
    def provedor(self) -> ProvedorDeEntrega: ...

    @property
    def consulta(self) -> ConsultaDeEntrega: ...

    @property
    def avisos(self) -> LeitorDeAvisoDeEntrega | None:
        """``None`` se o provedor não tem webhook."""

    def perder_resposta(self) -> None:
        """O provedor faz a próxima operação, e a resposta não chega ao conector."""

    def recusar(self) -> None:
        """O provedor recusa a próxima operação, com prova de que não a fez."""

    def derrubar_consulta(self) -> None:
        """Toda leitura falha daqui em diante."""

    def tirar_cobertura(self) -> None:
        """O provedor deixa de atender o destino do ensaio."""

    def vencer(self, cotacao: Cotacao) -> None:
        """Leva o relógio ao instante em que a cotação vence."""

    def mover(self, entrega: str, estado: EstadoDaEntrega) -> None:
        """A entrega passa a esse estado no provedor, com leitura mais nova."""

    def entregas_criadas(self) -> int:
        """Quantas entregas existem no provedor."""

    def aviso(self, entrega: str) -> AvisoRecebido:
        """Um aviso autêntico, de entrega que pode não existir; só chamado se há ``avisos``."""

    def aviso_adulterado(self, entrega: str) -> AvisoRecebido:
        """O mesmo aviso, com os mesmos cabeçalhos e o que a assinatura cobre alterado."""


def _exigir(condicao: bool, mensagem: str) -> None:
    if not condicao:
        raise AssertionError(mensagem)


def _tentar(acao: Callable[[], Any]) -> Any:
    try:
        return acao()
    except (ErroDeProvedor, ErroDeEntrega) as erro:
        return erro


def _sem_cadeia(erro: BaseException) -> bool:
    return erro.__cause__ is None and erro.__context__ is None


def casos_de_contrato(cotado: PedidoDeCotacao | None = None) -> list[CasoDeContrato]:
    """Verificações das portas de entrega v1.

    Cada caso recebe uma ``ImplementacaoDeEntrega`` da loja de ``cotado``, sem entregas e com o
    destino atendido.
    """
    q = cotado or cotacao_ficticia()

    def cotar(impl: ImplementacaoDeEntrega) -> Cotacao:
        cotacao = impl.consulta.cotar(q)
        if not isinstance(cotacao, Cotacao):
            raise AssertionError(f"destino atendido sem cotação: {cotacao!r}")
        return cotacao

    def preparar(impl: ImplementacaoDeEntrega) -> PedidoDeDespacho:
        return despacho_ficticio(q, cotar(impl))

    def despacha(impl: ImplementacaoDeEntrega) -> Any:
        antes = cotar(impl), impl.entregas_criadas()
        pedido = preparar(impl)
        entrega = impl.provedor.despachar(pedido)
        return antes, pedido, entrega, impl.consulta.consultar(entrega.id_externo)

    def verificar_despacha(saida: Any) -> None:
        (_, criadas), pedido, entrega, lida = saida
        _exigir(criadas == 0, "cotar chamou um entregador")
        _exigir((entrega.chave, entrega.loja) == (pedido.chave, pedido.loja), "entrega trocada")
        _exigir(not entrega.terminou, "entrega nova já terminada")
        _exigir(lida is not None and lida.id_externo == entrega.id_externo, "não se consulta")

    def timeout(impl: ImplementacaoDeEntrega) -> Any:
        pedido = preparar(impl)
        impl.perder_resposta()
        perdido = _tentar(lambda: impl.provedor.despachar(pedido))
        achada = impl.consulta.consultar_por_chave(pedido.chave)
        repetido = _tentar(lambda: impl.provedor.despachar(pedido))
        localiza = impl.provedor.descrever().localiza_por_chave
        return pedido, perdido, achada, repetido, localiza, impl.entregas_criadas()

    def verificar_timeout(saida: Any) -> None:
        pedido, perdido, achada, repetido, localiza, criadas = saida
        _exigir(isinstance(perdido, OperacaoDesconhecida), f"resposta perdida virou {perdido!r}")
        _exigir(_sem_cadeia(perdido), "erro com a cadeia original")
        _exigir(criadas == 1, "o tempo esgotado chamou outro entregador")
        if localiza:
            _exigir(isinstance(achada, Entrega), f"entrega perdida não localizada: {achada!r}")
            _exigir(achada.chave == pedido.chave, "localizou outra entrega")
        else:
            _exigir(achada == NaoLocalizado(conclusiva=False), "afirmou sem poder localizar")
        _exigir(isinstance(repetido, Entrega | OperacaoDesconhecida), f"repetição: {repetido!r}")

    def repete(impl: ImplementacaoDeEntrega) -> Any:
        pedido = preparar(impl)
        primeira = impl.provedor.despachar(pedido)
        impl.vencer(pedido.cotacao)
        segunda = _tentar(lambda: impl.provedor.despachar(pedido))
        outro = pedido.model_copy(update={"ordem": 2})
        terceira = _tentar(lambda: impl.provedor.despachar(outro))
        return primeira, segunda, terceira, impl.entregas_criadas()

    def verificar_repete(saida: Any) -> None:
        primeira, segunda, terceira, criadas = saida
        _exigir(criadas == 1, "a mesma chave despachou duas vezes")
        if isinstance(segunda, Entrega):
            _exigir(segunda.id_externo == primeira.id_externo, "a repetição trouxe outra entrega")
        else:
            _exigir(isinstance(segunda, OperacaoDesconhecida), f"repetição: {segunda!r}")
        _exigir(
            isinstance(terceira, ChaveDeOperacaoReutilizada | OperacaoDesconhecida),
            f"a chave serviu a outro despacho: {terceira!r}",
        )

    def vencida(impl: ImplementacaoDeEntrega) -> Any:
        pedido = preparar(impl)
        impl.vencer(pedido.cotacao)
        erro = _tentar(lambda: impl.provedor.despachar(pedido))
        criadas = impl.entregas_criadas()
        de_novo = pedido.model_copy(update={"cotacao": cotar(impl)})
        return erro, criadas, _tentar(lambda: impl.provedor.despachar(de_novo))

    def verificar_vencida(saida: Any) -> None:
        erro, criadas, depois = saida
        _exigir(isinstance(erro, CotacaoVencida), f"despachou com cotação vencida: {erro!r}")
        _exigir(criadas == 0, "cotação vencida chamou entregador")
        _exigir(isinstance(depois, Entrega), "cotação nova não despachou com a mesma chave")

    def recusa(impl: ImplementacaoDeEntrega) -> Any:
        pedido = preparar(impl)
        impl.recusar()
        return _tentar(lambda: impl.provedor.despachar(pedido)), impl.entregas_criadas()

    def verificar_recusa(saida: Any) -> None:
        _exigir(isinstance(saida[0], OperacaoRecusada), f"recusa virou {saida[0]!r}")
        _exigir(_sem_cadeia(saida[0]) and saida[1] == 0, "recusa com entrega ou com cadeia")

    def sem_cobertura(impl: ImplementacaoDeEntrega) -> Any:
        impl.tirar_cobertura()
        return impl.consulta.cotar(q)

    def verificar_sem_cobertura(saida: Any) -> None:
        _exigir(isinstance(saida, SemCobertura), f"destino fora da área: {saida!r}")

    def ausente(impl: ImplementacaoDeEntrega) -> Any:
        localiza = impl.provedor.descrever().localiza_por_chave
        por_id = impl.consulta.consultar("inexistente-0001")
        por_chave = impl.consulta.consultar_por_chave("chave-inexistente")
        impl.derrubar_consulta()
        fora = (
            _tentar(lambda: impl.consulta.cotar(q)),
            _tentar(lambda: impl.consulta.consultar("inexistente-0001")),
            _tentar(lambda: impl.consulta.consultar_por_chave("chave-inexistente")),
        )
        return localiza, por_id, por_chave, fora

    def verificar_ausente(saida: Any) -> None:
        localiza, por_id, por_chave, fora = saida
        _exigir(por_id is None, "entrega inexistente apareceu")
        _exigir(isinstance(por_chave, NaoLocalizado), "chave inexistente apareceu")
        _exigir(localiza or not por_chave.conclusiva, "afirmou sem poder localizar")
        for resposta in fora[:2]:
            _exigir(isinstance(resposta, ConsultaIndisponivel), "falha de leitura virou resposta")
        _exigir(
            isinstance(fora[2], ConsultaIndisponivel) or fora[2] == NaoLocalizado(conclusiva=False),
            "falha de leitura autorizou despachar de novo",
        )

    def avanca(impl: ImplementacaoDeEntrega) -> Any:
        entrega = impl.provedor.despachar(preparar(impl))
        lidas = [entrega]
        for estado in (_E.A_CAMINHO_DA_COLETA, _E.COLETADA, _E.EM_DEVOLUCAO, _E.DEVOLVIDA):
            impl.mover(entrega.id_externo, estado)
            lidas.append(impl.consulta.consultar(entrega.id_externo) or entrega)
        return lidas

    def verificar_avanca(lidas: Any) -> None:
        estados = [lida.estado for lida in lidas]
        _exigir(
            estados
            == [
                _E.SOLICITADA,
                _E.A_CAMINHO_DA_COLETA,
                _E.COLETADA,
                _E.EM_DEVOLUCAO,
                _E.DEVOLVIDA,
            ],
            f"estados mal traduzidos: {estados}",
        )
        for antiga in lidas[:-1]:
            _exigir(antiga.avancar(lidas[-1]) == lidas[-1], "o estado não avançou")
            _exigir(lidas[-1].avancar(antiga) == lidas[-1], "leitura atrasada fez o estado voltar")

    def sem_entregador(impl: ImplementacaoDeEntrega) -> Any:
        entrega = impl.provedor.despachar(preparar(impl))
        impl.mover(entrega.id_externo, _E.SEM_ENTREGADOR)
        return impl.consulta.consultar(entrega.id_externo)

    def verificar_sem_entregador(lida: Any) -> None:
        _exigir(lida.estado is _E.SEM_ENTREGADOR and lida.terminou, "falta de entregador escondida")

    def cancela(impl: ImplementacaoDeEntrega) -> Any:
        if not impl.provedor.descrever().cancela:
            return None
        entrega = impl.provedor.despachar(preparar(impl))
        pedido = PedidoDeCancelamentoDaEntrega(
            chave="cancela-0001", loja=q.loja, entrega=entrega.id_externo
        )
        return (
            impl.provedor.cancelar(pedido),
            _tentar(lambda: impl.provedor.cancelar(pedido)),
            impl.consulta.consultar(entrega.id_externo),
        )

    def verificar_cancela(saida: Any) -> None:
        if saida is None:
            return
        resultado, repetido, lida = saida
        _exigir(resultado.cancelada, "não cancelou antes da coleta")
        _exigir(lida.estado is _E.CANCELADA, "a entrega cancelada segue viva")
        _exigir(
            isinstance(repetido, OperacaoDesconhecida) or repetido.cancelada,
            f"repetir o cancelamento mudou o resultado: {repetido!r}",
        )

    def outra_loja(impl: ImplementacaoDeEntrega) -> Any:
        alheia = LojaRef(tenant_id=q.loja.tenant_id, id="loja-9999")
        pedido = preparar(impl).model_copy(update={"loja": alheia})
        return (
            _tentar(lambda: impl.provedor.despachar(pedido)),
            _tentar(lambda: impl.consulta.cotar(q.model_copy(update={"loja": alheia}))),
            impl.entregas_criadas(),
        )

    def verificar_outra_loja(saida: Any) -> None:
        for erro in saida[:2]:
            _exigir(isinstance(erro, LojaDivergente), f"usou a credencial de outra loja: {erro!r}")
        _exigir(saida[2] == 0, "despachou por outra loja")

    def aviso(impl: ImplementacaoDeEntrega) -> Any:
        avisos = impl.avisos
        if avisos is None:
            return None
        entrega = impl.provedor.despachar(preparar(impl))
        certo = impl.aviso(entrega.id_externo)
        outro = impl.aviso(f"{entrega.id_externo}1")
        adulterado = impl.aviso_adulterado(entrega.id_externo)
        _exigir(
            adulterado.cabecalhos == certo.cabecalhos and adulterado != certo,
            "o ensaio não adulterou o que a assinatura cobre",
        )

        def ler(recebido: AvisoRecebido) -> Any:
            return _tentar(
                lambda: avisos.ler(recebido.cabecalhos, recebido.corpo, recebido.consulta)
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
        return entrega, ler(certo), falsos, trocados, impl.consulta.consultar(entrega.id_externo)

    def verificar_aviso(saida: Any) -> None:
        if saida is None:
            return
        entrega, lido, falsos, trocados, atual = saida
        _exigir(lido == AvisoDeEntrega(entrega=entrega.id_externo), "aviso de outra entrega")
        for trocado in trocados:
            _exigir(
                trocado == lido or isinstance(trocado, AvisoNaoAutenticado),
                f"a parte não assinada mudou a resposta: {trocado!r}",
            )
        for falso in falsos:
            _exigir(isinstance(falso, AvisoNaoAutenticado), f"aviso falso aceito: {falso!r}")
            _exigir(_sem_cadeia(falso), "erro com a cadeia original")
        _exigir(atual.estado is entrega.estado, "o aviso mudou o estado")

    return [
        CasoDeContrato("cota sem efeito e despacha", despacha, verificar_despacha),
        CasoDeContrato("tempo esgotado é desconhecido e se consulta", timeout, verificar_timeout),
        CasoDeContrato("a mesma chave não despacha duas vezes", repete, verificar_repete),
        CasoDeContrato("cotação vencida não despacha", vencida, verificar_vencida),
        CasoDeContrato("recusa provada não despacha", recusa, verificar_recusa),
        CasoDeContrato("sem cobertura é resposta", sem_cobertura, verificar_sem_cobertura),
        CasoDeContrato("ausência e falha de leitura", ausente, verificar_ausente),
        CasoDeContrato("o estado avança e não volta", avanca, verificar_avanca),
        CasoDeContrato("sem entregador é fim", sem_entregador, verificar_sem_entregador),
        CasoDeContrato("cancela antes da coleta", cancela, verificar_cancela),
        CasoDeContrato("não despacha por outra loja", outra_loja, verificar_outra_loja),
        CasoDeContrato("aviso só aponta a entrega", aviso, verificar_aviso),
    ]
