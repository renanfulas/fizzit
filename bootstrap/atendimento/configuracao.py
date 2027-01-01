"""Configuração das contas atendidas. O arquivo não tem segredo: tem a referência a ele
(`env:NOME` ou `file:caminho`), resolvida na partida."""

from __future__ import annotations

import ipaddress
import json
import uuid
from collections.abc import Mapping
from contextlib import suppress
from functools import partial
from pathlib import Path
from typing import Annotated, Literal, Self
from urllib.parse import urlsplit

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    SecretStr,
    StringConstraints,
    model_validator,
)

from bootstrap.atendimento import saida
from bootstrap.atendimento.caixa import CaixaDeclarada
from bootstrap.atendimento.canais import CanalLigado
from bootstrap.atendimento.copiloto import LigacaoDoCopiloto, TranscricaoDoCanal
from connectors.anthropic import ConfiguracaoDoAnthropic, SegredosDoAnthropic, build_anthropic
from connectors.chatwoot import (
    ChatwootClient,
    ConfiguracaoDoChatwoot,
    SegredosDoChatwoot,
    build_chatwoot,
)
from connectors.chatwoot.client import AbrirURL
from connectors.google_sheets import ConfiguracaoDoGoogleSheets, SegredosDoGoogleSheets
from connectors.openai import ConfiguracaoDaOpenAI, SegredosDaOpenAI, build_openai
from contracts.canal import (
    CanalRef,
    CapacidadesDoCanal,
    DescricaoDoCanal,
    ModoDeEnvio,
    PoliticaDeEnvio,
    TipoDeIdentidade,
)
from contracts.catalogo import EscopoDoCatalogo
from contracts.conta import IdOpaco, LojaRef, MarcaRef, TenantId
from contracts.pack import Pack
from contracts.rotas import OrigemAutenticada
from contracts.transcricao import BaixadorDeAudio
from core.conversas.api import ProvedorLigado
from packs.restaurante import PackRestaurante

_JANELA_DO_WHATSAPP = 24 * 60 * 60

Referencia = Annotated[str, Field(pattern=r"^(env:[A-Z][A-Z0-9_]*|file:.+)$")]


class SegredoAusente(Exception):
    """A referência não dá um segredo. `campo` é a referência; o valor nunca entra."""

    def __init__(self, motivo: str, campo: str) -> None:
        super().__init__(motivo)
        self.campo = campo


_PACKS: dict[str, type[Pack]] = {"restaurante": PackRestaurante}


class TranscricaoDoCopiloto(BaseModel):
    """O áudio do cliente vira texto para o copiloto (ADR-138). Sem este bloco, vai ao atendente.

    Nada tem valor padrão além do idioma e das palavras: provedor, modelo, região e retenção são
    o que a conta contratou. `palavras` são nomes que o cliente costuma falar.
    """

    model_config = ConfigDict(frozen=True, extra="forbid", hide_input_in_errors=True)

    provedor: Literal["openai"]
    modelo: Literal["gpt-transcribe"]
    regiao: Literal["global"]  # o conector fala com um endereço só
    retencao_em_dias: Annotated[int, Field(strict=True, ge=0, le=3650)]
    chave_ref: Referencia
    idioma: str = "pt"
    palavras: tuple[str, ...] = ()

    def do_conector(self) -> ConfiguracaoDaOpenAI:
        return ConfiguracaoDaOpenAI(
            modelo=self.modelo, regiao=self.regiao, idioma=self.idioma, palavras=self.palavras
        )

    @model_validator(mode="after")
    def _aceita_pelo_conector(self) -> Self:
        self.do_conector()  # idioma ou palavra inválidos recusam na carga do arquivo
        return self


