"""Transporte de canal: capacidades, identidade, conteúdo, envio e recibo. Versão: v1.

Decisões: ADR-07 (canais por contrato) e ADR-32 (status de entrega).

O ``ChannelTransport`` é a porta pela qual o core entrega uma mensagem de saída a um canal
(WhatsApp, API genérica, site, Instagram). O core nunca decide pelo nome do canal: lê as
capacidades que o canal declara (``CapacidadesDoCanal``) e descreve a mensagem pelo conteúdo
(texto, escolha entre opções, mídia, template); o conector desenha no formato do canal.

Regras do v1:

- Capacidade com valor ``None`` não foi verificada (levantamento X0.5) e vale como sem suporte.
  O core não usa capacidade não verificada; o conector a declara quando ela for ensaiada.
- A identidade do contato é escopada ao canal configurado da conta (``CanalRef``); identidades de
  canais diferentes nunca são unidas por este contrato.
- O transporte só entrega. Ordem por destinatário, repetição, associação durável entre chave e
  envio e alternativa em falha crítica são da outbox e do core (ADR-32, ADR-50, ADR-68, ADR-79);
  a divisão da idempotência está em ``ChannelTransport.enviar``.
- A conversa do provedor (``ConversaNoCanal``, ADR-108) é opcional no ``Envio``: quando vem, o
  transporte cria a mensagem nela e em nenhuma outra, e a reconciliação lê nela. Campo novo
  opcional, compatível com o v1.
- A conferência antes do envio (``Envio.ultima_vista``, ADR-110) é opcional e só vale no canal que a
  declara (``CapacidadesDoCanal.confere_antes_de_enviar``); nos outros o envio é recusado, nunca
  feito sem conferir. Campos novos opcionais, compatíveis com o v1.
- Os botões de resposta de um template (``Template.botoes``, ADR-62) são opcionais e só valem no
  canal que declara quantos aceita (``CapacidadesDoCanal.max_botoes_de_template``); nos outros o
  envio é recusado, nunca feito sem os botões. Campos novos opcionais, compatíveis com o v1.
- Recebimento de mensagens e de avisos de status (webhook) não faz parte deste contrato; a leitura
  de conversas é a porta ``LeitorDeConversas`` (``contracts/leitura.py``). O recibo
  só sabe avançar o status de forma monotônica quando o core aplica um aviso já conferido. A
  recusa que chega depois do recibo se lê pela porta ``LeitorDeStatusDeEntrega``
  (``contracts/status_de_entrega.py``, ADR-116).
"""

from __future__ import annotations

import re
from datetime import datetime, timedelta
from enum import StrEnum
from typing import Annotated, Literal, Protocol, Self, runtime_checkable

from pydantic import (
    AfterValidator,
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    field_validator,
    model_validator,
)

from contracts.classificacao import ClasseDeDado, classe
from contracts.conta import IdExterno, IdOpaco, LojaRef, MarcaRef, _Referencia
from contracts.midia import MidiaRef, TipoDeMidia
from contracts.modelo import ModeloImutavel, SemEntradaNoErro

# Quantidade declarada por um canal: 0 é "sem suporte"; ``None`` no campo é "não verificado".
Limite = Annotated[int, Field(strict=True, ge=0)]
# Texto livre de uma mensagem: não vazio. Limites de tamanho são do provedor (ver erros).
TextoDaMensagem = Annotated[str, Field(min_length=1)]


def _sem_segmento_de_caminho(nome: str) -> str:
    if ".." in nome:
        raise ValueError("nome de template não pode ter '..'")
    if "//" in nome or ":/" in nome or nome[0] in "/.":
        raise ValueError("nome de template não pode parecer caminho ou URL absoluta")
    return nome


NomeDeTemplate = Annotated[
    str,
    Field(min_length=1, max_length=512, pattern=r"^[A-Za-z0-9_.:+/-]{1,512}$"),
    AfterValidator(_sem_segmento_de_caminho),
]
"""Nome do template no provedor. Versão: v1.

ASCII de letras, dígitos e ``_ . : + / -``, até 512 caracteres, sem ``..``, sem ``//``, sem ``:/`` e
sem começar por ``/`` ou ``.`` (recusa ``https://x/y`` e ``/x``, que trocariam o host num
``urljoin``). Aceita tudo o que o ``IdOpaco`` aceitava e nomes como ``template+v2`` e
``template/v2`` (issue #24). Recusa marcação, aspas, chaves de variável (``{{1}}``), espaço e
invisível. Mesmo assim, o conector manda o nome no corpo da requisição e não o usa para montar
caminho de URL nem texto exibido.
"""


# ---------------------------------------------------------------------------------------------
# Erros
# ---------------------------------------------------------------------------------------------


class ErroDeCanal(Exception):
    """Base dos erros do ``ChannelTransport`` v1. Nenhum erro carrega dado pessoal na mensagem."""


class CanalDivergente(ErroDeCanal):
    """O destinatário é de outro canal ou de outra conta. Nada foi enviado; não repita."""


class ConteudoNaoSuportado(ErroDeCanal):
    """O conteúdo pede capacidade que o canal não declarou. Nada foi enviado; não repita igual."""

    def __init__(self, motivo: str) -> None:
        super().__init__(motivo)
        self.motivo = motivo


class ForaDaJanela(ErroDeCanal):
    """A política de envio do canal não admite este conteúdo agora. Nada foi enviado."""

    def __init__(self, modo: ModoDeEnvio) -> None:
        super().__init__(f"modo de envio atual: {modo.value}")
        self.modo = modo


class ChaveDeIdempotenciaReutilizada(ErroDeCanal):
    """A chave já foi usada com outro envio neste processo do transporte. Nada foi enviado."""


