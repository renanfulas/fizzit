"""Interpretação do corpo de um evento de canal: a mensagem do cliente. Versão: v1.

Decisões: ADR-02 e ADR-55 (ingress durável, mídia capturada depois do commit), ADR-07 (canais por
contrato), ADR-71 (entrada limitada, log sem payload), ADR-85 (observabilidade sem dado pessoal),
ADR-95 (redação só de texto livre), ADR-96 (Chatwoot como transporte do piloto) e ADR-98 (id da
mensagem do provedor é dado pessoal).

O conector de canal implementa ``InterpretadorDeEvento``; o core (``core/entrada``) o recebe pelo
``bootstrap/`` e o chama ao gravar o envelope da conta. O interpretador lê, do corpo já
autenticado e deduplicado, a ``MensagemRecebida`` do cliente, ou ``None`` quando o evento não é
mensagem do cliente (status, por exemplo).

Regras do v1:

- **Pureza.** ``interpretar`` roda dentro da transação curta da conta, depois da deduplicação
  (ADR-89): só CPU sobre o corpo recebido. Sem rede, disco, banco, download, subprocesso, thread
  nem espera (``sleep``, trava, evento). Importe tudo no carregamento do módulo, não na chamada:
  import preguiçoso lê disco na primeira mensagem. Cuidado com os implícitos:
  ``datetime.strptime`` (importa ``_strptime``), ``zoneinfo.ZoneInfo`` (lê a base de fusos),
  ``bytes.decode``/``codecs`` com codificação fora das embutidas (importa ``encodings.<nome>``).
  Carregue-os no import do conector, ou evite-os. O corpo já passou do limite de tamanho da
  entrada: o ``tamanho_maximo`` da entrada no ``bootstrap/`` precisa ser no máximo
  ``TAMANHO_DE_REFERENCIA``, para o tempo-limite valer.
- **Tempo-limite.** Cada chamada termina em até ``TEMPO_LIMITE_DO_INTERPRETADOR`` para corpos de
  até ``TAMANHO_DE_REFERENCIA`` bytes, inclusive corpo hostil (aninhamento profundo, lixo). O
  core não interrompe a chamada; ele mede e alerta acima do teto.
- **Erro único e sem eco.** Corpo que não se lê, ou mensagem fora do formato, levanta só
  ``MensagemInvalida``, com no máximo o nome do campo. Qualquer outra exceção interna (de JSON,
  de Pydantic, ``KeyError``, ``RecursionError``) é relançada como ``MensagemInvalida`` genérica
  **fora** do bloco ``except``, sem ``__cause__`` e sem ``__context__``. ``raise ... from None``
  dentro do ``except`` não basta: esconde a cadeia na impressão, mas o ``__context__`` continua
  apontando para a exceção original, e o ``JSONDecodeError`` guarda o documento inteiro em
  ``doc`` e o ``ValidationError`` do Pydantic guarda o valor de entrada em ``errors()``.
  ``blindar`` faz isso por quem implementa.
- **Ids opacos.** ``conversa`` e ``midias`` são ids do provedor (a conversa e o anexo no Chatwoot,
  ADR-96), nunca telefone, ``wa_id``, e-mail nem URL. No Chatwoot, ``conversa`` é o id da
  conversa, **nunca** ``contact_inbox.source_id``, que numa inbox do WhatsApp é o ``wa_id`` do
  cliente. O core guarda os dois em claro para agrupar o turno e capturar a mídia depois do
  commit. O modelo recusa telefone (com ou sem separador), ``@`` e ``wamid.`` na conversa
  (``IdDaConversa``, ADR-117) e ``://`` na mídia, mas a garantia é do conector, não da barreira.
- **Campos estruturados intactos.** ``conversa``, ``remetente``, ``id_mensagem``, ``midias``,
  ``contato`` e ``opcao_id`` saem exatamente como o provedor os deu, sem passar por
  ``redigir_cartoes`` (ADR-95). O interpretador repassa o ``texto`` como o cliente escreveu.
  A redação ocorre ao gravar o envelope.
- **Log.** ``repr`` e ``str`` de ``MensagemRecebida`` não mostram nenhum campo, e
  ``MensagemInvalida`` não repete o valor recebido. Quem consome mantém corpo, remetente, texto,
  id da mensagem e id da opção fora do log (ADR-85, ADR-98). Do erro, quem consome loga, alerta
  ou grava só o nome do tipo e o ``campo`` revalidado contra a lista fechada
  (``resumo_para_log``), nunca ``str(erro)``, ``repr(erro)``, ``args`` nem o traceback: uma
  implementação fora do contrato pode ter levantado uma subclasse ou outra exceção com o corpo.
"""