class CopilotoDoCanal(BaseModel):
    """Liga o copiloto num canal (C1.9): o cliente deixa de receber resposta automática.

    `marca`, `loja` e `bot` são ids do cadastro da conta. `regiao` e `retencao_em_dias` são
    o contratado com o provedor; se a configuração publicada disser outra coisa, o turno para
    antes de a fala sair (ADR-34). Modelo e regras não ficam aqui: só valem publicados (ADR-64).
    """

    model_config = ConfigDict(frozen=True, extra="forbid", hide_input_in_errors=True)

    marca: uuid.UUID
    loja: uuid.UUID
    bot: uuid.UUID
    pack: Literal["restaurante"]
    provedor: Literal["anthropic"]
    regiao: Annotated[str, Field(pattern=r"^[a-z0-9][a-z0-9-]{0,39}$")]
    retencao_em_dias: Annotated[int, Field(strict=True, ge=0, le=3650)]
    chave_ref: Referencia
    esforco: Literal["low", "medium", "high"]
    fracao_sem_sugestao: Annotated[float, Field(strict=True, ge=0, le=1)]
    transcricao: TranscricaoDoCopiloto | None = None


NomeDaCaixa = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]


class ContaNoAtendimento(BaseModel):
    """`nome_da_caixa` é o nome da caixa no Chatwoot, escrito à parte do `inbox_id`: os dois
    precisam apontar para a mesma caixa, e o atendimento confere (bootstrap/README.md)."""

    model_config = ConfigDict(frozen=True, extra="forbid", hide_input_in_errors=True)

    conta: TenantId
    canal: IdOpaco
    instalacao: IdOpaco
    marca: IdOpaco
    chatwoot: ConfiguracaoDoChatwoot
    nome_da_caixa: NomeDaCaixa
    token_ref: Referencia
    chave_marcador_ref: Referencia
    segredos_do_aviso_ref: Annotated[tuple[Referencia, ...], Field(min_length=1, max_length=2)]
    copiloto: CopilotoDoCanal | None = None


def _id_do_cadastro(valor: str) -> str:
    """Só a forma canônica do UUID: é a que o catálogo conhece."""
    ident = None
    with suppress(ValueError):
        ident = uuid.UUID(valor)
    if ident is None or str(ident) != valor:
        raise ValueError("use o id que o cadastro da loja mostrou")
    return valor


IdDoCadastro = Annotated[str, AfterValidator(_id_do_cadastro)]


class CatalogoDaLoja(BaseModel):
    """A planilha de uma loja vendendo por uma marca (ADR-120, ADR-132).

    `credencial_ref` aponta para o JSON da conta de serviço, como o Google o entrega.
    """

    model_config = ConfigDict(frozen=True, extra="forbid", hide_input_in_errors=True)

    conta: TenantId
    marca: IdDoCadastro
    loja: IdDoCadastro
    planilha: ConfiguracaoDoGoogleSheets
    credencial_ref: Referencia


def _e_loopback(nome: str) -> bool:
    try:
        return ipaddress.ip_address(nome).is_loopback
    except ValueError:
        return nome == "localhost"


def _servidor(base_url: str) -> tuple[str, int]:
    """O servidor do Chatwoot. Apelidos do mesmo endereço (loopback, ponto final, caminho) contam
    como um só; dois nomes de DNS para a mesma máquina não há como ver aqui."""
    partes = urlsplit(base_url)
    porta = partes.port or (443 if partes.scheme == "https" else 80)
    nome = (partes.hostname or "").lower().rstrip(".")
    return "loopback" if _e_loopback(nome) else nome, porta