class RecusadoPeloProvedor(ErroDeCanal):
    """O provedor recusou o envio. Nada foi entregue.

    Só vale quando a resposta prova que o pedido não foi aceito:

    - erro 4xx que o provedor documenta como pedido não processado (validação, autenticação,
      autorização, recurso inexistente);
    - 429 ou 503 só quando o provedor documenta que a requisição não foi admitida.

    Status sem essa prova é ``ResultadoDesconhecido``, inclusive 4xx genérico, 503 genérico,
    outros 5xx, 502 e 504, assim como conexão caída depois de enviar o corpo e resposta ilegível.
    Cada conector registra no próprio README a tabela de status do provedor, com a fonte.

    ``codigo`` é o código do provedor, sem dado pessoal. ``definitivo`` diz se repetir o mesmo
    envio pode dar certo (``False``: 429 ou 503 não admitido) ou não (``True``: validação, como
    número inválido, template recusado ou conteúdo acima do limite; autenticação, autorização e
    recurso inexistente, que pedem ação do operador).
    """

    def __init__(self, codigo: str, *, definitivo: bool) -> None:
        super().__init__(f"recusado pelo provedor: {codigo}")
        self.codigo = codigo
        self.definitivo = definitivo


CODIGO_CONVERSA_INEXISTENTE = "conversa-inexistente"
"""``RecusadoPeloProvedor.codigo`` da conversa que o provedor diz não existir (ADR-108)."""

CODIGO_CONVERSA_DE_OUTRO_CONTATO = "conversa-de-outro-contato"
"""``RecusadoPeloProvedor.codigo`` da conversa de outro contato ou de outra inbox (ADR-108)."""

CODIGO_CONVERSA_MUDOU = "conversa_mudou"
"""``RecusadoPeloProvedor.codigo``, sempre definitivo: a conversa mudou depois de
``Envio.ultima_vista`` e nada foi enviado (``ChannelTransport.enviar``, item 8; ADR-110). Só
minúsculas e ``_``, a forma que a outbox guarda sem trocar."""


class ResultadoDesconhecido(ErroDeCanal):
    """Tempo esgotado ou resposta perdida: a mensagem pode ter saído ou não.

    Inclui todo status sem prova documentada de que o pedido não foi aceito (4xx genérico, 503
    genérico, outros 5xx, 502, 504), tempo-limite total vencido, conexão caída depois de enviar o
    corpo e resposta ilegível. Ver ``RecusadoPeloProvedor``.

    O transporte não promete deduplicar no provedor depois deste erro: repetir com a mesma chave
    pode gerar mensagem duplicada. Por isso quem chama não repete: segura a fila do destinatário
    e reconcilia por leitura (``ReconciliadorDeEnvio``); só volta a enviar com a mesma chave se a
    leitura responder ``nao_efetivado`` (ADR-50, ADR-68, ADR-79). A única exceção é a decisão
    registrada de uma pessoa: item c de ``ChannelTransport.enviar`` (ADR-131).
    """


# ---------------------------------------------------------------------------------------------
# Canal e identidade
# ---------------------------------------------------------------------------------------------


class CanalRef(_Referencia):
    """Referência a um canal configurado da conta (um número, um site, uma integração). Versão: v1.

    Imutável, comparável por valor e conferível por ``TenantContext.conferir``. O id é opaco: não
    contém nome de provedor nem número.
    """

    # A instância aninhada (na identidade, na conversa, na consulta) é validada de novo (ADR-117).
    model_config = ConfigDict(revalidate_instances="always")

    tipo: Annotated[Literal["canal"], classe(ClasseDeDado.PUBLICA)] = "canal"


class IdentidadeNoCanal(SemEntradaNoErro, ModeloImutavel):
    """Identidade de um contato dentro de um canal da conta (ADR-07). Versão: v1.

    ``id_no_canal`` é o identificador que o provedor usa (no WhatsApp pode ser o número), por isso
    é dado pessoal. A mesma pessoa em dois canais tem duas identidades; unir exige verificação
    fora deste contrato.

    Imutável e sem extras (``ModeloImutavel``). O modelo que a recebe pronta (``Envio``) a valida de
    novo: identidade adulterada por ``object.__setattr__`` ou pelo ``model_construct`` cru do
    Pydantic levanta ``ValidationError`` ali, sem repetir o valor (ADR-117).
    """

    model_config = ConfigDict(
        frozen=True, extra="forbid", hide_input_in_errors=True, revalidate_instances="always"
    )

    canal: Annotated[CanalRef, classe(ClasseDeDado.INTERNA)]
    id_no_canal: Annotated[IdExterno, classe(ClasseDeDado.PESSOAL)]


# O id da conversa fica em claro (classe ``interna``), então não pode carregar telefone, e-mail nem
# WAMID (ADR-117). Telefone é procurado sem os separadores com que costuma ser escrito.
_SEPARADORES_DE_TELEFONE = re.compile(r"[-+.()\s]")
_DIGITOS_DE_TELEFONE = re.compile(r"[0-9]{10}")
# UUID canônico ou os mesmos 32 hexadecimais sem hífen, com ao menos uma letra. Sem esta exceção,
# cerca de 8% dos UUIDs sorteados formariam 10 dígitos seguidos e seriam recusados.
_UUID = re.compile(
    r"(?=.*[a-f])(?:[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}|[0-9a-f]{32})", re.IGNORECASE
)


def _sem_dado_pessoal(valor: str) -> str:
    # A mensagem diz qual regra recusou e nunca repete o valor.
    if _UUID.fullmatch(valor):
        return valor
    if "@" in valor:
        raise ValueError("fora do formato: tem arroba")
    if valor.lower().startswith("wamid."):
        raise ValueError("fora do formato: prefixo de id de mensagem (WAMID)")
    if _DIGITOS_DE_TELEFONE.search(_SEPARADORES_DE_TELEFONE.sub("", valor)):
        raise ValueError("fora do formato: 10 ou mais dígitos seguidos")
    return valor


