"""Traduz o que o Mercado Pago devolve para o contrato. O que não se traduz com certeza falha."""

from __future__ import annotations

import base64
import hashlib
import json
import re
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

from contracts.conta import EmpresaRef
from contracts.dinheiro import Moeda, Money
from contracts.pagamento import (
    COBRANCA_CONTESTADA,
    LISTA_INCOMPLETA,
    Cobranca,
    CobrancaIlegivel,
    ConsultaDePagamento,
    EstadoDaCobranca,
    EstadoDoEstorno,
    Estorno,
    ListagemDeCobrancas,
    PedidoDeEstorno,
    PeriodoDeCobrancas,
)
from contracts.provedor import ConsultaIndisponivel, NaoLocalizado

from .cliente import ClienteMercadoPago, Prazo, Resposta

CAMPO_DA_CHAVE = "fizzit_chave"
"""Campo de ``metadata`` com a chave original: ``external_reference`` só aceita 64 caracteres."""

_PREFIXO = "fz-"

_CANCELADAS = {
    "expired": EstadoDaCobranca.EXPIRADA,
    "by_collector": EstadoDaCobranca.CANCELADA,
    "by_payer": EstadoDaCobranca.CANCELADA,
    "by_admin": EstadoDaCobranca.CANCELADA,
}
_ESTORNOS = {
    "in_process": EstadoDoEstorno.SOLICITADO,
    "approved": EstadoDoEstorno.EFETIVADO,
    "rejected": EstadoDoEstorno.RECUSADO,
    "cancelled": EstadoDoEstorno.RECUSADO,
}


@dataclass(frozen=True, slots=True)
class ContaNoProvedor:
    """A empresa e a conta do Mercado Pago que recebe por ela, no modo esperado."""

    empresa: EmpresaRef
    recebedor: str
    producao: bool


class _Ilegivel(ValueError):
    def __init__(self, codigo: str) -> None:
        self.codigo = codigo
        super().__init__(codigo)


def referencia(empresa: EmpresaRef, operacao: str, chave: str) -> str:
    """Referência de 46 caracteres aceitos pela API, sempre a mesma para a mesma chave."""
    partes = json.dumps([empresa.tenant_id, empresa.id, operacao, chave]).encode()
    resumo = base64.urlsafe_b64encode(hashlib.sha256(partes).digest())
    return _PREFIXO + resumo.decode().rstrip("=")


def referencia_da_cobranca(empresa: EmpresaRef, chave: str) -> str:
    return referencia(empresa, "cobranca", chave)


def _centavos(valor: object) -> int:
    """Centavos exatos. A API devolve o valor ora como número, ora como texto."""
    if isinstance(valor, bool) or not isinstance(valor, int | str | Decimal):
        raise _Ilegivel("valor_ilegivel")
    if isinstance(valor, str) and len(valor) > 24:
        raise _Ilegivel("valor_ilegivel")
    numero = Decimal(valor)
    if not numero.is_finite() or abs(numero) > 10**15:
        raise _Ilegivel("valor_ilegivel")
    centavos = numero * 100
    if centavos != int(centavos):
        raise _Ilegivel("valor_ilegivel")
    return int(centavos)


def _dinheiro(valor: object) -> Money:
    return Money(centavos=_centavos(valor), moeda=Moeda.BRL)


def _id(valor: object) -> str:
    texto = str(valor) if isinstance(valor, int | str) and not isinstance(valor, bool) else ""
    if not (texto.isascii() and texto.isdigit()):
        raise _Ilegivel("id_ilegivel")
    return texto


def _estado(dados: dict[str, Any], estornado: int) -> EstadoDaCobranca:
    status, detalhe = dados.get("status"), dados.get("status_detail")
    if status in ("in_mediation", "charged_back"):
        raise _Ilegivel(COBRANCA_CONTESTADA)
    if status == "pending" and not estornado:
        return EstadoDaCobranca.ABERTA
    if status == "cancelled" and not estornado and detalhe in _CANCELADAS:
        return _CANCELADAS[detalhe]
    if status == "approved" and detalhe == "accredited" and not estornado:
        return EstadoDaCobranca.PAGA
    if status == "approved" and detalhe == "partially_refunded" and estornado:
        return EstadoDaCobranca.ESTORNADA_EM_PARTE
    if status == "refunded" and estornado:
        return EstadoDaCobranca.ESTORNADA
    # Disputa, análise, captura e qualquer detalhe novo: uma pessoa olha.
    raise _Ilegivel("estado_sem_traducao")