from __future__ import annotations

import functools
import json
from collections.abc import Callable
from datetime import timedelta
from typing import Annotated, Any, Final, Protocol, Self, runtime_checkable

from pydantic import (
    AfterValidator,
    ConfigDict,
    Field,
    ModelWrapValidatorHandler,
    ValidationError,
    model_validator,
)

from contracts.canal import IdDaConversa as IdDaConversa  # reexporta: nasceu aqui (ADR-108)
from contracts.classificacao import ClasseDeDado, classe
from contracts.conta import IdExterno, IdOpaco
from contracts.modelo import ModeloImutavel
from contracts.rotas import OrigemAutenticada

TEMPO_LIMITE_DO_INTERPRETADOR: Final = timedelta(milliseconds=100)
"""Teto de uma chamada a ``interpretar`` (corpo de até ``TAMANHO_DE_REFERENCIA``). Versão: v1."""

TAMANHO_DE_REFERENCIA: Final = 256 * 1024
"""Tamanho de corpo, em bytes, para o qual vale o tempo-limite. Versão: v1."""

MAXIMO_ID_DA_CONVERSA: Final = 256
MAXIMO_REMETENTE: Final = 256
MAXIMO_ID_DA_MENSAGEM: Final = 512
MAXIMO_MIDIAS: Final = 32
MAXIMO_ID_DA_MIDIA: Final = 256

CAMPOS_DA_MENSAGEM: Final = (
    "conversa",
    "remetente",
    "id_mensagem",
    "texto",
    "midias",
    "contato",
    "opcao_id",
)
"""Campos de ``MensagemRecebida``, na ordem do construtor. Versão: v1."""

CAMPO_CORPO: Final = "corpo"
"""Nome usado em ``MensagemInvalida`` quando o corpo inteiro não se lê. Versão: v1."""

_CAMPOS_CONHECIDOS: Final = frozenset((*CAMPOS_DA_MENSAGEM, CAMPO_CORPO))

_ESQUEMA_DE_URL = "://"


# ---------------------------------------------------------------------------------------------
# Erro
# ---------------------------------------------------------------------------------------------


class ErroDeInterpretacao(Exception):
    """Base dos erros do contrato de interpretação v1. A mensagem nunca carrega o corpo.

    Não é ``ValueError`` de propósito: dentro de um validador do Pydantic, ``ValueError`` seria
    embrulhado num ``ValidationError``, que guarda o valor recebido.
    """


class MensagemInvalida(ErroDeInterpretacao):
    """O corpo não se lê ou a mensagem está fora do formato. Nada é gravado. Versão: v1.

    Quem consome loga só ``resumo_para_log(erro)``, nunca ``str(erro)``.

    Genérica e sem eco: a mensagem é só ``"<campo> fora do formato"`` (ou ``"evento fora do
    formato"``), e ``campo`` é um dos nomes de ``CAMPOS_DA_MENSAGEM``, ``"corpo"`` ou ``None``.
    Nome fora dessa lista vira ``None``: o construtor não aceita texto livre, para que nem quem
    levanta por engano consiga pôr o corpo na exceção.
    """

    campo: str | None

    def __init__(self, campo: str | None = None) -> None:
        conhecido = campo if type(campo) is str and campo in _CAMPOS_CONHECIDOS else None
        self.campo = conhecido
        super().__init__(
            "evento fora do formato" if conhecido is None else f"{conhecido} fora do formato"
        )

    def __reduce__(self) -> tuple[type[MensagemInvalida], tuple[str | None]]:
        """Pickle pelo ``campo``: a cópia tem o mesmo ``campo`` e a mesma mensagem."""
        return (type(self), (self.campo,))


# ---------------------------------------------------------------------------------------------
# Validação sem eco
# ---------------------------------------------------------------------------------------------


def _codifica_em_utf8(valor: str) -> bool:
    """``False`` se o texto não codifica em UTF-8 (surrogate isolado, por exemplo).

    A ``UnicodeEncodeError`` guarda o texto inteiro (``object``): é descartada aqui, e o
    validador levanta fora do ``except``.
    """
    try:
        valor.encode("utf-8")
    except UnicodeEncodeError:
        return False
    return True


def _em_utf8(valor: str) -> str:
    if not _codifica_em_utf8(valor):
        raise ValueError("fora do formato")
    return valor


def _sem_url(valor: str) -> str:
    if _ESQUEMA_DE_URL in valor:
        raise ValueError("fora do formato")
    return valor


IdDaMidia = Annotated[IdExterno, AfterValidator(_sem_url)]
"""Id opaco da mídia no provedor: ``IdExterno`` sem ``://``. Versão: v1."""