IdDaConversa = Annotated[IdExterno, AfterValidator(_sem_dado_pessoal)]
"""Id da conversa no provedor: ``IdExterno`` sem forma de dado pessoal (ADR-117). Versão: v1.

Recusa:

- ``@`` em qualquer posição (e-mail, id de contato do WhatsApp);
- o prefixo ``wamid.``, em maiúsculas ou minúsculas (o WAMID embute o telefone, ADR-98);
- 10 ou mais dígitos seguidos depois de tirar ``+ - . ( )`` e espaços, em qualquer parte do id.

Aceita sempre o UUID inteiro, canônico (8-4-4-4-12) ou com 32 hexadecimais, desde que tenha ao menos
uma letra. Id numérico de até 9 dígitos passa. Outro id com 10 dígitos seguidos é recusado mesmo que
não seja telefone, inclusive o UUID com prefixo e, de vez em quando, o hexadecimal que não é UUID. O
conector só tem o id do provedor: canal com id assim não se liga sem antes mudar esta regra.

Definido aqui desde a ADR-108 e reexportado por ``contracts.interpretacao``, onde nasceu
(``MensagemRecebida.conversa``); as duas importações dão o mesmo tipo.
"""


class ConversaNoCanal(ModeloImutavel):
    """A conversa do provedor em que um envio é feito e lido, no canal da conta. Versão: v1.

    Decisão: ADR-108 (issue #125). É a mesma conversa que o conector deu em
    ``MensagemRecebida.conversa`` e que o core guarda com o canal (``core/entrada``,
    ``RefConversa``); o ``bootstrap/`` a converte, sem consultar o provedor.

    - ``canal``: o canal configurado da conversa. Quem a usa confere que é o canal do envio ou
      da consulta (``Envio`` e ``ConsultaDeReconciliacao`` recusam conversa de outro canal).
    - ``id``: id opaco da conversa no provedor (no Chatwoot, o id da conversa na conta da
      instalação). **Nunca** telefone, ``wa_id``, e-mail, ``contact_inbox.source_id`` (no WhatsApp
      é o ``wa_id``) nem id de mensagem (WAMID, ADR-98). ``IdDaConversa`` recusa essas formas,
      mas a garantia é de quem monta, não da barreira.

    Classe ``interna`` (ADR-37): não identifica pessoa sozinha. Pode ir a log e trace só como
    atributo estruturado, nunca em texto livre; prefira o id da operação ou da conversa do core.
    Imutável, sem extras, comparável por valor; o ``ValidationError`` não repete o valor. Quem a
    recebe pronta (``Envio``, consultas de reconciliação e de status) a valida de novo (ADR-117).
    """

    model_config = ConfigDict(
        frozen=True, extra="forbid", hide_input_in_errors=True, revalidate_instances="always"
    )

    canal: Annotated[CanalRef, classe(ClasseDeDado.INTERNA)]
    id: Annotated[IdDaConversa, classe(ClasseDeDado.INTERNA)]


class TipoDeIdentidade(StrEnum):
    """Que tipo de identificador o canal usa para o contato. Versão: v1."""

    TELEFONE = "telefone"
    ID_ESCOPADO = "id_escopado"
    CONTA_AUTENTICADA = "conta_autenticada"


# ---------------------------------------------------------------------------------------------
# Status de entrega e recibo
# ---------------------------------------------------------------------------------------------


class DeliveryStatus(StrEnum):
    """Status de entrega de uma mensagem de saída (ADR-32). Versão: v1.

    ``enviada``: o provedor aceitou e devolveu um id. ``entregue`` e ``lida`` vêm de aviso do
    provedor. ``falhou`` é terminal.
    """

    ENVIADA = "enviada"
    ENTREGUE = "entregue"
    LIDA = "lida"
    FALHOU = "falhou"


_ORDEM_DO_STATUS = {DeliveryStatus.ENVIADA: 1, DeliveryStatus.ENTREGUE: 2, DeliveryStatus.LIDA: 3}


class Recibo(BaseModel):
    """Recibo de uma mensagem aceita pelo provedor. Versão: v1.

    Garantias:
    - Não contém destinatário nem conteúdo: pode ir para log e trace.
    - ``codigo_erro`` só existe com status ``falhou``.
    - ``atualizado_em`` tem fuso; o transporte grava em UTC.
    - Imutável; ``avancar`` devolve outro recibo.
    """

    model_config = ConfigDict(frozen=True, extra="forbid", hide_input_in_errors=True)

    chave_idempotencia: Annotated[IdOpaco, classe(ClasseDeDado.INTERNA)]
    canal: Annotated[CanalRef, classe(ClasseDeDado.INTERNA)]
    id_externo: Annotated[IdExterno, classe(ClasseDeDado.INTERNA)]
    status: Annotated[DeliveryStatus, classe(ClasseDeDado.INTERNA)]
    atualizado_em: Annotated[AwareDatetime, classe(ClasseDeDado.INTERNA)]
    codigo_erro: Annotated[IdExterno | None, classe(ClasseDeDado.INTERNA)] = None

    @model_validator(mode="after")
    def _erro_so_com_falha(self) -> Self:
        if self.codigo_erro is not None and self.status is not DeliveryStatus.FALHOU:
            raise ValueError("codigo_erro só existe com status falhou")
        return self

    def avancar(
        self, status: DeliveryStatus, em: datetime, codigo_erro: str | None = None
    ) -> Recibo:
        """Aplica um status já conferido, sem regredir.

        Ordem: ``enviada`` < ``entregue`` < ``lida``. Status igual ou anterior ao atual (aviso
        repetido ou fora de ordem) devolve o próprio recibo. ``falhou`` só vale a partir de
        ``enviada``; depois de ``falhou`` nada muda. ``atualizado_em`` nunca volta no tempo.
        Levanta ``ValidationError`` se ``em`` não tem fuso ou se ``codigo_erro`` vem sem falha.
        """
        if self.status is DeliveryStatus.FALHOU:
            return self
        if status is DeliveryStatus.FALHOU:
            if self.status is not DeliveryStatus.ENVIADA:
                return self
        elif _ORDEM_DO_STATUS[status] <= _ORDEM_DO_STATUS[self.status]:
            return self
        dados = self.model_dump()
        novo = Recibo.model_validate(
            dados | {"status": status, "atualizado_em": em, "codigo_erro": codigo_erro}
        )
        if novo.atualizado_em < self.atualizado_em:
            novo = Recibo.model_validate(dados | {"status": status, "codigo_erro": codigo_erro})
        return novo


