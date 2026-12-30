"""Pagamento: cobrança, estorno, consulta e aviso, sem nada de um provedor só. Versão: v1.

Decisões: ADR-25 (dinheiro direto para a empresa), ADR-45 (credencial no escopo dono), ADR-50 e
ADR-68 (efeito e reconciliação), ADR-63 (estorno) e ADR-123.

- **Uma instância por empresa.** Conta e credencial entram na fábrica do conector; pedido de outra
  empresa levanta ``EmpresaDivergente`` antes de qualquer chamada.
- **Desconhecido se consulta com a mesma chave** e nunca autoriza outra cobrança; ver
  ``contracts/provedor.py``.
- **O estado só avança** (``Cobranca.avancar``). Pagamento descoberto depois do vencimento ou do
  cancelamento avança para ``paga``: dinheiro recebido nunca é ignorado. Leitura mais nova que
  volta atrás é ``LeituraDivergente``: alerta, nunca silêncio.
- **Aviso só diz qual cobrança consultar.** Não traz estado nem valor.
- **Nada tem valor padrão:** vencimento e teto de estorno são configuração da loja (ADR-119).
- **O e-mail do pagador é dado pessoal:** vai ao provedor e a mais ninguém. Não aparece em ``repr``,
  em log nem no ``ValidationError``, nem em ``errors()``, nem com JSON
  malformado (``contracts.modelo.SemEntradaNoErro``).

Chamadas síncronas, com tempo-limite total, sem retry próprio e fora de transação (ADR-89).
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import timedelta
from enum import StrEnum
from typing import Annotated, Literal, Protocol, Self, runtime_checkable

from pydantic import (
    AfterValidator,
    AwareDatetime,
    ConfigDict,
    Field,
    model_validator,
)

from contracts.classificacao import ClasseDeDado, classe
from contracts.conta import EmpresaRef, IdExterno, IdOpaco
from contracts.dinheiro import Money
from contracts.modelo import ModeloImutavel, SemEntradaNoErro
from contracts.pagador import EmailDoPagador as EmailDoPagador
from contracts.pagador import Pagador as Pagador
from contracts.pedido import NumeroDaRevisao, PedidoRef
from contracts.provedor import NaoLocalizado
from contracts.reconciliacao import IdDoDestinatario

_SEM_ENTRADA_NO_ERRO = ConfigDict(frozen=True, extra="forbid", hide_input_in_errors=True)


def _positivo(valor: Money) -> Money:
    if valor.centavos <= 0:
        raise ValueError("valor precisa ser maior que zero")
    return valor


ValorPositivo = Annotated[Money, AfterValidator(_positivo)]
"""Valor maior que zero. Pedido de total zero não gera cobrança. Versão: v1."""

PixCopiaECola = Annotated[str, Field(min_length=1, max_length=1000, pattern=r"^[ -~]+$")]
"""Código Pix que o cliente cola no banco; o QR se desenha a partir dele. Versão: v1."""


EMAIL_DO_PAGADOR_AUSENTE = "email_do_pagador_ausente"
"""Código da recusa de cobrança sem o e-mail que o provedor exige. Versão: v1."""

EMAIL_DO_PAGADOR_INVALIDO = "email_do_pagador_invalido"
"""Código da recusa neutra: o provedor provou que recusou só por causa do e-mail. Versão: v1.

É o mesmo em todo provedor e o único que deixa o pagador corrigir (ADR-136). Na dúvida sobre a
causa, a recusa leva outro código.
"""

COBRANCA_CONTESTADA = "cobranca_contestada"
"""Código da leitura de cobrança em disputa. Versão: v1.

