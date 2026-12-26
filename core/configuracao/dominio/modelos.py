"""Configuração do copiloto: o que ela fixa e como cada parte é identificada. Regra pura.

Os identificadores de prompt e de política saem do próprio texto: mudar o texto muda o
identificador, e o mesmo identificador nunca quer dizer dois textos. Usam só letras depois do
prefixo, porque os fatos de medição recusam versão com dez dígitos seguidos.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import date, datetime
from enum import StrEnum
from typing import Annotated, Literal, Self
from uuid import UUID

from pydantic import AfterValidator, ConfigDict, Field, model_validator

from contracts.catalogo import AutorDaPublicacao, EscopoDoCatalogo
from contracts.classificacao import ClasseDeDado, classe
from contracts.ferramentas import FERRAMENTAS
from contracts.informacoes import LIMITE_DE_INFORMACOES, InformacaoAprovada
from contracts.modelo import ModeloImutavel
from contracts.pack import ManifestoDoPack
from contracts.privacidade import contem_cartao
from contracts.proposta import NomeDeIntencao, esquema_da_proposta

_SEM_ENTRADA_NO_ERRO = ConfigDict(frozen=True, extra="forbid", hide_input_in_errors=True)
_DATA = re.compile(r"-(20\d{2})(-?)(\d{2})\2(\d{2})(?!\d)")
# Claude sem data: da geração 4.6 em diante o id é a própria versão; antes, é apelido (ADR-126).
_CLAUDE_SEM_DATA = re.compile(r"claude-[a-z]+-([1-9]\d?)(?:-([1-9]\d?))?")
_PROVEDOR_DA_CLAUDE = "anthropic"
_LETRAS = str.maketrans("0123456789abcdef", "abcdefghijklmnop")


def _fixado(valor: str) -> str:
    data = _DATA.search(valor)
    if data is not None:
        ano, _, mes, dia = data.groups()
        date(int(ano), int(mes), int(dia))
    claude = _CLAUDE_SEM_DATA.fullmatch(valor)
    fixo_sem_data = claude is not None and (int(claude[1]), int(claude[2] or 0)) >= (4, 6)
    if "latest" in valor.lower() or not (data or fixo_sem_data):
        raise ValueError("modelo sem versão fixa")
    return valor


def _sem_cartao(texto: str) -> str:
    if contem_cartao(texto):
        raise ValueError("texto com número de cartão")
    return texto


ModeloFixado = Annotated[
    str, Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9._:/-]{0,127}$"), AfterValidator(_fixado)
]
"""Id de uma versão do modelo que o provedor não muda (ADR-27, ADR-126). Apelido é recusado."""

Dias = Annotated[int, Field(strict=True, ge=1, le=3650)]


class PackFixado(ModeloImutavel):
    """Pack da configuração. `resumo` acusa manifesto mudado sem mudança de versão."""

    model_config = _SEM_ENTRADA_NO_ERRO

    nome: Annotated[NomeDeIntencao, classe(ClasseDeDado.INTERNA)]
    versao: Annotated[
        str, Field(max_length=32, pattern=r"^\d+\.\d+\.\d+$"), classe(ClasseDeDado.INTERNA)
    ]
    resumo: Annotated[str, Field(pattern=r"^[0-9a-f]{64}$"), classe(ClasseDeDado.INTERNA)]


class ConfiguracaoDoCopiloto(ModeloImutavel):
    """Todo o comportamento do copiloto numa loja e marca. Nenhum campo tem valor padrão.

    - `instrucoes`: o texto inteiro que o modelo recebe como regra, do core e do pack.
    - `ferramentas`: resumo do que o código também manda ao modelo, de `fixar_ferramentas`.
    - `prazo_em_segundos`: a espera pelo modelo no turno inteiro, somadas as chamadas de tool.
    - `informacoes`: a política aprovada, em textos que a loja aprovou (ADR-24).
    - `retencao_no_provedor_em_dias`: a contratada com o provedor; zero se ele não guarda (ADR-34).
    - `retencao_da_decisao_em_dias`: por quanto tempo o registro de decisão fica guardado.
    """

    model_config = _SEM_ENTRADA_NO_ERRO

    esquema: Annotated[Literal[1], classe(ClasseDeDado.INTERNA)] = 1
    provedor: Annotated[NomeDeIntencao, classe(ClasseDeDado.INTERNA)]
    regiao: Annotated[
        str, Field(pattern=r"^[a-z0-9][a-z0-9-]{0,39}$"), classe(ClasseDeDado.INTERNA)
    ]
    retencao_no_provedor_em_dias: Annotated[
        int, Field(strict=True, ge=0, le=3650), classe(ClasseDeDado.INTERNA)
    ]
    modelo: Annotated[ModeloFixado, classe(ClasseDeDado.INTERNA)]
    maximo_de_tokens: Annotated[int, Field(strict=True, ge=1), classe(ClasseDeDado.INTERNA)]
    prazo_em_segundos: Annotated[
        int, Field(strict=True, ge=1, le=300), classe(ClasseDeDado.INTERNA)
    ]
    maximo_de_chamadas: Annotated[
        int, Field(strict=True, ge=0, le=20), classe(ClasseDeDado.INTERNA)
    ]
    instrucoes: Annotated[
        str,
        Field(min_length=1, max_length=50_000, repr=False),
        AfterValidator(_sem_cartao),
        classe(ClasseDeDado.INTERNA),
    ]
    pack: Annotated[PackFixado, classe(ClasseDeDado.INTERNA)]
    ferramentas: Annotated[str, Field(pattern=r"^[0-9a-f]{64}$"), classe(ClasseDeDado.INTERNA)]
    informacoes: Annotated[
        tuple[InformacaoAprovada, ...],
        Field(max_length=LIMITE_DE_INFORMACOES),
        classe(ClasseDeDado.PUBLICA),
    ]
    retencao_da_decisao_em_dias: Annotated[Dias, classe(ClasseDeDado.INTERNA)]

    @model_validator(mode="after")
    def _modelo_do_provedor(self) -> Self:
        # Em outro provedor, ninguém garante que o id sem data seja fixo (ADR-126).
        if self.provedor != _PROVEDOR_DA_CLAUDE and _DATA.search(self.modelo) is None:
            raise ValueError("modelo sem data só vale no provedor que o garante fixo")
        return self

    @model_validator(mode="after")
    def _informacoes_validas(self) -> Self:
        if len({item.id for item in self.informacoes}) != len(self.informacoes):
            raise ValueError("informação repetida")
        for item in self.informacoes:
            _sem_cartao(item.titulo)
            _sem_cartao(item.texto)
        return self


class TipoDeVerificacao(StrEnum):
    """O que precisa ser aprovado antes de publicar, além da validação do formato (ADR-22)."""

    EVALS = "evals"
    SIMULACAO = "simulacao"


@dataclass(frozen=True, slots=True)
class VersoesFixadas:
    """Identificadores do que a configuração fixa, para a trilha e os fatos de medição."""

    modelo: str
    prompt: str
    pack: str
    versao_do_pack: str
    politica: str


@dataclass(frozen=True, slots=True)
class ConfiguracaoPublicada:
    """Uma versão publicada. `identificador` é único na conta; `versao`, só no escopo."""

    escopo: EscopoDoCatalogo
    versao: int
    identificador: str
    candidata: UUID
    versoes: VersoesFixadas
    conteudo: ConfiguracaoDoCopiloto = field(repr=False)
    autor: AutorDaPublicacao
    publicada_em: datetime
    restaura: int | None


# --- Erros: nada foi gravado, e quem chama desfaz a transação ------------------------------------


class ErroDeConfiguracao(Exception):
    """Base dos erros do módulo."""


class VersaoObsoleta(ErroDeConfiguracao):
    """A versão esperada não é a vigente."""

    def __init__(self, atual: int | None) -> None:
        super().__init__("a versão vigente é outra")
        self.atual = atual


class VersaoInexistente(ErroDeConfiguracao):
    """A versão pedida nunca foi publicada neste escopo."""


class ConfiguracaoRecusada(ErroDeConfiguracao):
    """A versão gravada não passa no validador deste código. Publique outra."""


class CandidataInexistente(ErroDeConfiguracao):
    """Não há candidata com este id nesta conta, marca e loja."""


class CandidataSemAprovacao(ErroDeConfiguracao):
    """Falta verificação ou alguma reprovou. `pendentes` diz quais."""

    def __init__(self, pendentes: Iterable[TipoDeVerificacao]) -> None:
        self.pendentes = tuple(pendentes)
        super().__init__(f"sem aprovação: {', '.join(self.pendentes)}")


class VerificacaoJaRegistrada(ErroDeConfiguracao):
    """A candidata já tem outro veredito deste tipo; registre outra candidata."""


class PackDivergente(ErroDeConfiguracao):
    """O pack instalado não é o que a configuração publicada fixou."""


class FerramentasDivergentes(ErroDeConfiguracao):
    """As tools ou o schema da proposta não são os que a configuração publicada fixou."""


# --- Identificadores -----------------------------------------------------------------------------


def fixar_pack(manifesto: ManifestoDoPack) -> PackFixado:
    """Nome, versão e resumo do manifesto inteiro."""
    dados = manifesto.model_dump(mode="json")
    # Conjunto não tem ordem estável entre processos.
    dados["capacidades"] = sorted(dados["capacidades"])
    return PackFixado(nome=manifesto.nome, versao=manifesto.versao, resumo=_resumo(dados))


def fixar_ferramentas(manifesto: ManifestoDoPack) -> str:
    """Resumo das definições das tools e do schema da proposta, que o modelo lê como as instruções.

    Mudam com o código, não com a configuração. Fixadas, a mudança passa por evals e publicação.
    """
    esquema = esquema_da_proposta(intencao.nome for intencao in manifesto.intencoes)
    return _resumo([[f.model_dump(mode="json") for f in FERRAMENTAS], esquema])


def versoes_de(conteudo: ConfiguracaoDoCopiloto) -> VersoesFixadas:
    informacoes = [item.model_dump(mode="json") for item in conteudo.informacoes]
    return VersoesFixadas(
        modelo=conteudo.modelo,
        prompt=f"prompt-{_letras([conteudo.instrucoes, conteudo.ferramentas])}",
        pack=conteudo.pack.nome,
        versao_do_pack=conteudo.pack.versao,
        politica=f"politica-{_letras(informacoes)}",
    )


def identificador(escopo: EscopoDoCatalogo, versao: int) -> str:
    """Único na conta: a versão recomeça em 1 a cada marca e loja."""
    return f"config-{_letras([escopo.marca.id, escopo.loja.id])}-{versao}"


def _letras(dados: object) -> str:
    return _resumo(dados)[:24].translate(_LETRAS)


def _resumo(dados: object) -> str:
    texto = json.dumps(dados, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(texto.encode()).hexdigest()