IdDaMensagem = Annotated[
    str, Field(min_length=1, max_length=MAXIMO_ID_DA_MENSAGEM, pattern=r"^[!-~]+$")
]
"""Id da mensagem no canal de origem (WAMID na Meta): ASCII imprimível sem espaço. Versão: v1."""

Remetente = Annotated[
    str, Field(min_length=1, max_length=MAXIMO_REMETENTE), AfterValidator(_em_utf8)
]
"""Id do contato no canal (``wa_id``, telefone): 1 a 256 caracteres em UTF-8. Versão: v1."""

TextoLivre = Annotated[str, AfterValidator(_em_utf8)]
"""Texto livre do cliente, codificável em UTF-8. Versão: v1."""


def _ausente(valor: object) -> bool:
    return valor is None


def _campo_do_erro(erro: ValidationError) -> str | None:
    """Nome do primeiro campo com erro, sem o valor recebido."""
    for detalhe in erro.errors(include_url=False, include_context=False, include_input=False):
        local = detalhe.get("loc", ())
        if local and type(local[0]) is str and local[0] in _CAMPOS_CONHECIDOS:
            return local[0]
    return None


# ---------------------------------------------------------------------------------------------
# Mensagem
# ---------------------------------------------------------------------------------------------


class MensagemRecebida(ModeloImutavel):
    """Mensagem do cliente lida do corpo autenticado pelo conector. Versão: v1.

    - ``conversa``: id da conversa no provedor (a conversa do Chatwoot, ADR-96). O core o guarda
      em claro para agrupar o turno: nunca telefone, ``wa_id``, e-mail nem URL. Telefone, ``@`` e
      ``wamid.`` são recusados (``IdDaConversa``, ADR-117).
    - ``remetente``: id do contato no canal (``wa_id``, telefone). Dado pessoal; o core só o
      guarda cifrado.
    - ``id_mensagem``: id da mensagem no canal de origem (WAMID, que embute o telefone, ADR-98).
      Dado pessoal; nunca em log nem trace; fixture usa ``wamid.`` mais menos de 24 caracteres.
    - ``texto``: texto livre do cliente, como ele escreveu, ou ``None``. Quem grava
      redige com ``redigir_cartoes``.
    - ``midias``: ids opacos das mídias a capturar depois do commit (ADR-55), até 32, nunca URL
      (``://`` é recusado): a URL do provedor expira e pode carregar credencial.
    - ``contato``: id do contato no provedor, usado para responder: vira
      ``IdentidadeNoCanal.id_no_canal`` do ``Envio`` (no Chatwoot, o id do contato, que não é o
      telefone). Dado pessoal. Não substitui ``remetente``, que continua sendo a identidade do
      cliente. ``None``: o conector não informa id próprio para responder, e ``model_dump`` sai
      sem o campo, igual ao de antes. Opcional, compatível com o v1 (ADR-110).
    - ``opcao_id``: id devolvido intacto no campo de seleção de botão ou lista do evento
      autenticado, inclusive o do botão de um template (``BotaoDeTemplate.id``). A
      escolha vem sozinha, com ``texto=None`` e ``midias=()``, e é cifrada no envelope. Texto
      igual a um id de opção continua sendo texto. Campo opcional, omitido na serialização quando
      ausente, compatível com o v1.

    Garantias: imutável, sem campos extras, tipos estritos (``5511`` não vira texto; ``midias``
    é ``tuple``: lista é recusada no construtor, em ``model_validate`` e em dados vindos de
    ``json.loads`` do próprio conector; só ``MensagemRecebida.model_validate_json`` converte a
    lista JSON de ``midias`` em ``tuple``). Construção, ``model_validate``, ``model_validate_json``,
    ``model_copy`` e ``model_construct`` levantam ``MensagemInvalida`` com só o nome do campo,
    sem ``__cause__`` nem ``__context__``: nunca ``ValidationError``, que traria o valor. Dentro
    de outro modelo Pydantic o erro também sai como ``MensagemInvalida``. Os campos estruturados
    não passam por redação. ``repr`` e ``str`` não mostram nenhum campo.
    """

    model_config = ConfigDict(frozen=True, extra="forbid", strict=True, hide_input_in_errors=True)

    conversa: Annotated[IdDaConversa, classe(ClasseDeDado.INTERNA)]
    remetente: Annotated[Remetente, classe(ClasseDeDado.PESSOAL)]
    id_mensagem: Annotated[IdDaMensagem, classe(ClasseDeDado.PESSOAL)]
    texto: Annotated[TextoLivre | None, classe(ClasseDeDado.PESSOAL)]
    midias: Annotated[
        tuple[IdDaMidia, ...], Field(max_length=MAXIMO_MIDIAS), classe(ClasseDeDado.INTERNA)
    ] = ()
    contato: Annotated[
        IdExterno | None, Field(exclude_if=_ausente), classe(ClasseDeDado.PESSOAL)
    ] = None
    opcao_id: Annotated[
        IdOpaco | None, Field(exclude_if=_ausente), classe(ClasseDeDado.PESSOAL)
    ] = None

    @model_validator(mode="after")
    def _opcao_sozinha(self) -> Self:
        if self.opcao_id is not None and (self.texto is not None or self.midias):
            raise MensagemInvalida("opcao_id")
        return self

    @model_validator(mode="wrap")
    @classmethod
    def _sem_eco(cls, dados: Any, validar: ModelWrapValidatorHandler[Self]) -> Self:
        """Troca o ``ValidationError`` (que guarda o valor) por ``MensagemInvalida`` sem eco.

        ``MensagemInvalida`` não é ``ValueError``: o Pydantic a deixa passar como está, sem
        embrulhar de novo. Levantada fora do ``except``, sai sem ``__context__``.
        """
        campo: str | None = None
        try:
            return validar(dados)
        except ValidationError as erro:
            campo = _campo_do_erro(erro)
        raise MensagemInvalida(campo)

    @classmethod
    def model_validate(cls, obj: Any, **opcoes: Any) -> Self:
        """Valida como o construtor. ``strict`` e ``extra`` do chamador são ignorados."""
        opcoes.pop("strict", None)
        opcoes.pop("extra", None)
        return super().model_validate(obj, **opcoes)

    @classmethod
    def model_validate_json(cls, json_data: str | bytes | bytearray, **opcoes: Any) -> Self:
        """Valida JSON como o construtor; só aqui a lista JSON de ``midias`` vira ``tuple``.

        Conector que lê o JSON por conta própria (``json.loads``) passa ``tuple(midias)`` ao
        construtor; lista ali é recusada.

        JSON que não se lê (sintaxe, UTF-8 inválido, aninhamento profundo) dá
        ``MensagemInvalida("corpo")``, sem cadeia: o ``JSONDecodeError`` guardaria o documento.
        """
        dados: Any = None
        lido = False
        try:
            dados = json.loads(json_data)
            lido = True
        except Exception:  # qualquer falha de leitura é o erro do contrato
            pass
        if not lido:
            raise MensagemInvalida(CAMPO_CORPO)
        if isinstance(dados, dict) and type(dados.get("midias")) is list:
            dados = {**dados, "midias": tuple(dados["midias"])}
        return cls.model_validate(dados, **opcoes)

    def __setattr__(self, nome: str, valor: Any) -> None:
        """Imutável. ``TypeError`` sem o valor (o ``frozen`` do Pydantic levantaria um
        ``ValidationError`` com ``input_value``)."""
        raise TypeError("MensagemRecebida é imutável")

    def __delattr__(self, nome: str) -> None:
        """Imutável. ``TypeError`` sem o valor."""
        raise TypeError("MensagemRecebida é imutável")

    def __repr__(self) -> str:
        return "MensagemRecebida(<oculta>)"

    __str__ = __repr__

    def __repr_args__(self) -> list[tuple[str | None, Any]]:
        return []