def _traduzir(dados: Any, conta: ContaNoProvedor, lida_em: datetime) -> Cobranca | None:
    if not isinstance(dados, dict):
        raise _Ilegivel("resposta_ilegivel")
    id_externo = _id(dados.get("id"))
    metadados = dados.get("metadata")
    chave = metadados.get(CAMPO_DA_CHAVE) if isinstance(metadados, dict) else None
    externa = dados.get("external_reference")
    if chave is None:
        if isinstance(externa, str) and externa.startswith(_PREFIXO):
            raise _Ilegivel("chave_perdida")  # é nossa, mas não se sabe qual
        return None
    if not isinstance(chave, str) or externa != referencia_da_cobranca(conta.empresa, chave):
        raise _Ilegivel("referencia_divergente")
    if _id(dados.get("collector_id")) != conta.recebedor:
        raise _Ilegivel("recebedor_divergente")
    if dados.get("live_mode") is not conta.producao:
        raise _Ilegivel("modo_divergente")
    if dados.get("currency_id") != Moeda.BRL:
        raise _Ilegivel("moeda_divergente")
    estornado = _centavos(dados.get("transaction_amount_refunded") or 0)
    estado = _estado(dados, estornado)
    pago = None
    if estado not in (
        EstadoDaCobranca.ABERTA,
        EstadoDaCobranca.EXPIRADA,
        EstadoDaCobranca.CANCELADA,
    ):
        detalhes = dados["transaction_details"]
        # Não está escrito se o total já inclui o que foi pago a mais.
        if _centavos(detalhes.get("overpaid_amount") or 0):
            raise _Ilegivel("pago_a_mais")
        pago = _dinheiro(detalhes["total_paid_amount"])
    pix = None
    if estado is EstadoDaCobranca.ABERTA:
        pix = dados.get("point_of_interaction", {}).get("transaction_data", {}).get("qr_code")
        if not pix:
            raise _Ilegivel("sem_codigo_pix")
    return Cobranca(
        chave=chave,
        empresa=conta.empresa,
        id_externo=id_externo,
        estado=estado,
        valor=_dinheiro(dados["transaction_amount"]),
        valor_pago=pago,
        valor_estornado=_dinheiro(dados["transaction_amount_refunded"]) if estornado else None,
        pix=pix,
        expira_em=datetime.fromisoformat(dados["date_of_expiration"]),
        lida_em=lida_em,
    )


def _sem_cadeia[T](ler: Callable[[], T]) -> T:
    """A exceção original guarda pedaços da resposta; a nossa sai fora do ``except``."""
    codigo = "resposta_ilegivel"
    try:
        return ler()
    except _Ilegivel as erro:
        codigo = erro.codigo
    except (ArithmeticError, AttributeError, LookupError, TypeError, ValueError):
        pass
    raise ConsultaIndisponivel(codigo)


def ler_cobranca(resposta: Resposta, conta: ContaNoProvedor, lida_em: datetime) -> Cobranca | None:
    """``None`` se a venda não tem chave nossa. Levanta ``ConsultaIndisponivel``."""
    return _sem_cadeia(lambda: _traduzir(resposta.json(), conta, lida_em))


def ler_estorno(resposta: Resposta, pedido: PedidoDeEstorno, lido_em: datetime) -> Estorno:
    """O estorno recém-pedido. Levanta ``ConsultaIndisponivel`` se é de outro ou ilegível."""

    def ler() -> Estorno:
        dados = resposta.json()
        if _id(dados["payment_id"]) != pedido.cobranca or _dinheiro(dados["amount"]) != (
            pedido.valor
        ):
            raise _Ilegivel("estorno_divergente")
        return Estorno(
            chave=pedido.chave,
            empresa=pedido.empresa,
            cobranca=pedido.cobranca,
            id_externo=_id(dados["id"]),
            estado=_ESTORNOS[dados["status"]],
            valor=pedido.valor,
            lido_em=lido_em,
        )

    return _sem_cadeia(ler)


