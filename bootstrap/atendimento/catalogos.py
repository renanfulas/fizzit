"""Os catálogos das lojas atendidas (ADR-132): lê cada planilha de tempos em tempos, publica o que
mudou e avisa quem opera quando ela não pode virar catálogo (critério 6).

A carga recusada ou a planilha fora do ar não tocam no catálogo publicado. O alerta leva só a conta,
o motivo e o id da loja; a linha e o campo a corrigir saem no log do processo.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import Engine

from bootstrap.atendimento import saida
from bootstrap.atendimento.alertas import (
    MODULO,
    Coletor,
    MotivoDoAtendimento,
    VigiaDasFalhas,
)
from bootstrap.atendimento.configuracao import (
    CatalogoDaLoja,
    SegredoAusente,
    segredos_da_planilha,
)
from bootstrap.catalogo import sincronizar_catalogo
from connectors.google_sheets import SegredosDoGoogleSheets, build_google_sheets
from connectors.google_sheets.client import Enviar, enviar_http
from contracts.catalogo import (
    CargaDeCatalogo,
    CargaRecusada,
    CatalogoPublicado,
    EscopoDesconhecido,
    EscopoDoCatalogo,
    FonteDeCatalogo,
    FonteIndisponivel,
    VersaoObsoleta,
)
from contracts.conta import LojaRef, MarcaRef
from core.base.api import transacao
from core.efeitos import api as efeitos
from core.organizacao import api as organizacao

RECUSA_TOLERADA = timedelta(minutes=5)
"""Quem está editando a planilha deixa linha pela metade por um instante."""
FORA_TOLERADA = timedelta(minutes=15)
"""Falha passageira de rede ou do Google. A definitiva (sem acesso, planilha apagada) avisa já."""
REPETIR_ALERTA = timedelta(hours=1)


@dataclass(frozen=True)
class CatalogoLigado:
    escopo: EscopoDoCatalogo
    fonte: FonteDeCatalogo

    @property
    def conta(self) -> str:
        return self.escopo.tenant_id

    @property
    def marca(self) -> str:
        return self.escopo.marca.id

    @property
    def loja(self) -> str:
        return self.escopo.loja.id


def _escopo(catalogo: CatalogoDaLoja) -> EscopoDoCatalogo:
    return EscopoDoCatalogo(
        marca=MarcaRef(tenant_id=catalogo.conta, id=catalogo.marca),
        loja=LojaRef(tenant_id=catalogo.conta, id=catalogo.loja),
    )


def ligar_catalogo(
    catalogo: CatalogoDaLoja,
    segredos: SegredosDoGoogleSheets,
    *,
    enviar: Enviar | None = None,
) -> CatalogoLigado:
    escopo = _escopo(catalogo)
    fonte = build_google_sheets(escopo, catalogo.planilha, segredos, enviar=enviar or enviar_http)
    return CatalogoLigado(escopo, fonte)


class _SemCredencial:
    """`FonteDeCatalogo` de quem não tem como ler a planilha."""

    def ler(self) -> CargaDeCatalogo | CargaRecusada:
        raise FonteIndisponivel("credencial", definitiva=True)


def ligar_catalogo_sem_parar(
    catalogo: CatalogoDaLoja, ambiente: Mapping[str, str]
) -> CatalogoLigado:
    """Credencial de planilha que falta não derruba o atendimento (ADR-06): a primeira leitura
    grava o alerta."""
    try:
        segredos = segredos_da_planilha(catalogo, ambiente)
    except SegredoAusente:
        return CatalogoLigado(_escopo(catalogo), _SemCredencial())
    return ligar_catalogo(catalogo, segredos)


class LojaJaCadastrada(Exception):
    """A conta já tem loja; outra só com pedido explícito, para o comando repetido não duplicar."""


def cadastrar_loja(
    engine: Engine,
    conta: str,
    *,
    empresa: str,
    marca: str,
    loja: str,
    fuso: str,
    mais_uma: bool = False,
) -> tuple[uuid.UUID, uuid.UUID]:
    """Cria empresa, marca e loja ligadas e devolve (marca, loja)."""
    with transacao(engine, conta) as tx:
        if not mais_uma and organizacao.lojas_da_conta(tx):
            raise LojaJaCadastrada
        id_da_empresa = organizacao.criar_empresa(tx, empresa)
        id_da_marca = organizacao.criar_marca(tx, marca)
        id_da_loja = organizacao.criar_loja(tx, id_da_empresa, loja, fuso)
        organizacao.ligar_marca_a_loja(tx, id_da_loja, id_da_marca)
    return id_da_marca, id_da_loja


def lojas_cadastradas(engine: Engine, conta: str) -> list[tuple[uuid.UUID, uuid.UUID]]:
    """Pares (marca, loja) da conta."""
    with transacao(engine, conta, somente_leitura=True) as tx:
        por_loja = organizacao.marcas_por_loja(tx)
    return [(marca, loja) for loja, marcas in sorted(por_loja.items()) for marca in sorted(marcas)]


def mostrar(ligado: CatalogoLigado, resultado: object) -> bool:
    """Escreve o resultado de uma leitura; `False` se o catálogo não acompanhou a planilha."""
    if isinstance(resultado, CargaRecusada):
        erros = [
            (erro.linha, None if erro.campo is None else erro.campo.value, erro.motivo.value)
            for erro in resultado.erros
        ]
        saida.catalogo_recusado(
            ligado.conta, ligado.marca, ligado.loja, erros, resultado.total_de_erros
        )
        return False
    if isinstance(resultado, CatalogoPublicado):
        saida.catalogo_publicado(
            ligado.conta, ligado.marca, ligado.loja, resultado.versao, resultado.itens
        )
    elif isinstance(resultado, VersaoObsoleta):
        saida.falha("catálogo", ligado.conta, "VersaoObsoleta")
        return False
    else:
        saida.catalogo_sem_mudanca(ligado.conta, ligado.marca, ligado.loja)
    return True


class SincroniaDosCatalogos:
    """Uma leitura de cada vez por conta: quem chama não sobrepõe duas da mesma loja."""

    def __init__(
        self,
        engine: Engine,
        ligados: Sequence[CatalogoLigado],
        *,
        coletor: Coletor,
        relogio: Callable[[], datetime],
    ) -> None:
        self._engine = engine
        self._ligados = tuple(ligados)
        self._relogio = relogio
        self.falhas = VigiaDasFalhas(coletor, relogio=relogio)
        self._desde: dict[tuple[EscopoDoCatalogo, MotivoDoAtendimento], datetime] = {}
        self._avisado: dict[tuple[EscopoDoCatalogo, MotivoDoAtendimento], datetime] = {}

    @property
    def contas(self) -> frozenset[str]:
        return frozenset(ligado.conta for ligado in self._ligados)

    def da_conta(self, conta: str) -> list[CatalogoLigado]:
        return [ligado for ligado in self._ligados if ligado.conta == conta]

    def sincronizar(self, ligado: CatalogoLigado) -> None:
        recusado = MotivoDoAtendimento.CATALOGO_RECUSADO
        fora = MotivoDoAtendimento.CATALOGO_INDISPONIVEL
        try:
            resultado = sincronizar_catalogo(self._engine, ligado.escopo, ligado.fonte)
        except EscopoDesconhecido:
            if self._alertar(ligado, fora, timedelta()):
                saida.catalogo_indisponivel(
                    ligado.conta, ligado.marca, ligado.loja, "loja-sem-cadastro"
                )
            return
        except FonteIndisponivel as falha:
            tolerado = timedelta() if falha.definitiva else FORA_TOLERADA
            if self._alertar(ligado, fora, tolerado):
                saida.catalogo_indisponivel(ligado.conta, ligado.marca, ligado.loja, falha.codigo)
            return
        self._resolvido(ligado, fora)
        if isinstance(resultado, CargaRecusada):
            if self._alertar(ligado, recusado, RECUSA_TOLERADA):
                mostrar(ligado, resultado)
            return
        self._resolvido(ligado, recusado)
        if isinstance(resultado, CatalogoPublicado):
            mostrar(ligado, resultado)

    def _resolvido(self, ligado: CatalogoLigado, motivo: MotivoDoAtendimento) -> None:
        self._desde.pop((ligado.escopo, motivo), None)
        self._avisado.pop((ligado.escopo, motivo), None)

    def _alertar(
        self, ligado: CatalogoLigado, motivo: MotivoDoAtendimento, tolerado: timedelta
    ) -> bool:
        """Grava o alerta se o problema já dura `tolerado` e não foi avisado há pouco."""
        chave, agora = (ligado.escopo, motivo), self._relogio()
        if agora - self._desde.setdefault(chave, agora) < tolerado:
            return False
        anterior = self._avisado.get(chave)
        if anterior is not None and agora - anterior < REPETIR_ALERTA:
            return False
        with transacao(self._engine, ligado.conta) as tx:
            efeitos.registrar_alerta(
                tx,
                modulo=MODULO,
                motivo=motivo.value,
                referencia=uuid.UUID(ligado.loja),
            )
        self._avisado[chave] = agora
        return True