# ---------------------------------------------------------------------------------------------
# Porta
# ---------------------------------------------------------------------------------------------


@runtime_checkable
class InterpretadorDeEvento(Protocol):
    """Porta do conector que lê a mensagem do cliente no corpo do evento. Versão: v1.

    Implementada pelo conector de canal (no piloto, o do Chatwoot, X0.4) e entregue ao core pelo
    ``bootstrap/``. Valem as regras do módulo: pura, dentro do tempo-limite, erro único sem eco,
    ids opacos e campos estruturados intactos.
    """

    def interpretar(self, origem: OrigemAutenticada, corpo: bytes) -> MensagemRecebida | None:
        """A mensagem do cliente no corpo, ou ``None`` se o evento não é mensagem do cliente.

        Garantias:
        1. Chamado só com corpo autenticado e deduplicado, já dentro do limite de tamanho;
           ``origem`` é a origem autenticada do evento (para quem tem mais de um formato por
           namespace). Não confere assinatura de novo.
        2. Devolve exatamente ``MensagemRecebida`` (não subclasse, não dicionário) ou ``None``.
           ``None`` é evento sem mensagem do cliente (status, mensagem enviada pela própria
           caixa, nota interna): a deduplicação vale e nenhum envelope nasce.
        3. Corpo ilegível ou mensagem fora do formato: ``MensagemInvalida`` e nada mais. A
           exceção não tem ``__cause__``, e nenhuma exceção da cadeia carrega o corpo.
        4. Pura e determinística: o mesmo corpo dá o mesmo resultado; sem rede, disco, thread,
           subprocesso nem espera; até ``TEMPO_LIMITE_DO_INTERPRETADOR`` por chamada.
        5. ``conversa`` e ``midias`` são ids opacos do provedor, nunca telefone nem URL; nenhum
           campo estruturado passa por ``redigir_cartoes``.
        """
        ...