class ConfiguracaoDoAtendimento(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", hide_input_in_errors=True)

    celula: IdOpaco
    contas: Annotated[tuple[ContaNoAtendimento, ...], Field(min_length=1)]
    catalogos: tuple[CatalogoDaLoja, ...] = ()
    turnos_do_copiloto_por_conta: Annotated[int, Field(strict=True, ge=1, le=16)] = 4
    """Quantos clientes de uma conta o copiloto atende ao mesmo tempo (ADR-134). Cada um a mais é
    uma thread e uma conexão com o banco por conta com copiloto."""

    @model_validator(mode="after")
    def _sem_repeticao(self) -> Self:
        canais = [(c.conta, c.canal) for c in self.contas]
        enderecos = [(c.instalacao, c.canal) for c in self.contas]
        if len(set(canais)) != len(canais) or len(set(enderecos)) != len(enderecos):
            raise ValueError("canal repetido na configuração")
        # ADR-96, condição 3: uma instalação do Chatwoot por empresa.
        donos: dict[object, set[str]] = {}
        for conta in self.contas:
            donos.setdefault(_servidor(conta.chatwoot.base_url), set()).add(conta.conta)
            donos.setdefault(conta.instalacao, set()).add(conta.conta)
        if any(len(contas) > 1 for contas in donos.values()):
            raise ValueError("duas empresas na mesma instalação do Chatwoot")
        caixas = [
            (_servidor(c.chatwoot.base_url), c.chatwoot.account_id, c.chatwoot.inbox_id)
            for c in self.contas
        ]
        if len(set(caixas)) != len(caixas):
            raise ValueError("a mesma caixa em dois canais responderia duas vezes")
        return self

    @model_validator(mode="after")
    def _catalogos_coerentes(self) -> Self:
        atendidas = {conta.conta for conta in self.contas}
        if any(c.conta not in atendidas for c in self.catalogos):
            raise ValueError("catálogo de conta que não é atendida")
        escopos = [(c.conta, c.marca, c.loja) for c in self.catalogos]
        if len(set(escopos)) != len(escopos):
            raise ValueError("duas planilhas para a mesma marca e loja")
        # Quem edita o arquivo por uma empresa alcança as outras abas dele (critério 1).
        arquivos: dict[str, set[str]] = {}
        for c in self.catalogos:
            arquivos.setdefault(c.planilha.id_da_planilha, set()).add(c.conta)
        if any(len(contas) > 1 for contas in arquivos.values()):
            raise ValueError("duas empresas com a mesma planilha")
        return self


def carregar(caminho: Path) -> ConfiguracaoDoAtendimento:
    return ConfiguracaoDoAtendimento.model_validate_json(caminho.read_text(encoding="utf-8"))


def resolver_segredo(ref: str, ambiente: Mapping[str, str]) -> str:
    tipo, _, nome = ref.partition(":")
    valor = ""
    if tipo == "env" and nome:
        valor = ambiente.get(nome, "")
    elif tipo == "file" and nome:
        try:
            valor = Path(nome).read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            valor = ""
    else:
        raise SegredoAusente("referência de segredo sem env: nem file:", "?")
    if not valor.strip():
        raise SegredoAusente(f"segredo ausente ou vazio em {tipo}:{nome}", f"{tipo}:{nome}")
    return valor.strip()


def segredos_da_conta(conta: ContaNoAtendimento, ambiente: Mapping[str, str]) -> SegredosDoChatwoot:
    return SegredosDoChatwoot.model_validate(
        {
            "token": resolver_segredo(conta.token_ref, ambiente),
            "chave_marcador": resolver_segredo(conta.chave_marcador_ref, ambiente).encode(),
            "segredos_do_aviso": [
                resolver_segredo(ref, ambiente) for ref in conta.segredos_do_aviso_ref
            ],
        }
    )


def _ligar_transcricao(
    conta: str,
    transcricao: TranscricaoDoCopiloto,
    ambiente: Mapping[str, str],
    baixador: BaixadorDeAudio,
) -> TranscricaoDoCanal:
    return TranscricaoDoCanal(
        baixador=baixador,
        transcritor=build_openai(
            transcricao.do_conector(),
            SegredosDaOpenAI(
                chave_da_api=SecretStr(resolver_segredo(transcricao.chave_ref, ambiente))
            ),
            medir=partial(saida.chamada_de_transcricao, conta),
        ),
    )


def ligar_copiloto(
    conta: str,
    copiloto: CopilotoDoCanal,
    ambiente: Mapping[str, str],
    *,
    baixador: BaixadorDeAudio | None = None,
) -> LigacaoDoCopiloto:
    """`baixador` é o do canal; obrigatório quando o bloco `transcricao` existe."""
    transcricao = None
    if copiloto.transcricao is not None:
        if baixador is None:
            raise ValueError("canal sem baixador de áudio")
        transcricao = _ligar_transcricao(conta, copiloto.transcricao, ambiente, baixador)
    return LigacaoDoCopiloto(
        escopo=EscopoDoCatalogo(
            marca=MarcaRef(tenant_id=conta, id=str(copiloto.marca)),
            loja=LojaRef(tenant_id=conta, id=str(copiloto.loja)),
        ),
        bot_id=copiloto.bot,
        fracao_sem_sugestao=copiloto.fracao_sem_sugestao,
        pack=_PACKS[copiloto.pack](),
        destino=ProvedorLigado(copiloto.provedor, copiloto.regiao, copiloto.retencao_em_dias),
        provedor=build_anthropic(
            ConfiguracaoDoAnthropic(esforco=copiloto.esforco),
            SegredosDoAnthropic(
                chave_da_api=SecretStr(resolver_segredo(copiloto.chave_ref, ambiente))
            ),
            medir=partial(saida.chamada_ao_modelo, conta),
        ),
        transcricao=transcricao,
    )


def segredos_da_planilha(
    catalogo: CatalogoDaLoja, ambiente: Mapping[str, str]
) -> SegredosDoGoogleSheets:
    texto = resolver_segredo(catalogo.credencial_ref, ambiente)
    segredos = None
    # O erro do JSON guarda o texto inteiro, que é a chave: nada dele sai daqui.
    with suppress(ValueError, KeyError, TypeError, RecursionError):
        dados = json.loads(texto)
        segredos = SegredosDoGoogleSheets.model_validate(
            {"email_da_conta": dados["client_email"], "chave_privada": dados["private_key"]}
        )
    if segredos is None:
        ref = catalogo.credencial_ref
        raise SegredoAusente(f"credencial da planilha inválida em {ref}", ref)
    return segredos


def ligar_canal(
    conta: ContaNoAtendimento,
    segredos: SegredosDoChatwoot,
    *,
    abrir: AbrirURL | None = None,
) -> CanalLigado:
    canal = CanalRef(tenant_id=conta.conta, id=conta.canal)
    descricao = DescricaoDoCanal(
        canal=canal,
        dono=MarcaRef(tenant_id=conta.conta, id=conta.marca),
        capacidades=CapacidadesDoCanal(
            identidade=TipoDeIdentidade.ID_ESCOPADO,
            politica=PoliticaDeEnvio(
                janela_segundos=_JANELA_DO_WHATSAPP,
                fora_da_janela=ModoDeEnvio.SO_TEMPLATE,
                envio_proativo=ModoDeEnvio.SO_TEMPLATE,
            ),
        ),
    )
    chatwoot = build_chatwoot(descricao, conta.chatwoot, segredos, abrir=abrir)
    # O conector não expõe a consulta da caixa: um cliente à parte, só para ela.
    consulta = ChatwootClient(
        conta.chatwoot.base_url,
        conta.chatwoot.account_id,
        segredos.token.get_secret_value(),
        timeout=conta.chatwoot.tempo_limite_da_leitura,
        abrir=abrir,
    )
    return CanalLigado(
        instalacao=conta.instalacao,
        origem=OrigemAutenticada(
            namespace=f"chatwoot:{conta.instalacao}",
            conexao=f"inbox-{conta.chatwoot.inbox_id}",
        ),
        descricao=chatwoot.transporte.descrever(),
        chatwoot=chatwoot,
        caixa=CaixaDeclarada(consulta, inbox_id=conta.chatwoot.inbox_id, nome=conta.nome_da_caixa),
    )