# ---------------------------------------------------------------------------------------------
# Conteúdo
# ---------------------------------------------------------------------------------------------


class _Conteudo(SemEntradaNoErro):
    model_config = ConfigDict(frozen=True, extra="forbid", hide_input_in_errors=True)


class Texto(_Conteudo):
    """Mensagem de texto livre, montada pelo servidor. Versão: v1."""

    tipo: Annotated[Literal["texto"], classe(ClasseDeDado.PUBLICA)] = "texto"
    corpo: Annotated[TextoDaMensagem, classe(ClasseDeDado.PESSOAL)]


class Opcao(SemEntradaNoErro):
    """Uma opção de escolha. ``id`` volta ao core quando o contato escolhe. Versão: v1.

    O ``id`` é opaco para o conector (por exemplo ``confirmar:<rascunho>:<revisão>``) e deve
    voltar intacto; o conector não o mostra ao contato.
    """

    model_config = ConfigDict(frozen=True, extra="forbid", hide_input_in_errors=True)

    id: Annotated[IdOpaco, classe(ClasseDeDado.INTERNA)]
    rotulo: Annotated[TextoDaMensagem, classe(ClasseDeDado.PESSOAL)]
    descricao: Annotated[TextoDaMensagem | None, classe(ClasseDeDado.PESSOAL)] = None


class Escolha(_Conteudo):
    """Pergunta com opções. O conector desenha como botões ou lista, conforme o canal. Versão: v1.

    Garantias: pelo menos uma opção, ids de opção únicos. Se o número de opções passa do limite
    declarado pelo canal, o envio é recusado com ``ConteudoNaoSuportado`` (nada de degradar para
    texto em silêncio).
    """

    tipo: Annotated[Literal["escolha"], classe(ClasseDeDado.PUBLICA)] = "escolha"
    corpo: Annotated[TextoDaMensagem, classe(ClasseDeDado.PESSOAL)]
    opcoes: Annotated[tuple[Opcao, ...], Field(min_length=1), classe(ClasseDeDado.PESSOAL)]

    @model_validator(mode="after")
    def _ids_unicos(self) -> Self:
        ids = [opcao.id for opcao in self.opcoes]
        if len(ids) != len(set(ids)):
            raise ValueError("ids de opção repetidos")
        return self


class MidiaAnexa(_Conteudo):
    """Mensagem com uma mídia guardada pela conta e legenda opcional. Versão: v1."""

    tipo: Annotated[Literal["midia"], classe(ClasseDeDado.PUBLICA)] = "midia"
    midia: Annotated[MidiaRef, classe(ClasseDeDado.INTERNA)]
    legenda: Annotated[TextoDaMensagem | None, classe(ClasseDeDado.PESSOAL)] = None


class BotaoDeTemplate(SemEntradaNoErro, ModeloImutavel):
    """O que um botão de resposta do template devolve quando o contato toca. Versão: v1.

    ``id`` é opaco para o conector, vai no envio como o valor de retorno do botão e volta intacto
    em ``MensagemRecebida.opcao_id``. Ele não autoriza nada: no canal da equipe é a referência
    assinada do comando (ADR-91), conferida com a identidade, o crachá e o escopo atuais. Por isso
    não aparece no ``repr``. Sem rótulo: ele é fixo no template aprovado no provedor.

    Cópia, construção e instância recebida pronta são validadas de novo (``ModeloImutavel``,
    ADR-117): id fora do formato não chega a um envio registrado que a tentativa não lê.
    """

    model_config = ConfigDict(
        frozen=True, extra="forbid", hide_input_in_errors=True, revalidate_instances="always"
    )

    id: Annotated[IdOpaco, Field(repr=False), classe(ClasseDeDado.INTERNA)]


def _sem_botoes(valor: object) -> bool:
    return not valor


class Template(_Conteudo, ModeloImutavel):
    """Mensagem por template aprovado no provedor, com parâmetros posicionais. Versão: v1.

    ``botoes`` tem um item por botão de resposta do template aprovado, na mesma ordem, com ids
    únicos. Opcional e compatível com o v1 (ADR-62): vazio, sai da serialização, e a carga da
    outbox e a impressão do envio ficam iguais às de antes. Mais botões que o canal declara é
    ``ConteudoNaoSuportado``.

    O contrato não confere o template aprovado: template inexistente ou não aprovado volta como
    ``RecusadoPeloProvedor`` definitivo. Nem o contrato nem, necessariamente, o provedor detectam
    botão a menos ou fora de ordem: quem monta confere a quantidade e a ordem contra a definição
    do template antes de registrar o envio.

    ``parametros`` e ``botoes`` se ligam ao template pela posição: só ``list`` ou ``tuple``.
    Conjunto ou outro iterável é recusado, porque a ordem dele pode mudar entre processos. Cópia,
    construção e instância recebida pronta são validadas de novo (ADR-117).
    """

    model_config = ConfigDict(
        frozen=True, extra="forbid", hide_input_in_errors=True, revalidate_instances="always"
    )

    tipo: Annotated[Literal["template"], classe(ClasseDeDado.PUBLICA)] = "template"
    nome: Annotated[NomeDeTemplate, classe(ClasseDeDado.INTERNA)]
    idioma: Annotated[str, Field(pattern=r"^[a-z]{2,3}(_[A-Z]{2})?$"), classe(ClasseDeDado.PUBLICA)]
    parametros: Annotated[tuple[TextoDaMensagem, ...], classe(ClasseDeDado.PESSOAL)] = ()
    botoes: Annotated[
        tuple[BotaoDeTemplate, ...], Field(exclude_if=_sem_botoes), classe(ClasseDeDado.INTERNA)
    ] = ()

    @field_validator("parametros", "botoes", mode="before")
    @classmethod
    def _com_ordem(cls, valor: object) -> object:
        if not isinstance(valor, (list, tuple)):
            raise ValueError("a ordem importa: use lista ou tupla")
        return valor

    @model_validator(mode="after")
    def _ids_unicos(self) -> Self:
        ids = [botao.id for botao in self.botoes]
        if len(ids) != len(set(ids)):
            raise ValueError("ids de botão repetidos")
        return self