def _estornos_vivos(dados: Any, cobranca: str) -> dict[str, Money]:
    """Valor de cada estorno feito ou em andamento. O recusado não devolveu nada."""
    if not isinstance(dados, list):
        raise _Ilegivel("lista_de_estornos_ilegivel")
    if any(_id(item["payment_id"]) != cobranca for item in dados):
        raise _Ilegivel("estorno_divergente")
    return {
        _id(item["id"]): _dinheiro(item["amount"])
        for item in dados
        if _ESTORNOS[item["status"]] is not EstadoDoEstorno.RECUSADO
    }


class ConsultaMercadoPago(ConsultaDePagamento):
    """Leitura na conta de uma empresa, sem efeito."""

    def __init__(
        self,
        cliente: ClienteMercadoPago,
        conta: ContaNoProvedor,
        *,
        tempo_limite: float,
        relogio: Callable[[], datetime],
    ) -> None:
        self._cliente = cliente
        self._conta = conta
        self._tempo_limite = tempo_limite
        self._relogio = relogio

    def consultar(self, cobranca: str) -> Cobranca | None:
        return self.obter(Prazo(self._tempo_limite), cobranca)

    def consultar_por_chave(self, chave: str) -> Cobranca | NaoLocalizado:
        achada = self.localizar(Prazo(self._tempo_limite), chave)
        # Não está escrito em quanto tempo a cobrança nova aparece na busca: ausência não prova.
        return achada or NaoLocalizado(conclusiva=False)

    def consultar_estorno(self, cobranca: str, chave: str) -> Estorno | NaoLocalizado:
        """Sempre inconclusiva: o estorno do Mercado Pago não guarda referência nossa."""
        return NaoLocalizado(conclusiva=False)

    def obter(self, prazo: Prazo, cobranca: str) -> Cobranca | None:
        lida, _ = self._obter_para_listagem(prazo, cobranca)
        return lida

    def _obter_para_listagem(self, prazo: Prazo, cobranca: str) -> tuple[Cobranca | None, bool]:
        """Distingue 404 de leitura completa sem marcador, que não prova cobrança nossa."""
        antes = (
            self._relogio()
        )  # consulta lenta não pode parecer mais nova que o aviso do pagamento
        resposta = self._cliente.obter(prazo, cobranca)
        if resposta is not None and resposta.status == 404:
            return None, True
        lida = ler_cobranca(_lida(resposta), self._conta, antes)
        if lida is not None and lida.id_externo != cobranca:
            raise ConsultaIndisponivel("cobranca_divergente")
        return lida, False

    def estornos(self, prazo: Prazo, cobranca: str) -> dict[str, Money]:
        """Os estornos feitos ou em andamento na cobrança, por id."""
        resposta = _lida(self._cliente.listar_estornos(prazo, cobranca))
        return _sem_cadeia(lambda: _estornos_vivos(resposta.json(), cobranca))

    def localizar(self, prazo: Prazo, chave: str) -> Cobranca | None:
        esperada = referencia_da_cobranca(self._conta.empresa, chave)
        resposta = _lida(self._cliente.buscar(prazo, esperada))
        achado = _sem_cadeia(lambda: _unico(resposta.json(), esperada))
        if achado is None:
            return None
        # O resultado da busca não traz o código Pix; a leitura pelo id é a completa.
        cobranca = self.obter(prazo, achado)
        if cobranca is None or cobranca.chave != chave:
            raise ConsultaIndisponivel("cobranca_divergente")
        return cobranca