Vai em ``ConsultaIndisponivel`` e em ``CobrancaIlegivel``. O v1 não tem estado para a disputa: ela
impede iniciar o preparo e vai a uma pessoa. Quem consome separa este código da falha passageira de
leitura: com ele, repetir a consulta não resolve, e o alerta a uma pessoa sai logo.
"""

LISTA_INCOMPLETA = "lista_incompleta"
"""Código de ``ConsultaIndisponivel`` da lista que não veio inteira. Versão: v1."""


class ErroDePagamento(Exception):
    """Base dos erros de uso do contrato de pagamento v1. Sem valor nem dado pessoal."""


class EmpresaDivergente(ErroDePagamento):
    """O pedido é de outra empresa ou conta. Nada foi enviado."""


class LeituraDivergente(ErroDePagamento):
    """A leitura é de outra cobrança ou estorno, de outro valor, ou contradiz o que já se sabe.

    Alerte; não mude o estado. Duas leituras podem se cruzar: vale consultar de novo uma vez antes
    de chamar uma pessoa.
    """


# ---------------------------------------------------------------------------------------------
# Cobrança
# ---------------------------------------------------------------------------------------------


class EstadoDaCobranca(StrEnum):
    """Estado conferido no provedor. Versão: v1.

    Ordem: ``aberta``, depois ``expirada`` ou ``cancelada``, depois ``paga``,
    ``estornada_em_parte`` e ``estornada``. Estado do provedor sem tradução certa é
    ``ConsultaIndisponivel``, nunca o mais parecido; o da cobrança em disputa leva o código
    ``COBRANCA_CONTESTADA``.
    """

    ABERTA = "aberta"
    EXPIRADA = "expirada"
    CANCELADA = "cancelada"
    PAGA = "paga"
    ESTORNADA_EM_PARTE = "estornada_em_parte"
    ESTORNADA = "estornada"


_ORDEM = {
    EstadoDaCobranca.ABERTA: 1,
    EstadoDaCobranca.EXPIRADA: 2,
    EstadoDaCobranca.CANCELADA: 2,
    EstadoDaCobranca.PAGA: 3,
    EstadoDaCobranca.ESTORNADA_EM_PARTE: 4,
    EstadoDaCobranca.ESTORNADA: 5,
}


class PedidoDeCobranca(SemEntradaNoErro, ModeloImutavel):
    """Cobrança Pix de uma revisão aceita. Versão: v1.

    - ``chave``: nossa, gravada antes da chamada e fixa entre as tentativas. O conector a grava na
      cobrança do provedor, para reconhecê-la depois. Se a referência do provedor não comporta a
      chave (há limite de 64 caracteres), o conector deriva dela uma referência que cabe: sempre a
      mesma para a mesma chave e nunca igual para duas. ``Cobranca.chave`` segue sendo a original,
      também na leitura pelo id do provedor.
    - ``valor``: o total da revisão, lido do banco.
    - Versão esperada e precondições do pedido ficam na operação da outbox, que as confere na
      admissão (ADR-68); o provedor não as recebe.
    - ``expira_em``: sem padrão. Fora do que o provedor aceita, a operação é recusada, nunca
      ajustada em silêncio.
    - ``pagador``: exigido só se ``CapacidadesDePagamento.exige_email_do_pagador``.
    """

    model_config = _SEM_ENTRADA_NO_ERRO

    chave: Annotated[IdOpaco, classe(ClasseDeDado.INTERNA)]
    empresa: Annotated[EmpresaRef, classe(ClasseDeDado.INTERNA)]
    pedido: Annotated[PedidoRef, classe(ClasseDeDado.INTERNA)]
    revisao: Annotated[NumeroDaRevisao, classe(ClasseDeDado.INTERNA)]
    valor: Annotated[ValorPositivo, classe(ClasseDeDado.FINANCEIRA_FISCAL)]
    expira_em: Annotated[AwareDatetime, classe(ClasseDeDado.INTERNA)]
    pagador: Annotated[Pagador | None, Field(repr=False), classe(ClasseDeDado.PESSOAL)] = None

    @model_validator(mode="after")
    def _mesma_conta(self) -> Self:
        if self.empresa.tenant_id != self.pedido.tenant_id:
            raise ValueError("empresa e pedido são de contas diferentes")
        return self


class Cobranca(ModeloImutavel):
    """Uma cobrança como o provedor a mostra agora. Versão: v1.

    - ``valor_pago`` existe desde ``paga``. Pode ser diferente de ``valor``: só ``quitada`` diz que
      o pedido está pago.
    - ``valor_estornado`` é o acumulado, inclusive o que alguém estornou no painel do provedor.
    - ``pix`` existe sempre em ``aberta``, também na leitura que recupera uma resposta perdida.
    - ``lida_em`` é o instante antes de a chamada ao provedor sair, não o da resposta. Assim uma
      consulta lenta, feita antes do pagamento, não parece mais nova que a leitura que já mostrou
      ``paga``.
    """

    model_config = _SEM_ENTRADA_NO_ERRO

    chave: Annotated[IdOpaco, classe(ClasseDeDado.INTERNA)]
    empresa: Annotated[EmpresaRef, classe(ClasseDeDado.INTERNA)]
    id_externo: Annotated[IdExterno, classe(ClasseDeDado.INTERNA)]
    estado: Annotated[EstadoDaCobranca, classe(ClasseDeDado.INTERNA)]
    valor: Annotated[ValorPositivo, classe(ClasseDeDado.FINANCEIRA_FISCAL)]
    valor_pago: Annotated[ValorPositivo | None, classe(ClasseDeDado.FINANCEIRA_FISCAL)] = None
    valor_estornado: Annotated[ValorPositivo | None, classe(ClasseDeDado.FINANCEIRA_FISCAL)] = None
    pix: Annotated[
        PixCopiaECola | None, Field(repr=False), classe(ClasseDeDado.FINANCEIRA_FISCAL)
    ] = None
    expira_em: Annotated[AwareDatetime, classe(ClasseDeDado.INTERNA)]
    lida_em: Annotated[AwareDatetime, classe(ClasseDeDado.INTERNA)]

    @model_validator(mode="after")
    def _coerente(self) -> Self:
        e = EstadoDaCobranca
        if (self.valor_pago is not None) != (_ORDEM[self.estado] >= _ORDEM[e.PAGA]):
            raise ValueError("valor_pago existe se e só se houve pagamento")
        estornada = self.estado in (e.ESTORNADA_EM_PARTE, e.ESTORNADA)
        if (self.valor_estornado is not None) != estornada:
            raise ValueError("valor_estornado existe se e só se houve estorno")
        moedas = {v.moeda for v in (self.valor, self.valor_pago, self.valor_estornado) if v}
        if len(moedas) != 1:
            raise ValueError("moedas diferentes na cobrança")
        if self.valor_pago is not None and self.valor_estornado is not None:
            falta = self.valor_pago.centavos - self.valor_estornado.centavos
            if falta < 0 or (falta == 0) != (self.estado is e.ESTORNADA):
                raise ValueError("estado incompatível com o valor estornado")
        if self.estado is e.ABERTA and self.pix is None:
            raise ValueError("cobrança aberta sem o código Pix")
        return self

    @property
    def quitada(self) -> bool:
        """Paga pelo valor exato, sem estorno: o que ``registrar_pagamento`` exige."""
        return self.estado is EstadoDaCobranca.PAGA and self.valor_pago == self.valor

    def avancar(self, leitura: Cobranca) -> Cobranca:
        """A mais avançada entre esta e a ``leitura`` da mesma cobrança.

        Leitura que não avança, se igual, mais antiga ou da mesma hora, devolve a própria
        cobrança; entre estornos parciais vale o maior acumulado. ``expirada`` e ``cancelada``
        têm a mesma posição: uma não troca nem contradiz a outra.

        Levanta ``LeituraDivergente``, em qualquer ordem de leitura, se chave, empresa, id ou valor
        não são os mesmos ou se as duas trazem valor pago e ele difere. Levanta também se a
        ``leitura`` é mais nova (``lida_em``) e volta atrás: estado anterior na ordem de
        ``EstadoDaCobranca`` ou acumulado estornado menor.
        """
        iguais = ("chave", "empresa", "id_externo", "valor")
        if any(getattr(self, campo) != getattr(leitura, campo) for campo in iguais):
            raise LeituraDivergente("leitura de outra cobrança")
        pagos = (self.valor_pago, leitura.valor_pago)
        if None not in pagos and pagos[0] != pagos[1]:
            raise LeituraDivergente("outro valor pago na mesma cobrança")
        if leitura.lida_em > self.lida_em and leitura._posicao() < self._posicao():
            raise LeituraDivergente("leitura mais nova volta atrás do que já se sabe")
        return leitura if leitura._posicao() > self._posicao() else self

    def _posicao(self) -> tuple[int, int]:
        estornado = self.valor_estornado
        return _ORDEM[self.estado], estornado.centavos if estornado else 0


class PeriodoDeCobrancas(ModeloImutavel):
    """Intervalo de criação no provedor: inclui ``desde`` e exclui ``ate``. Versão: v1."""

    model_config = _SEM_ENTRADA_NO_ERRO

    desde: Annotated[AwareDatetime, classe(ClasseDeDado.INTERNA)]
    ate: Annotated[AwareDatetime, classe(ClasseDeDado.INTERNA)]

    @model_validator(mode="after")
    def _nao_vazio(self) -> Self:
        if self.ate <= self.desde:
            raise ValueError("período vazio")
        return self


class CobrancaIlegivel(ModeloImutavel):
    """Item da lista que é nosso, ou pode ser, e não se traduz com certeza. Versão: v1.

    Vira alerta para uma pessoa; nunca é omitido nem vira a ``Cobranca`` mais parecida.
    ``id_externo`` e ``chave`` vêm quando dá para ler. ``codigo`` é o mesmo que a consulta da
    cobrança daria em ``ConsultaIndisponivel``, sem texto do provedor.
    """

    model_config = _SEM_ENTRADA_NO_ERRO

    id_externo: Annotated[IdExterno | None, classe(ClasseDeDado.INTERNA)]
    chave: Annotated[IdOpaco | None, classe(ClasseDeDado.INTERNA)]
    codigo: Annotated[
        str,
        Field(min_length=1, max_length=64, pattern=r"^[a-z0-9_]+$"),
        classe(ClasseDeDado.INTERNA),
    ]


class PedidoDeCancelamento(ModeloImutavel):
    """Fechar uma cobrança ainda não paga. Versão: v1. ``chave`` é própria deste cancelamento."""

    model_config = _SEM_ENTRADA_NO_ERRO

    chave: Annotated[IdOpaco, classe(ClasseDeDado.INTERNA)]
    empresa: Annotated[EmpresaRef, classe(ClasseDeDado.INTERNA)]
    cobranca: Annotated[IdExterno, classe(ClasseDeDado.INTERNA)]


# ---------------------------------------------------------------------------------------------
# Estorno
# ---------------------------------------------------------------------------------------------


class MotivoDoEstorno(StrEnum):
    """Os dois únicos motivos de estorno automático (ADR-63). Versão: v1."""

    PAGAMENTO_TARDIO_SEM_RECURSO = "pagamento_tardio_sem_recurso"
    COBRANCA_DUPLICADA = "cobranca_duplicada"


class EstornoAutomatico(ModeloImutavel):
    """Autorização da rotina, com o teto por operação que a empresa configurou. Versão: v1."""

    model_config = _SEM_ENTRADA_NO_ERRO

    tipo: Annotated[Literal["automatico"], classe(ClasseDeDado.PUBLICA)] = "automatico"
    motivo: Annotated[MotivoDoEstorno, classe(ClasseDeDado.INTERNA)]
    teto: Annotated[ValorPositivo, classe(ClasseDeDado.FINANCEIRA_FISCAL)]


class EstornoPorPessoa(ModeloImutavel):
    """Autorização de uma pessoa autenticada, fora do canal da equipe e do bot. Versão: v1."""

    model_config = _SEM_ENTRADA_NO_ERRO

    tipo: Annotated[Literal["pessoa"], classe(ClasseDeDado.PUBLICA)] = "pessoa"
    pessoa: Annotated[IdDoDestinatario, classe(ClasseDeDado.INTERNA)]


class PedidoDeEstorno(ModeloImutavel):
    """Devolver parte ou tudo de uma cobrança paga. Versão: v1.

    Automático acima do teto, ou em outra moeda, levanta ``ValidationError``: vira exceção para uma
    pessoa. Não há teto padrão.
    """

    model_config = _SEM_ENTRADA_NO_ERRO

    chave: Annotated[IdOpaco, classe(ClasseDeDado.INTERNA)]
    empresa: Annotated[EmpresaRef, classe(ClasseDeDado.INTERNA)]
    cobranca: Annotated[IdExterno, classe(ClasseDeDado.INTERNA)]
    valor: Annotated[ValorPositivo, classe(ClasseDeDado.FINANCEIRA_FISCAL)]
    autorizacao: Annotated[
        EstornoAutomatico | EstornoPorPessoa,
        Field(discriminator="tipo"),
        classe(ClasseDeDado.FINANCEIRA_FISCAL),
    ]

    @model_validator(mode="after")
    def _dentro_do_teto(self) -> Self:
        if isinstance(self.autorizacao, EstornoAutomatico):
            teto = self.autorizacao.teto
            if self.valor.moeda != teto.moeda or self.valor.centavos > teto.centavos:
                raise ValueError("estorno automático acima do teto")
        return self


class EstadoDoEstorno(StrEnum):
    """``solicitado`` ainda pode falhar; os outros dois são fim. Versão: v1."""

    SOLICITADO = "solicitado"
    EFETIVADO = "efetivado"
    RECUSADO = "recusado"


class Estorno(ModeloImutavel):
    """Um estorno nosso como o provedor o mostra. Versão: v1.

    ``lido_em`` é o instante antes de a chamada ao provedor sair, como em ``Cobranca.lida_em``.
    """

    model_config = _SEM_ENTRADA_NO_ERRO

    chave: Annotated[IdOpaco, classe(ClasseDeDado.INTERNA)]
    empresa: Annotated[EmpresaRef, classe(ClasseDeDado.INTERNA)]
    cobranca: Annotated[IdExterno, classe(ClasseDeDado.INTERNA)]
    id_externo: Annotated[IdExterno, classe(ClasseDeDado.INTERNA)]
    estado: Annotated[EstadoDoEstorno, classe(ClasseDeDado.INTERNA)]
    valor: Annotated[ValorPositivo, classe(ClasseDeDado.FINANCEIRA_FISCAL)]
    lido_em: Annotated[AwareDatetime, classe(ClasseDeDado.INTERNA)]

    def avancar(self, leitura: Estorno) -> Estorno:
        """Só sai de ``solicitado``; depois do fim, devolve o próprio estorno.

        Levanta ``LeituraDivergente``, em qualquer ordem de leitura, se a leitura é de outro estorno
        ou diz outro fim: o dinheiro pode ter saído onde se pensava que não, ou o contrário. Levanta
        também se ela é mais nova (``lido_em``) e volta a ``solicitado``.
        """
        iguais = ("chave", "empresa", "cobranca", "id_externo", "valor")
        if any(getattr(self, campo) != getattr(leitura, campo) for campo in iguais):
            raise LeituraDivergente("leitura de outro estorno")
        if self.estado is EstadoDoEstorno.SOLICITADO:
            return leitura
        if leitura.estado is EstadoDoEstorno.SOLICITADO:
            if leitura.lido_em > self.lido_em:
                raise LeituraDivergente("estorno terminado voltou a solicitado")
        elif leitura.estado is not self.estado:
            raise LeituraDivergente("dois fins para o mesmo estorno")
        return self


# ---------------------------------------------------------------------------------------------
# Capacidades, aviso e portas
# ---------------------------------------------------------------------------------------------


class CapacidadesDePagamento(ModeloImutavel):
    """O que o provedor comprovadamente faz; na dúvida, ``False`` ou ``None``. Versão: v1.

    - ``localiza_cobranca_por_chave`` e ``localiza_estorno_por_chave``: acha cada um pela nossa
      chave; um não garante o outro. Sem isso, resultado desconhecido daquela operação só se
      resolve com uma pessoa.
    - ``exige_email_do_pagador``: o provedor não cobra sem o e-mail de quem paga. Aqui a dúvida é
      ``True``.
    - ``validade_minima`` e ``validade_maxima``: limites do ``expira_em``; ``None`` se o provedor
      não publica.
    - ``lista_cobrancas_por_periodo``: há uma ``ListagemDeCobrancas`` para esta empresa. Quem foi
      escrito antes do campo fica com ``False``.
    """

    model_config = _SEM_ENTRADA_NO_ERRO

    localiza_cobranca_por_chave: Annotated[bool, classe(ClasseDeDado.INTERNA)]
    localiza_estorno_por_chave: Annotated[bool, classe(ClasseDeDado.INTERNA)]
    exige_email_do_pagador: Annotated[bool, classe(ClasseDeDado.INTERNA)]
    cancela: Annotated[bool, classe(ClasseDeDado.INTERNA)]
    estorna: Annotated[bool, classe(ClasseDeDado.INTERNA)]
    estorna_em_parte: Annotated[bool, classe(ClasseDeDado.INTERNA)]
    validade_minima: Annotated[timedelta | None, classe(ClasseDeDado.INTERNA)]
    validade_maxima: Annotated[timedelta | None, classe(ClasseDeDado.INTERNA)]
    lista_cobrancas_por_periodo: Annotated[bool, classe(ClasseDeDado.INTERNA)] = False


class AvisoDePagamento(ModeloImutavel):
    """A cobrança que vale a pena consultar, e mais nada. Versão: v1.

    Pode ser repetido, atrasado ou de uma venda que não é nossa. Aviso de estorno também aponta a
    cobrança.
    """

    model_config = _SEM_ENTRADA_NO_ERRO

    cobranca: Annotated[IdExterno, classe(ClasseDeDado.INTERNA)]


@runtime_checkable
class ProvedorDePagamento(Protocol):
    """Operações com efeito no provedor de uma empresa. Versão: v1.

    Só a outbox chama, com a intenção já gravada (ADR-50). Toda operação levanta
    ``EmpresaDivergente``, ``OperacaoRecusada``, ``OperacaoDesconhecida`` ou
    ``ChaveDeOperacaoReutilizada``, sem outro erro.

    Repetir uma chave nunca faz a operação duas vezes: devolve a original como está agora ou, se o
    conector não consegue prová-la, levanta ``OperacaoDesconhecida`` sem enviar.
    """

    def descrever(self) -> CapacidadesDePagamento:
        """Sempre o mesmo valor, sem rede."""
        ...

    def cobrar(self, pedido: PedidoDeCobranca) -> Cobranca:
        """Cria a cobrança e a devolve com o código Pix.

        Sem o e-mail que ``descrever`` diz exigir, levanta ``OperacaoRecusada`` definitiva com o
        código ``EMAIL_DO_PAGADOR_AUSENTE``, antes de qualquer envio.

        E-mail que o provedor prova ter recusado é ``OperacaoRecusada`` definitiva com o código
        ``EMAIL_DO_PAGADOR_INVALIDO``; nenhuma outra recusa leva esse código. A cobrança com o
        e-mail corrigido é outra operação, com chave nova.
        """
        ...

    def cancelar(self, pedido: PedidoDeCancelamento) -> Cobranca:
        """Fecha a cobrança e a devolve como ficou.

        Se o cliente pagou antes, devolve ``paga``: não é erro. Só com ``cancelada`` ou
        ``expirada`` na mão se solta a reserva (ADR-51).
        """
        ...

    def estornar(self, pedido: PedidoDeEstorno) -> Estorno:
        """Pede a devolução. Acima do que resta da cobrança é ``OperacaoRecusada``."""
        ...


@runtime_checkable
class ConsultaDePagamento(Protocol):
    """Leitura no provedor de uma empresa, sem efeito (ADR-88). Versão: v1.

    Leitura que falha ou vem incompleta levanta ``ConsultaIndisponivel``, nunca vira resposta.
    """

    def consultar(self, cobranca: str) -> Cobranca | None:
        """A cobrança pelo id do provedor.

        ``None`` se ela não existe ou não tem chave nossa: a empresa pode vender por fora com a
        mesma conta do provedor.
        """
        ...

    def consultar_por_chave(self, chave: str) -> Cobranca | NaoLocalizado:
        """A cobrança criada com esta chave: o caminho depois de ``OperacaoDesconhecida``.

        Mais de uma com a mesma chave é ``ConsultaIndisponivel`` com o código ``chave_duplicada``.
        Cobrança achada que não se traduz, inclusive em disputa, levanta ``ConsultaIndisponivel``
        com o mesmo código de ``consultar``: ela existe, e ``NaoLocalizado`` conclusivo deixaria
        cobrar de novo.
        """
        ...

    def consultar_estorno(self, cobranca: str, chave: str) -> Estorno | NaoLocalizado:
        """O estorno pedido com esta chave nessa cobrança."""
        ...


@runtime_checkable
class ListagemDeCobrancas(Protocol):
    """Lista do provedor de uma empresa, para a conferência diária. Só leitura. Versão: v1.

    É porta à parte de ``ConsultaDePagamento``: quem foi escrito sem ela segue valendo. Só existe
    com ``CapacidadesDePagamento.lista_cobrancas_por_periodo``.
    """

    def listar(self, periodo: PeriodoDeCobrancas) -> tuple[Cobranca | CobrancaIlegivel, ...]:
        """Todas as nossas cobranças criadas no período, em qualquer estado e sem ordem prometida.

        1. A lista vem inteira ou levanta ``ConsultaIndisponivel``: página que falta, falha no meio
           ou limite atingido (``LISTA_INCOMPLETA``) nunca viram lista mais curta.
        2. Item que não se traduz vem como ``CobrancaIlegivel`` e não derruba os outros. Falha de
           rede não é item ilegível: é a lista incompleta.
        3. Venda sem chave nossa fica de fora: a empresa pode vender por fora com a mesma conta.
           Se não dá para saber se é nossa, vem marcada.
        4. Duas cobranças com a mesma chave vêm as duas.
        5. Tupla vazia afirma o que o provedor mostrou agora, não prova que nada foi cobrado: não
           autoriza cobrar de novo (ADR-123).
        """
        ...


@runtime_checkable
class LeitorDeAvisoDePagamento(Protocol):
    """Porta de entrada do webhook, sem rede nem efeito. Versão: v1."""

    def ler(
        self, cabecalhos: Mapping[str, str], corpo: bytes, consulta: Mapping[str, str]
    ) -> AvisoDePagamento | None:
        """Autentica o aviso e diz qual cobrança consultar; ``None`` se não é sobre cobrança.

        ``consulta`` são os parâmetros da query da URL, já decodificados; vazio se não há. A
        assinatura pode cobrir a query, o corpo ou os dois: o id devolvido sai só do que ela
        cobre, e o resto não muda a resposta.

        Levanta ``AvisoNaoAutenticado`` antes de interpretar o aviso. O estado que ele diz ter é
        ignorado, e nada dele vai a log. A conta vem da rota, nunca do aviso.
        """
        ...