Conteudo = Annotated[Texto | Escolha | MidiaAnexa | Template, Field(discriminator="tipo")]
"""Conteúdo de uma mensagem, distinguido pelo campo ``tipo``. Versão: v1."""


# ---------------------------------------------------------------------------------------------
# Capacidades e política de envio
# ---------------------------------------------------------------------------------------------


class ModoDeEnvio(StrEnum):
    """O que o canal admite numa situação de envio. Versão: v1."""

    LIVRE = "livre"
    SO_TEMPLATE = "so_template"
    NAO_ENVIA = "nao_envia"


def _exigir_fuso(valor: datetime, nome: str) -> None:
    if valor.tzinfo is None or valor.utcoffset() is None:
        raise ValueError(f"{nome} precisa de fuso")


class PoliticaDeEnvio(BaseModel):
    """Política de envio do canal: janela de atendimento, fora dela e envio proativo. Versão: v1.

    - ``janela_segundos``: duração da janela aberta pela última mensagem do contato. Dentro dela o
      envio é livre. ``None``: canal sem janela declarada ou não verificada; vale só
      ``fora_da_janela``.
    - ``fora_da_janela``: o que vale depois que a janela fechou.
    - ``envio_proativo``: o que vale quando o contato nunca escreveu.
    - ``None`` em qualquer modo: não verificado, tratado como ``nao_envia``.
    Canal sem janela que envia sempre declara ``fora_da_janela`` e ``envio_proativo`` como
    ``livre``.
    """

    model_config = ConfigDict(frozen=True, extra="forbid", hide_input_in_errors=True)

    janela_segundos: Annotated[
        Annotated[int, Field(strict=True, gt=0)] | None, classe(ClasseDeDado.INTERNA)
    ] = None
    fora_da_janela: Annotated[ModoDeEnvio | None, classe(ClasseDeDado.INTERNA)] = None
    envio_proativo: Annotated[ModoDeEnvio | None, classe(ClasseDeDado.INTERNA)] = None

    def modo(self, ultima_entrada_em: datetime | None, agora: datetime) -> ModoDeEnvio:
        """Modo de envio para um contato cuja última mensagem chegou em ``ultima_entrada_em``.

        ``None`` em ``ultima_entrada_em`` é envio proativo. A janela vale enquanto
        ``agora - ultima_entrada_em`` for menor que ``janela_segundos`` (no limite exato, já está
        fechada). Última entrada no futuro (relógios divergentes) conta como janela
        fechada: evento adiantado não mantém texto livre liberado.
        Levanta ``ValueError`` se alguma data não tem fuso.
        """
        _exigir_fuso(agora, "agora")
        if ultima_entrada_em is None:
            return self.envio_proativo or ModoDeEnvio.NAO_ENVIA
        _exigir_fuso(ultima_entrada_em, "ultima_entrada_em")
        if self.janela_segundos is not None:
            decorrido = agora - ultima_entrada_em
            if timedelta(0) <= decorrido < timedelta(seconds=self.janela_segundos):
                return ModoDeEnvio.LIVRE
        return self.fora_da_janela or ModoDeEnvio.NAO_ENVIA


class CapacidadesDoCanal(BaseModel):
    """O que o canal declara suportar, nas colunas do levantamento X0.5. Versão: v1.

    ``None`` em qualquer campo: não verificado, tratado como sem suporte. ``0`` ou conjunto vazio:
    verificado e sem suporte. O core lê estes campos; nunca o nome do canal (ADR-07).

    - ``max_botoes``: opções desenhadas como botões de resposta.
    - ``max_opcoes_lista``: opções desenhadas como lista.
    - ``tipos_de_midia``: tipos que o canal anexa.
    - ``templates``: envia template aprovado no provedor.
    - ``max_botoes_de_template``: botões de resposta que um ``Template`` pode levar, cada um com o
      seu ``id``. Não é ``max_botoes``, que é da ``Escolha``. Sem ela, template com botões é
      recusado; só vale com ``templates``.
    - ``status_informados``: status que o canal informa depois de ``enviada``, por aviso ou pela
      porta ``LeitorDeStatusDeEntrega``.
    - ``identidade``: tipo de identificador do contato.
    - ``politica``: janela, fora da janela e envio proativo.
    - ``confere_antes_de_enviar``: cumpre ``Envio.ultima_vista`` (``ChannelTransport.enviar``,
      item 8). Sem ela, envio com ``ultima_vista`` é recusado.
    """

    model_config = ConfigDict(frozen=True, extra="forbid", hide_input_in_errors=True)

    identidade: Annotated[TipoDeIdentidade, classe(ClasseDeDado.INTERNA)]
    politica: Annotated[PoliticaDeEnvio, classe(ClasseDeDado.INTERNA)] = PoliticaDeEnvio()
    max_botoes: Annotated[Limite | None, classe(ClasseDeDado.INTERNA)] = None
    max_opcoes_lista: Annotated[Limite | None, classe(ClasseDeDado.INTERNA)] = None
    tipos_de_midia: Annotated[frozenset[TipoDeMidia] | None, classe(ClasseDeDado.INTERNA)] = None
    templates: Annotated[bool | None, classe(ClasseDeDado.INTERNA)] = None
    status_informados: Annotated[frozenset[DeliveryStatus] | None, classe(ClasseDeDado.INTERNA)] = (
        None
    )
    confere_antes_de_enviar: Annotated[bool | None, classe(ClasseDeDado.INTERNA)] = None
    max_botoes_de_template: Annotated[Limite | None, classe(ClasseDeDado.INTERNA)] = None

    @property
    def max_opcoes(self) -> int:
        """Maior número de opções que uma ``Escolha`` pode ter neste canal (0: nenhuma)."""
        return max(self.max_botoes or 0, self.max_opcoes_lista or 0)

    def conferir_conteudo(self, conteudo: Texto | Escolha | MidiaAnexa | Template) -> None:
        """Levanta ``ConteudoNaoSuportado`` se o conteúdo pede capacidade não declarada.

        Texto é sempre suportado. Não olha a janela; para isso use ``conferir_envio``.
        """
        if isinstance(conteudo, Escolha) and len(conteudo.opcoes) > self.max_opcoes:
            raise ConteudoNaoSuportado(
                f"escolha com {len(conteudo.opcoes)} opções; o canal aceita {self.max_opcoes}"
            )
        if isinstance(conteudo, MidiaAnexa) and conteudo.midia.tipo_de_midia not in (
            self.tipos_de_midia or frozenset()
        ):
            raise ConteudoNaoSuportado(f"mídia {conteudo.midia.tipo_de_midia.value} não suportada")
        if isinstance(conteudo, Template):
            if not self.templates:
                raise ConteudoNaoSuportado("canal sem template declarado")
            limite = self.max_botoes_de_template or 0
            if len(conteudo.botoes) > limite:
                raise ConteudoNaoSuportado(
                    f"template com {len(conteudo.botoes)} botões; o canal aceita {limite}"
                )

    def conferir_envio(self, envio: Envio, agora: datetime) -> None:
        """Confere conteúdo, suporte a ``ultima_vista`` e política, nesta ordem, sem efeito.

        Levanta ``ConteudoNaoSuportado`` (inclusive para ``ultima_vista`` em canal que não declara
        ``confere_antes_de_enviar``) ou ``ForaDaJanela`` (``so_template`` admite só ``Template``;
        ``nao_envia`` não admite nada) e ``ValueError`` se ``agora`` não tem fuso. Não olha a
        conversa: a conferência do item 8 é do transporte.
        """
        self.conferir_conteudo(envio.conteudo)
        if envio.ultima_vista is not None and not self.confere_antes_de_enviar:
            raise ConteudoNaoSuportado("canal sem conferência antes do envio declarada")
        modo = self.politica.modo(envio.ultima_entrada_em, agora)
        if modo is ModoDeEnvio.LIVRE:
            return
        if modo is ModoDeEnvio.SO_TEMPLATE and isinstance(envio.conteudo, Template):
            return
        raise ForaDaJanela(modo)


