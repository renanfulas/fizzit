"""Interface pública do módulo `configuracao`.

Outros módulos do core importam só daqui, e só se estiverem numa camada acima (ADR-78).

Configuração do copiloto por marca e loja. Comportamento só vale publicado (ADR-64): registra-se
uma candidata, evals e simulação dão o veredito, e só a aprovada pode ser publicada (ADR-22). Toda
função recebe a transação do ponto de entrada e nunca confirma nem desfaz (ADR-82); a de escrita
que levanta erro não gravou nada. Transação de uma conta com escopo de outra levanta
`ContaDivergente`. Autorizar quem registra, aprova e publica é de quem chama, antes.
"""

from __future__ import annotations

import uuid
from contextlib import AbstractContextManager, suppress
from datetime import UTC

from pydantic import TypeAdapter, ValidationError
from sqlalchemy import Connection

from contracts.catalogo import AutorDaPublicacao, EscopoDesconhecido, EscopoDoCatalogo
from contracts.conta import ContaDivergente, IdOpaco
from contracts.informacoes import InformacoesAprovadas
from contracts.pack import ManifestoDoPack
from core.base.api import conta_da_transacao, novo_id, ponto_de_salvamento
from core.configuracao.dominio.modelos import (
    CandidataInexistente,
    CandidataSemAprovacao,
    ConfiguracaoDoCopiloto,
    ConfiguracaoPublicada,
    ConfiguracaoRecusada,
    ErroDeConfiguracao,
    FerramentasDivergentes,
    PackDivergente,
    PackFixado,
    TipoDeVerificacao,
    VerificacaoJaRegistrada,
    VersaoInexistente,
    VersaoObsoleta,
    VersoesFixadas,
    fixar_ferramentas,
    fixar_pack,
    identificador,
    versoes_de,
)
from core.configuracao.infra import repositorio
from core.configuracao.infra.repositorio import Escopo
from core.observabilidade.api import SpanSeguro, iniciar_span
from core.organizacao.api import marcas_da_loja

__all__ = [
    "CandidataInexistente",
    "CandidataSemAprovacao",
    "ConfiguracaoDoCopiloto",
    "ConfiguracaoPublicada",
    "ConfiguracaoRecusada",
    "ErroDeConfiguracao",
    "FerramentasDivergentes",
    "PackDivergente",
    "PackFixado",
    "TipoDeVerificacao",
    "VerificacaoJaRegistrada",
    "VersaoInexistente",
    "VersaoObsoleta",
    "VersoesFixadas",
    "conferir_ferramentas",
    "conferir_pack",
    "fixar_ferramentas",
    "fixar_pack",
    "listar_informacoes",
    "obter",
    "publicar",
    "registrar_candidata",
    "registrar_verificacao",
    "versao_vigente",
    "voltar",
]

_EVIDENCIA: TypeAdapter[str] = TypeAdapter(IdOpaco)


def registrar_candidata(
    tx: Connection,
    escopo: EscopoDoCatalogo,
    conteudo: ConfiguracaoDoCopiloto,
    *,
    autor: AutorDaPublicacao,
) -> uuid.UUID:
    """Grava a candidata, que não muda mais e ainda não vale. Levanta `EscopoDesconhecido`."""
    with _span("configuracao.registrar_candidata", "gravar", escopo):
        interno = _escopo(tx, escopo)
        if interno is None or interno.marca not in marcas_da_loja(tx, interno.loja):
            raise EscopoDesconhecido("marca ou loja desconhecida")
        # Revalida: uma cópia montada sem validação não pode virar configuração.
        conteudo = ConfiguracaoDoCopiloto.model_validate(conteudo.model_dump())
        ident = novo_id()
        repositorio.inserir_candidata(tx, interno, ident, conteudo, versoes_de(conteudo), autor)
        return ident


def registrar_verificacao(
    tx: Connection,
    escopo: EscopoDoCatalogo,
    candidata: uuid.UUID,
    tipo: TipoDeVerificacao,
    *,
    aprovada: bool,
    evidencia: str,
    autor: AutorDaPublicacao,
) -> None:
    """Grava o veredito de evals ou da simulação. Repetir o mesmo não muda nada.

    `evidencia` é a referência opaca da execução, nunca o conteúdo. Outro veredito, ou outra
    evidência, para o mesmo tipo levanta `VerificacaoJaRegistrada`: candidata reprovada não se
    aprova depois. Levanta `CandidataInexistente`.
    """
    with _span("configuracao.registrar_verificacao", "gravar", escopo):
        _conferir_evidencia(evidencia)
        interno = _escopo_da_candidata(tx, escopo, candidata)
        if repositorio.inserir_verificacao(
            tx,
            interno.conta,
            candidata,
            tipo,
            aprovada=aprovada,
            evidencia=evidencia,
            autor=autor,
        ):
            return
        gravada = repositorio.ler_verificacoes(tx, interno.conta, candidata).get(tipo)
        if gravada != (aprovada, evidencia):
            raise VerificacaoJaRegistrada("a candidata já tem outro veredito deste tipo")