class ListagemMercadoPago(ListagemDeCobrancas):
    """Conferência de cobranças da conta, paginada sem aceitar uma lista cortada."""

    _TAMANHO_DA_PAGINA = 50
    _OFFSET_MAXIMO = 10_000
    _PERIODO_MAXIMO = timedelta(days=365)

    def __init__(
        self,
        cliente: ClienteMercadoPago,
        consulta: ConsultaMercadoPago,
        conta: ContaNoProvedor,
        *,
        tempo_limite: float,
        tempo_limite_listagem: float,
        relogio: Callable[[], datetime],
    ) -> None:
        self._cliente = cliente
        self._consulta = consulta
        self._conta = conta
        self._tempo_limite = tempo_limite
        self._tempo_limite_listagem = tempo_limite_listagem
        self._relogio = relogio

    def listar(self, periodo: PeriodoDeCobrancas) -> tuple[Cobranca | CobrancaIlegivel, ...]:
        inicio = periodo.desde.astimezone(UTC)
        fim = periodo.ate.astimezone(UTC)
        agora = self._relogio().astimezone(UTC)
        # A API cobre os últimos doze meses e recusa intervalos de 365 dias ou mais. A margem
        # de um segundo em cada ponta torna a fronteira inclusiva/exclusiva do provedor irrelevante;
        # os resultados são filtrados de novo pelo intervalo [desde, ate) do contrato.
        if inicio < agora - self._PERIODO_MAXIMO + timedelta(seconds=1):
            raise ConsultaIndisponivel(LISTA_INCOMPLETA)
        busca_inicio = inicio - timedelta(seconds=1)
        busca_fim = fim + timedelta(seconds=1)
        if busca_fim - busca_inicio >= self._PERIODO_MAXIMO:
            raise ConsultaIndisponivel(LISTA_INCOMPLETA)

        prazo = Prazo(
            self._tempo_limite_listagem,
            limite_por_chamada=self._tempo_limite,
        )
        itens: list[Any] = []
        total_esperado: int | None = None
        offset = 0
        ids_vistos: set[str] = set()
        while total_esperado is None or offset < total_esperado:
            falha_de_pagina = False
            try:
                resposta = self._cliente.buscar_periodo(
                    prazo,
                    recebedor=self._conta.recebedor,
                    desde=busca_inicio,
                    ate=busca_fim,
                    offset=offset,
                    limite=self._TAMANHO_DA_PAGINA,
                )

                def ler_pagina(
                    resposta_da_pagina: Resposta | None = resposta,
                ) -> tuple[int, int, int, list[Any]]:
                    return _dados_da_pagina(_lida(resposta_da_pagina).json())

                pagina = _sem_cadeia(ler_pagina)
            except ConsultaIndisponivel:
                falha_de_pagina = True
            if falha_de_pagina:
                raise ConsultaIndisponivel(LISTA_INCOMPLETA)

            total, limite, pagina_offset, resultados = pagina
            if (
                total_esperado is not None
                and total != total_esperado
                or pagina_offset != offset
                or limite < 1
                or limite > self._TAMANHO_DA_PAGINA
                or len(resultados) > limite
                or total > self._OFFSET_MAXIMO + self._TAMANHO_DA_PAGINA
            ):
                raise ConsultaIndisponivel(LISTA_INCOMPLETA)
            total_esperado = total
            if offset == 0 and total == 0:
                if resultados:
                    raise ConsultaIndisponivel(LISTA_INCOMPLETA)
                break
            if not resultados or offset + len(resultados) > total:
                raise ConsultaIndisponivel(LISTA_INCOMPLETA)
            for item in resultados:
                if isinstance(item, dict):
                    try:
                        id_externo = _id(item.get("id"))
                    except _Ilegivel:
                        pass
                    else:
                        if id_externo in ids_vistos:
                            raise ConsultaIndisponivel(LISTA_INCOMPLETA)
                        ids_vistos.add(id_externo)
            itens.extend(resultados)
            offset += len(resultados)
            if offset < total and offset > self._OFFSET_MAXIMO:
                raise ConsultaIndisponivel(LISTA_INCOMPLETA)

        saida: list[Cobranca | CobrancaIlegivel] = []
        for item in itens:
            if not _pode_ser_nossa(item):
                continue
            if not isinstance(item, dict):
                saida.append(_marcar_ilegivel({}, "item_ilegivel", self._conta.empresa))
                continue
            try:
                criada_em = _data_de_criacao(item.get("date_created"))
            except _Ilegivel as erro:
                saida.append(_marcar_ilegivel(item, erro.codigo, self._conta.empresa))
                continue
            if not inicio <= criada_em < fim:
                continue
            try:
                id_externo = _id(item.get("id"))
            except _Ilegivel as erro:
                saida.append(_marcar_ilegivel(item, erro.codigo, self._conta.empresa))
                continue
            falha_de_leitura = False
            cobranca: Cobranca | None = None
            codigo_ilegivel: str | None = None
            nao_localizada = False
            try:
                cobranca, nao_localizada = self._consulta._obter_para_listagem(prazo, id_externo)
            except ConsultaIndisponivel as erro:
                if erro.codigo == "sem_resposta" or erro.codigo.startswith("http_"):
                    falha_de_leitura = True
                else:
                    codigo_ilegivel = erro.codigo
            if falha_de_leitura:
                raise ConsultaIndisponivel(LISTA_INCOMPLETA)
            if codigo_ilegivel is not None:
                saida.append(_marcar_ilegivel(item, codigo_ilegivel, self._conta.empresa))
                continue
            if cobranca is None:
                if nao_localizada or _tem_marcador_de_origem(item):
                    saida.append(_marcar_ilegivel(item, "origem_ilegivel", self._conta.empresa))
                continue
            saida.append(cobranca)
        return tuple(saida)