def resumo_para_log(erro: BaseException) -> str:
    """O que quem consome pode logar de um erro do interpretador: ``"<Tipo>:<campo>"``.

    Só o nome da classe (``__name__``) e o ``campo`` se ele for exatamente ``str`` da lista
    fechada; qualquer outra coisa vira ``-``. Não lê ``str``, ``repr`` nem ``args`` do erro e
    nunca levanta: ``campo`` que falha ao ser lido (property de uma subclasse fora do contrato)
    também vira ``-``, sem encadear a exceção.
    """
    campo = _campo_seguro(erro) if isinstance(erro, ErroDeInterpretacao) else None
    return f"{type(erro).__name__}:{'-' if campo is None else campo}"


def _campo_seguro(erro: BaseException) -> str | None:
    """``campo`` do erro se for exatamente ``str`` da lista fechada; ``None`` se não, ou se a
    leitura falhar. A exceção da leitura é descartada aqui, sem chegar a quem chamou."""
    try:
        campo = getattr(erro, "campo", None)
        if type(campo) is str and campo in _CAMPOS_CONHECIDOS:
            return campo
    except Exception:  # leitura de campo de subclasse fora do contrato
        pass
    return None


def blindar[**P](
    funcao: Callable[P, MensagemRecebida | None],
) -> Callable[P, MensagemRecebida | None]:
    """Envolve ``interpretar`` para cumprir o erro único sem eco e o tipo de retorno.

    - ``MensagemInvalida`` levantada dentro sai como uma nova ``MensagemInvalida`` com o mesmo
      ``campo`` (da lista fechada) e sem cadeia.
    - Qualquer outra ``Exception`` (``JSONDecodeError``, ``KeyError``, ``RecursionError``, erro
      do Pydantic) vira ``MensagemInvalida("corpo")``, levantada fora do ``except``: sem
      ``__cause__`` nem ``__context__``.
    - Retorno que não é exatamente ``MensagemRecebida`` nem ``None`` vira ``MensagemInvalida``.
    - ``MemoryError`` não vira ``MensagemInvalida``: é falta de recurso do processo, não corpo
      inválido. Sai um ``MemoryError()`` novo, sem argumentos e sem cadeia, levantado fora do
      ``except`` (o original poderia trazer o corpo nos argumentos ou no ``__context__``).
      ``BaseException`` que não é ``Exception`` (``KeyboardInterrupt``, ``SystemExit``) também.

    Atenção: um **bug do conector** (``KeyError`` por campo que o código esperava, ``TypeError``,
    ``AttributeError``) também vira ``MensagemInvalida("corpo")``, indistinguível de corpo
    malformado de verdade. Quem consome (o core) alerta ``interpretacao`` agregado por origem
    e distingue os dois casos pela taxa: falha isolada é corpo ruim; falha de todos os eventos de
    uma origem, ou logo depois de uma versão nova do conector, é bug e precisa de alerta de
    operação, não só de descarte.

    Não mede tempo nem impede rede ou disco: pureza e tempo-limite são de quem implementa, e o
    kit de contrato (``contracts.fakes.interpretacao``) os confere.
    """

    @functools.wraps(funcao)
    def envolvida(*args: P.args, **kwargs: P.kwargs) -> MensagemRecebida | None:
        campo: str | None = CAMPO_CORPO
        sem_memoria = False
        try:
            resultado = funcao(*args, **kwargs)
        except MensagemInvalida as erro:
            campo = _campo_seguro(erro)
        except MemoryError:
            # Só a marca aqui: relançar o original levaria a cadeia (por exemplo um
            # ``JSONDecodeError`` com o corpo em ``doc``) ou um ``MemoryError(corpo)``.
            sem_memoria = True
        except Exception:  # qualquer erro interno vira o erro único do contrato
            pass
        else:
            if resultado is None or type(resultado) is MensagemRecebida:
                return resultado
            campo = None
        if sem_memoria:
            raise MemoryError()
        raise MensagemInvalida(campo)

    return envolvida