def publicar(
    tx: Connection,
    escopo: EscopoDoCatalogo,
    candidata: uuid.UUID,
    *,
    esperada: int | None,
    autor: AutorDaPublicacao,
) -> ConfiguracaoPublicada:
    """Faz a candidata aprovada valer quando quem chamou confirmar a transação.

    `esperada` é a versão vigente que o autor viu (`None`: nada publicado). Publicações do mesmo
    escopo se enfileiram até o fim da transação. Levanta `CandidataInexistente`,
    `CandidataSemAprovacao`, `VersaoObsoleta` e, se o validador ficou mais estrito desde o registro,
    `ConfiguracaoRecusada`.
    """
    with _span("configuracao.publicar", "publicar", escopo) as span:
        interno = _escopo_da_candidata(tx, escopo, candidata)
        vereditos = repositorio.ler_verificacoes(tx, interno.conta, candidata)
        pendentes = [t for t in TipoDeVerificacao if not vereditos.get(t, (False, ""))[0]]
        if pendentes:
            raise CandidataSemAprovacao(pendentes)
        atual = _travar(tx, interno, esperada)
        return _publicar(tx, escopo, interno, atual, candidata, autor, None, span)


def voltar(
    tx: Connection,
    escopo: EscopoDoCatalogo,
    *,
    para: int,
    esperada: int | None,
    autor: AutorDaPublicacao,
) -> ConfiguracaoPublicada:
    """Publica de novo o conteúdo da versão `para`, como versão nova, sem repetir a aprovação.

    Levanta `VersaoObsoleta`, `VersaoInexistente` e `ConfiguracaoRecusada`.
    """
    with _span("configuracao.voltar", "publicar", escopo) as span:
        interno = _escopo(tx, escopo)
        if interno is None:
            raise VersaoInexistente("versão nunca publicada neste escopo")
        atual = _travar(tx, interno, esperada)
        antiga = _ler(tx, escopo, interno, para)
        if antiga is None:
            raise VersaoInexistente("versão nunca publicada neste escopo")
        return _publicar(tx, escopo, interno, atual, antiga.candidata, autor, para, span)


def obter(
    tx: Connection, escopo: EscopoDoCatalogo, versao: int | None = None
) -> ConfiguracaoPublicada | None:
    """A versão pedida, ou a vigente. `None` se não foi publicada: o copiloto não roda.

    Levanta `ConfiguracaoRecusada` se o validador ficou mais estrito e não aceita mais a gravada.
    """
    interno = _escopo(tx, escopo)
    if interno is None:
        return None
    if versao is None:
        versao = repositorio.ler_vigente(tx, interno)
    return None if versao is None else _ler(tx, escopo, interno, versao)


def versao_vigente(tx: Connection, escopo: EscopoDoCatalogo) -> int | None:
    """O número da versão vigente, sem ler o conteúdo: é o `esperada` de quem vai publicar.

    Serve também quando a gravada não passa mais no validador e `obter` levanta.
    """
    interno = _escopo(tx, escopo)
    return None if interno is None else repositorio.ler_vigente(tx, interno)


def listar_informacoes(tx: Connection, escopo: EscopoDoCatalogo) -> InformacoesAprovadas:
    """Textos aprovados da versão vigente, com as garantias de `ConsultaDeInformacoes`."""
    vigente = obter(tx, escopo)
    if vigente is None:
        return InformacoesAprovadas(escopo=escopo, versao=None)
    return InformacoesAprovadas(
        escopo=escopo, versao=vigente.identificador, itens=vigente.conteudo.informacoes
    )


def conferir_pack(configuracao: ConfiguracaoPublicada, manifesto: ManifestoDoPack) -> None:
    """Levanta `PackDivergente` se o pack instalado não é o publicado.

    Quem monta o turno chama antes do modelo: trocar o pack no deploy não muda o comportamento sem
    publicação.
    """
    if fixar_pack(manifesto) != configuracao.conteudo.pack:
        raise PackDivergente("o pack instalado não é o da configuração publicada")