def _dados_da_pagina(dados: Any) -> tuple[int, int, int, list[Any]]:
    """Valida a forma da página antes de confiar em total, offset ou resultados."""
    if isinstance(dados, list) and len(dados) == 1:
        dados = dados[0]
    if not isinstance(dados, dict):
        raise _Ilegivel("lista_ilegivel")
    pagina, resultados = dados.get("paging"), dados.get("results")
    if not isinstance(pagina, dict) or not isinstance(resultados, list):
        raise _Ilegivel("lista_ilegivel")
    total, limite, offset = pagina.get("total"), pagina.get("limit"), pagina.get("offset")
    if (
        type(total) is not int
        or total < 0
        or type(limite) is not int
        or limite < 0
        or type(offset) is not int
        or offset < 0
    ):
        raise _Ilegivel("lista_ilegivel")
    return total, limite, offset, resultados


def _pode_ser_nossa(item: Any) -> bool:
    if not isinstance(item, dict):
        return True
    externa, metadata = item.get("external_reference"), item.get("metadata")
    if isinstance(metadata, dict) and CAMPO_DA_CHAVE in metadata:
        return True
    if not isinstance(externa, str) or not externa:
        return True
    return externa.startswith(_PREFIXO)


def _tem_marcador_de_origem(item: Any) -> bool:
    """A referência ou a chave da listagem prova que o item pode ser nosso."""
    if not isinstance(item, dict):
        return False
    externa, metadata = item.get("external_reference"), item.get("metadata")
    return (isinstance(metadata, dict) and CAMPO_DA_CHAVE in metadata) or (
        isinstance(externa, str) and externa.startswith(_PREFIXO)
    )


def _data_de_criacao(valor: Any) -> datetime:
    if not isinstance(valor, str):
        raise _Ilegivel("data_criacao_ilegivel")
    try:
        data = datetime.fromisoformat(valor.replace("Z", "+00:00"))
    except ValueError:
        raise _Ilegivel("data_criacao_ilegivel") from None
    if data.tzinfo is None or data.utcoffset() is None:
        raise _Ilegivel("data_criacao_ilegivel")
    return data.astimezone(UTC)


def _marcar_ilegivel(item: dict[str, Any], codigo: str, empresa: EmpresaRef) -> CobrancaIlegivel:
    metadata = item.get("metadata")
    chave = metadata.get(CAMPO_DA_CHAVE) if isinstance(metadata, dict) else None
    externa = item.get("external_reference")
    pertence_a_empresa = (
        isinstance(chave, str)
        and chave.isascii()
        and re.fullmatch(r"[A-Za-z0-9._:-]{1,128}", chave) is not None
        and externa == referencia_da_cobranca(empresa, chave)
    )
    id_externo: str | None = None
    if pertence_a_empresa:
        with suppress(_Ilegivel):
            id_externo = _id(item.get("id"))
    else:
        chave = None
    return CobrancaIlegivel(id_externo=id_externo, chave=chave, codigo=codigo)


def _lida(resposta: Resposta | None) -> Resposta:
    if resposta is None:
        raise ConsultaIndisponivel("sem_resposta")
    if not resposta.ok:
        raise ConsultaIndisponivel(f"http_{resposta.status}")
    return resposta


def _unico(dados: Any, esperada: str) -> str | None:
    """O id do único resultado. Página que não fecha com o total é leitura incompleta."""
    if isinstance(dados, list) and len(dados) == 1:  # é como o exemplo da referência aparece
        dados = dados[0]
    resultados, total = dados["results"], dados["paging"]["total"]
    if any(item["external_reference"] != esperada for item in resultados):
        raise _Ilegivel("busca_divergente")
    if len({_id(item["id"]) for item in resultados}) > 1:
        raise _Ilegivel("chave_duplicada")
    if type(total) is not int or total != len(resultados):
        raise _Ilegivel("busca_incompleta")
    return _id(resultados[0]["id"]) if resultados else None