class DescricaoDoCanal(BaseModel):
    """O canal configurado, de quem ele é e o que declara suportar. Versão: v1.

    ``dono`` é a marca ou a loja cujo número ou integração o canal usa (ADR-19, ADR-72), na mesma
    conta do canal; conta diferente levanta ``ValidationError``.
    """

    model_config = ConfigDict(frozen=True, extra="forbid", hide_input_in_errors=True)

    canal: Annotated[CanalRef, classe(ClasseDeDado.INTERNA)]
    dono: Annotated[MarcaRef | LojaRef, Field(discriminator="tipo"), classe(ClasseDeDado.INTERNA)]
    capacidades: Annotated[CapacidadesDoCanal, classe(ClasseDeDado.INTERNA)]

    @model_validator(mode="after")
    def _mesma_conta(self) -> Self:
        if self.dono.tenant_id != self.canal.tenant_id:
            raise ValueError("dono do canal pertence a outra conta")
        return self


# ---------------------------------------------------------------------------------------------
# Envio e porta
# ---------------------------------------------------------------------------------------------


class Envio(SemEntradaNoErro, ModeloImutavel):
    """Pedido de envio de uma mensagem a um contato num canal. Versão: v1.

    - ``chave_idempotencia``: vem da outbox e fica associada a este envio para sempre; nunca é
      reusada para outro destinatário nem outro conteúdo. É a outbox que guarda essa associação de
      forma durável (ADR-50, ADR-68). O transporte só confere a chave dentro do próprio processo e
      deriva dela, sem dado pessoal, o marcador que põe na mensagem para a reconciliação
      (``ReconciliadorDeEnvio``, ``contracts/reconciliacao.py``). Ver ``ChannelTransport.enviar``.
    - ``ultima_entrada_em``: quando chegou a última mensagem do contato neste canal, com fuso;
      ``None`` se ele nunca escreveu. O transporte usa para aplicar a política de envio.
    - ``conversa``: a conversa do provedor em que a mensagem é criada (ADR-108), a mesma que o
      conector deu na entrada (``MensagemRecebida.conversa``). Opcional e compatível com o v1:
      ``None`` deixa o transporte como era, mas então a reconciliação de um provedor que só lê
      mensagens por conversa (o Chatwoot) responde ``indeterminado``. Conversa de outro canal
      que o do destinatário levanta ``ValidationError``.
    - ``ultima_vista``: id (``MensagemLida.id``, ``contracts/leitura.py``) da última mensagem da
      conversa que quem decidiu a resposta viu (ADR-110). Com ela, o transporte só envia se a
      conversa não mudou depois (``ChannelTransport.enviar``, item 8). É a última **vista**, de
      qualquer autor, não a última respondida. ``None``: envia sem conferir. Só vale com
      ``conversa`` (senão ``ValidationError``) e em canal que declara
      ``confere_antes_de_enviar``. Dado pessoal (ADR-98); não aparece no ``repr``.

    O que quem chama garante ao montar o ``Envio`` (a outbox, ligada pelo ``bootstrap/``):

    - O ``Envio`` inteiro (destinatário com o canal, conteúdo, ``ultima_entrada_em``,
      ``conversa`` e ``ultima_vista``) é fixado no registro da operação; cada tentativa o
      reconstrói só a partir da carga registrada e da chave, nunca de estado atual (assim a
      repetição é o mesmo envio, na mesma conversa).
    - A ``ConsultaDeReconciliacao`` de um envio usa o mesmo canal, o mesmo destinatário e a mesma
      ``conversa`` do envio original (``None`` se o envio não tinha), com a mesma chave.
    - Template enviado porque a janela fechou depois do registro é operação nova, com chave nova;
      nunca a mesma chave com outro conteúdo. Ele leva a mesma ``ultima_vista`` do texto que
      substitui: sem ela, sairia por cima de um humano que já respondeu.
    - Em canal que confere, envio sem ``ultima_vista`` é só o de efeito não conversacional
      (aviso transacional, ADR-58).

    Imutável e sem extras (``ModeloImutavel``): ``model_copy(update=...)`` e ``model_construct``
    validam como o construtor, inclusive a conversa do mesmo canal. O ``ValidationError`` não
    repete o valor recebido, nem em ``errors()`` (``SemEntradaNoErro``), porque o envio tem
    dado pessoal.
    """

    model_config = ConfigDict(frozen=True, extra="forbid", hide_input_in_errors=True)

    destinatario: Annotated[IdentidadeNoCanal, classe(ClasseDeDado.PESSOAL)]
    conteudo: Annotated[Conteudo, classe(ClasseDeDado.PESSOAL)]
    chave_idempotencia: Annotated[IdOpaco, classe(ClasseDeDado.INTERNA)]
    ultima_entrada_em: Annotated[AwareDatetime | None, classe(ClasseDeDado.INTERNA)] = None
    conversa: Annotated[ConversaNoCanal | None, classe(ClasseDeDado.INTERNA)] = None
    ultima_vista: Annotated[IdExterno | None, Field(repr=False), classe(ClasseDeDado.PESSOAL)] = (
        None
    )

    @model_validator(mode="after")
    def _conversa_do_canal(self) -> Self:
        if self.conversa is not None and self.conversa.canal != self.destinatario.canal:
            raise ValueError("conversa de outro canal")
        if self.ultima_vista is not None and self.conversa is None:
            raise ValueError("ultima_vista exige a conversa")
        return self