def conferir_ferramentas(configuracao: ConfiguracaoPublicada, manifesto: ManifestoDoPack) -> None:
    """Levanta `FerramentasDivergentes` se as tools ou o schema da proposta mudaram no deploy.

    Chamada junto com `conferir_pack`, antes do modelo.
    """
    if fixar_ferramentas(manifesto) != configuracao.conteudo.ferramentas:
        raise FerramentasDivergentes("as tools do código não são as da configuração publicada")


def _conferir_evidencia(evidencia: str) -> None:
    try:
        _EVIDENCIA.validate_python(evidencia)
    except ValidationError:
        # Sem repetir o valor: quem errou pode ter passado o texto da simulação.
        raise ValueError("evidência é um id opaco, não o conteúdo") from None


def _travar(tx: Connection, escopo: Escopo, esperada: int | None) -> int | None:
    atual = repositorio.ler_vigente(tx, escopo, travar=True)
    if atual != esperada:
        raise VersaoObsoleta(atual)
    return atual


def _publicar(
    tx: Connection,
    escopo: EscopoDoCatalogo,
    interno: Escopo,
    atual: int | None,
    candidata: uuid.UUID,
    autor: AutorDaPublicacao,
    restaura: int | None,
    span: SpanSeguro,
) -> ConfiguracaoPublicada:
    # A releitura pode recusar o que acabou de gravar: quem captura o erro e confirma não publica.
    with ponto_de_salvamento(tx):
        versao = repositorio.avancar(tx, interno, atual)
        if versao is None:
            raise VersaoObsoleta(repositorio.ler_vigente(tx, interno))
        repositorio.inserir_publicacao(tx, interno, versao, candidata, autor, restaura)
        publicada = _ler(tx, escopo, interno, versao)
    assert publicada is not None
    span.definir_atributos({"fizzit.versao": versao})
    return publicada


def _ler(
    tx: Connection, escopo: EscopoDoCatalogo, interno: Escopo, versao: int
) -> ConfiguracaoPublicada | None:
    linha = repositorio.ler_publicada(tx, interno, versao)
    if linha is None:
        return None
    conteudo = None
    with suppress(ValidationError):  # fora do `except`, o erro não leva o conteúdo na cadeia
        conteudo = ConfiguracaoDoCopiloto.model_validate(linha.conteudo)
    if conteudo is None:
        raise ConfiguracaoRecusada("a versão gravada não passa no validador atual")
    return ConfiguracaoPublicada(
        escopo=escopo,
        versao=int(linha.versao),
        identificador=identificador(escopo, int(linha.versao)),
        candidata=linha.candidata_id,
        versoes=VersoesFixadas(
            modelo=linha.modelo,
            prompt=linha.prompt,
            pack=linha.pack,
            versao_do_pack=linha.versao_do_pack,
            politica=linha.politica,
        ),
        conteudo=conteudo,
        autor=AutorDaPublicacao(tipo=linha.autor_tipo, id=linha.autor_id),
        publicada_em=linha.publicada_em.astimezone(UTC),
        restaura=linha.restaura,
    )


def _escopo_da_candidata(tx: Connection, escopo: EscopoDoCatalogo, candidata: uuid.UUID) -> Escopo:
    interno = _escopo(tx, escopo)
    if interno is None or not repositorio.existe_candidata(tx, interno, candidata):
        raise CandidataInexistente("candidata desconhecida neste escopo")
    return interno


def _escopo(tx: Connection, escopo: EscopoDoCatalogo) -> Escopo | None:
    """Escopo com os ids do cadastro; `None` se algum não tem a forma canônica de um id do core."""
    conta = conta_da_transacao(tx)
    if escopo.tenant_id != conta:
        raise ContaDivergente(conta, escopo.tenant_id)
    marca, loja = _id_do_cadastro(escopo.marca.id), _id_do_cadastro(escopo.loja.id)
    return None if marca is None or loja is None else Escopo(conta, marca, loja)


def _id_do_cadastro(valor: str) -> uuid.UUID | None:
    try:
        ident = uuid.UUID(valor)
    except ValueError:
        return None
    return ident if str(ident) == valor else None


def _span(nome: str, operacao: str, escopo: EscopoDoCatalogo) -> AbstractContextManager[SpanSeguro]:
    return iniciar_span(
        nome,
        {
            "fizzit.modulo": "configuracao",
            "fizzit.operacao": operacao,
            "fizzit.tenant": escopo.tenant_id,
            "fizzit.loja_id": escopo.loja.id,
        },
    )