@runtime_checkable
class ChannelTransport(Protocol):
    """Porta de saída de um canal configurado. Versão: v1.

    Implementada por cada conector de canal; o bootstrap liga uma instância por canal da conta.
    Síncrona e sem transação de banco aberta (ADR-89): quem chama é a outbox.
    """

    def descrever(self) -> DescricaoDoCanal:
        """Canal, dono e capacidades declaradas. Sem efeito; o mesmo valor a cada chamada."""
        ...

    def enviar(self, envio: Envio) -> Recibo:
        """Entrega a mensagem ao provedor e devolve o recibo com status ``enviada``.

        A idempotência se divide entre quem chama e o transporte.

        O que quem chama garante (a outbox do core, ADR-50, ADR-68, ADR-79):
        a. A chave fica associada a um único envio para sempre; nunca é reusada para outro.
        b. A mesma chave só volta ao ``enviar`` com o mesmo envio, e só depois de
           ``RecusadoPeloProvedor`` não definitivo ou de uma leitura do ``ReconciliadorDeEnvio``
           que responda ``nao_efetivado`` (nada saiu). Única exceção: a do item c.
        c. Depois de ``ResultadoDesconhecido``, quem chama reconcilia por leitura e, sozinho,
           não repete sem ``nao_efetivado``. Única exceção (ADR-131): a leitura não resolveu
           até o prazo, ou um restore pôs o envio em dúvida, e uma pessoa decidiu reenviar, com
           a decisão registrada e aceitando que a mensagem pode se repetir. Vai o mesmo envio,
           com a mesma chave.
        d. A durabilidade da associação entre chave e envio, entre reinícios, é de quem chama.
        e. Tradução dos erros para a outbox: ``RecusadoPeloProvedor`` vira recusa com o mesmo
           ``definitivo``; ``CanalDivergente``, ``ConteudoNaoSuportado``, ``ForaDaJanela`` e
           ``ChaveDeIdempotenciaReutilizada`` viram recusa definitiva; ``ResultadoDesconhecido``
           e qualquer outra exceção, inclusive ``ErroDeCanal`` fora desta lista, viram resultado
           desconhecido.
        f. O prazo da tentativa em voo (``em_voo``) é maior que o tempo-limite total do item 6
           mais a margem de relógio.
        g. ``RecusadoPeloProvedor`` com ``CODIGO_CONVERSA_MUDOU`` encerra a operação sem envio.
           Quem chama relê a conversa e decide de novo; se houver outra resposta, é operação
           nova, com chave nova, nunca a mesma chave com outra ``ultima_vista``.

        O que o transporte garante, na ordem em que confere:
        1. Destinatário de outro canal ou conta: ``CanalDivergente``.
        2. Dentro do mesmo processo, chave já usada com o mesmo envio e recibo devolvido: devolve
           o mesmo recibo (com o status mais recente conhecido), sem enviar de novo. Chave usada
           com envio diferente: ``ChaveDeIdempotenciaReutilizada``, e nada sai.
        3. Conteúdo fora das capacidades: ``ConteudoNaoSuportado``. Política de envio que não
           admite o conteúdo agora: ``ForaDaJanela``. Nos dois casos nada sai. Os botões do
           template saem todos, na ordem e com o ``id`` intacto, ou nada sai: nunca se envia o
           template descartando botões.
        4. ``RecusadoPeloProvedor`` só quando a resposta prova que o pedido não foi aceito: 4xx
           que o provedor documenta como pedido não processado (validação, autenticação,
           autorização, recurso inexistente) e 429 ou 503 que o provedor documenta como não
           admitidos, com ``definitivo`` conforme o caso. Todo status sem essa prova (inclusive
           4xx genérico e 503 genérico), 5xx, 502, 504, conexão caída depois de enviar o corpo e
           resposta ilegível são ``ResultadoDesconhecido``; a tabela de status do provedor, com
           a fonte, fica no README do conector. Nos dois casos a chave não fica memorizada.
           Depois de ``RecusadoPeloProvedor``, uma nova chamada com a mesma chave e o mesmo envio
           é tentada normalmente, sem recusa e sem devolver nada sem tentar. Depois de
           ``ResultadoDesconhecido``, a nova chamada só acontece quando quem chama provou
           ``nao_efetivado`` por leitura ou quando uma pessoa decidiu reenviar (item c). O
           transporte não sabe qual dos dois foi e a trata do mesmo jeito, sem recusa.
           Casos de contrato: a recusa em ``CASO_DEPOIS_DA_RECUSA``
           (``contracts/fakes/canal.py``); a repetição depois do desconhecido, que lê antes de
           repetir, em ``CASO_REENVIO_DEPOIS_DE_NAO_EFETIVADO``
           (``contracts/fakes/reconciliacao.py``), para quem oferece as duas portas. Nenhum
           retry interno, inclusive da biblioteca HTTP, e nenhum redirecionamento de POST
           seguido.
        5. Se o conector oferece o ``ReconciliadorDeEnvio`` do mesmo canal, a mensagem leva o
           marcador que a leitura usa para achá-la no provedor. O marcador é derivado só de
           ``chave_idempotencia``, injetivo por chave dentro do canal, sem truncar e não só de
           dígitos (ADR-100); nunca telefone, ``wa_id``, texto nem hash do texto, e fica fora do
           texto que o cliente vê. Se o provedor sobrescreve o campo do marcador (por exemplo,
           troca o ``source_id`` pelo id da Meta), a leitura responde ``indeterminado``, e o valor
           lido é dado pessoal (ADR-98): nunca vai a log, trace nem ``id_externo``.
        6. Cada chamada termina dentro de um tempo-limite total configurado (conexão, envio e
           leitura somados); vencido o limite, ``ResultadoDesconhecido``.
        7. Com ``envio.conversa``, a mensagem é criada nessa conversa e em nenhuma outra (sem
           abrir conversa nova nem escolher outra do contato), para que a reconciliação a ache
           lendo só ela (ADR-108). Antes do POST, e sem nada sair:
           a. ``conversa.canal`` diferente do canal do transporte: ``CanalDivergente`` (junto
              do item 1).
           b. ``RecusadoPeloProvedor`` com ``definitivo=True`` e um de dois códigos:
              ``CODIGO_CONVERSA_INEXISTENTE`` quando o provedor diz que a conversa não existe
              (por exemplo, apagada pela equipe; benigno), e
              ``CODIGO_CONVERSA_DE_OUTRO_CONTATO`` quando ela existe mas não é do contato
              ``destinatario.id_no_canal`` ou não é da inbox deste canal (erro de montagem e
              risco à LGPD: quem chama alerta à parte). No Chatwoot o POST na conversa ignora o
              contato: sem essa conferência, uma conversa trocada mandaria dado pessoal ao
              cliente errado. A conferência usa só a credencial da conta do canal (ADR-45):
              conversa invisível a ela é ``CODIGO_CONVERSA_INEXISTENTE``, e
              ``CODIGO_CONVERSA_DE_OUTRO_CONTATO`` vale só para conversa visível a essa conta,
              de outro contato ou de outra inbox (o código não revela conversa de outra conta).
           c. Falha ao fazer essa conferência (tempo esgotado, erro do provedor):
              ``RecusadoPeloProvedor`` com ``definitivo=False``, porque nada foi enviado.
           Cache da conferência, só dentro do processo e por canal: a resposta negativa pode
           ficar; a positiva (a conversa é do contato e da inbox) só com prazo curto, de
           minutos. O cache se esvazia quando o conector reinicia e depois de um restore do
           Chatwoot, porque o id de uma conversa pode voltar a valer para outro contato.
           A conversa entra na impressão do envio: a mesma chave com outra conversa, ou sem
           conversa, é ``ChaveDeIdempotenciaReutilizada``.
        8. Com ``envio.ultima_vista`` (ADR-110), seja texto ou template, depois dos itens 1 a 3
           e 7, antes do POST e sem nada sair, o transporte olha as mensagens posteriores a ela
           na conversa. "Posterior" é pela ordem em que o provedor registrou as mensagens, a de
           ``LeitorDeConversas.ler_mensagens``, nunca pela hora em que foram escritas:
           a. Alguma é de cliente ou de humano, ou a conversa não tem mais a mensagem
              ``ultima_vista``: ``RecusadoPeloProvedor`` com ``CODIGO_CONVERSA_MUDOU`` e
              ``definitivo=True``. Olhar só a mais nova não basta: uma saudação automática
              depois da mensagem do cliente a esconderia.
           b. Só há mensagem automática ou do próprio bot (``AutorDaMensagem``), ou nenhuma: envia.
           c. Falha ao conferir (tempo esgotado, erro do provedor, página truncada):
              ``RecusadoPeloProvedor`` com ``definitivo=False``, nunca "não mudou".
              ``FalhaDeLeitura`` não sai de ``enviar``: quem chama a tomaria por resultado
              desconhecido, e aqui nada foi enviado.
           Sem cache, nem por chave: cada tentativa confere de novo, o mais perto possível do
           POST, porque um humano pode ter respondido depois de uma recusa transitória. A chave
           já concluída devolve o recibo sem conferir (item 2). ``ultima_vista`` entra na
           impressão do envio, como a conversa. Canal que não declara
           ``confere_antes_de_enviar`` recusa com ``ConteudoNaoSuportado`` (item 3).
           Limites aceitos: mensagem que chega entre a conferência e o POST não é vista
           (ADR-110), nem a que fica visível atrás da ``ultima_vista`` (chegou atrasada ao
           provedor); a varredura recupera as duas.

        Memória do transporte: a chave só é memorizada depois do sucesso, com o recibo. Memorizar
        ou reservar a chave antes do POST é proibido, porque recusaria a nova tentativa legítima
        do item 4. A memória vale dentro do processo, pode ser limitada (LRU ou TTL) e guarda só
        uma impressão do envio (por exemplo, HMAC com segredo do processo), nunca o ``Envio`` com
        dado pessoal. Esquecer é seguro: a associação durável é da outbox, e o transporte não
        precisa e não deve manter estado durável de chaves.
        A mensagem do erro nunca inclui destinatário nem conteúdo.
        """
        ...
