"""Quarentena cifrada da célula, com backlog, prazo e descarte (ADR-57, ADR-71, ADR-82).

`Quarentena` guarda, lista, prepara o reprocesso, apaga e descarta os eventos de conta
desconhecida, sempre na transação da pseudo-conta reservada da célula. A fachada `Entrada`
(`servicos/admissao.py`) a monta e delega; quem chama de fora usa só `core.entrada.api`.

Também ficam aqui as duas regras que a admissão na conta reusa: `exigir_conta` (a transação é da
conta esperada) e `repetido` (repetição do par `(namespace, id_evento)`, com alerta `colisao`
se o conteúdo mudou).

Nada aqui abre, confirma ou desfaz transação, nem loga: o que a operação precisa sai pelos alertas
agregados que a `Entrada` drena.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime

from sqlalchemy import Connection

from contracts.rotas import OrigemAutenticada, RotaResolvida
from core.base.api import CifraIlegivel, conta_da_transacao, novo_id
from core.entrada.dominio.cotas import Alertas
from core.entrada.dominio.envelope import (
    ConteudoDivergente,
    desempacotar,
    empacotar,
    origem_conferida,
    resumo_do_corpo,
)
from core.entrada.dominio.modelos import (
    CifraDaQuarentena,
    ContaDaTransacaoDivergente,
    Duplicada,
    EmQuarentena,
    ItemDaQuarentena,
    LimitesDaEntrada,
    MotivoDeRecusa,
    Preparado,
    Recusada,
    RegistroDeDescarte,
)
from core.entrada.infra import repositorio

LOTE_DE_DESCARTE = 1000
"""Itens vencidos apagados por chamada de `descartar_vencidas`."""


def exigir_conta(tx: Connection, esperada: str) -> str:
    """A conta da transação, se for `esperada`; senão `ContaDaTransacaoDivergente`."""
    conta = conta_da_transacao(tx)
    if conta != esperada:
        raise ContaDaTransacaoDivergente("a transação não é da conta esperada")
    return conta


def repetido(
    alertas: Alertas, anterior: bytes, resumo: bytes, origem: OrigemAutenticada
) -> Duplicada:
    """Repetição do par `(namespace, id_evento)`: ACK sem efeito; conteúdo outro dá alerta."""
    if anterior != resumo:
        alertas.anotar("colisao", origem)
    return Duplicada()


class Quarentena:
    """A quarentena da pseudo-conta `conta` de uma célula.

    Recebe da `Entrada` o relógio UTC, a rota já conferida, a devolução de cota (quando o backlog
    recusa) e os alertas agregados, que são os mesmos da admissão.
    """

    def __init__(
        self,
        *,
        conta: str,
        cifra: CifraDaQuarentena,
        limites: LimitesDaEntrada,
        agora: Callable[[], datetime],
        rota: Callable[[OrigemAutenticada], RotaResolvida | None],
        devolver_cota: Callable[[OrigemAutenticada, int], None],
        alertas: Alertas,
    ) -> None:
        self.conta = conta
        self._cifra = cifra
        self._limites = limites
        self._agora = agora
        self._rota = rota
        self._devolver_cota = devolver_cota
        self._alertas = alertas

    def __repr__(self) -> str:
        return "Quarentena(<oculta>)"

    def _recusar(self, motivo: MotivoDeRecusa, preparado: Preparado) -> Recusada:
        if preparado.janela is not None:
            self._devolver_cota(preparado.origem, preparado.janela)
        self._alertas.anotar(motivo, preparado.origem)
        return Recusada(motivo)

    def guardar(
        self, tx: Connection, conta: str, preparado: Preparado
    ) -> Duplicada | EmQuarentena | Recusada:
        """Deduplica, confere o backlog e grava cifrado, na transação da pseudo-conta."""
        if conta != self.conta:
            raise ContaDaTransacaoDivergente("quarentena só na conta reservada da célula")
        origem = preparado.origem
        repositorio.travar_quarentena(tx)
        resumo = resumo_do_corpo(preparado.corpo)
        anterior = repositorio.resumo_na_quarentena(
            tx, conta, origem.namespace, preparado.id_evento
        )
        if anterior is not None:
            return repetido(self._alertas, anterior, resumo, origem)
        limites = self._limites
        if (
            repositorio.contar_backlog(
                tx, conta, limites.backlog_por_origem, origem.namespace, origem.conexao
            )
            >= limites.backlog_por_origem
        ):
            return self._recusar("backlog_origem", preparado)
        if repositorio.contar_backlog(tx, conta, limites.backlog_por_celula) >= (
            limites.backlog_por_celula
        ):
            return self._recusar("backlog_celula", preparado)
        cifrado = self._cifra.cifrar(empacotar(origem, preparado.id_evento, preparado.corpo))
        if not repositorio.inserir_na_quarentena(
            tx,
            conta,
            novo_id(),
            origem.namespace,
            origem.conexao,
            preparado.id_evento,
            cifrado,
            resumo,
            preparado.recebido_em,
            preparado.recebido_em + limites.retencao,
        ):
            return Duplicada()
        self._alertas.anotar("quarentena", origem)
        return EmQuarentena()

    def listar(self, tx: Connection, origem: OrigemAutenticada) -> list[ItemDaQuarentena]:
        """Itens da origem ainda no prazo, do mais antigo ao mais novo (até o backlog da origem)."""
        conta = exigir_conta(tx, self.conta)
        conferida = origem_conferida(origem)
        if conferida is None:
            raise TypeError("origem precisa ser OrigemAutenticada")
        linhas = repositorio.listar_da_origem(
            tx,
            conta,
            conferida.namespace,
            conferida.conexao,
            self._agora(),
            self._limites.backlog_por_origem,
        )
        return [
            ItemDaQuarentena(
                id=linha["id"],
                origem=OrigemAutenticada(
                    namespace=str(linha["namespace"]), conexao=str(linha["conexao"])
                ),
                id_evento=str(linha["id_evento"]),
                recebido_em=linha["recebido_em"].astimezone(UTC),
                expira_em=linha["expira_em"].astimezone(UTC),
                conteudo_cifrado=bytes(linha["conteudo_cifrado"]),
            )
            for linha in linhas
        ]

    def preparar_reprocesso(self, item: ItemDaQuarentena) -> Preparado | None:
        """Decifra e resolve a rota do item; `None` se a conta segue desconhecida ou se o item
        passou do prazo (o descarte o apaga).

        O `Preparado` volta por `gravar`, a admissão normal, sem passar pela taxa da borda; `gravar`
        confere o prazo de novo. Cifrado que não abre ou não é da linha levanta
        `CifraIlegivel` ou `ConteudoDivergente` e anota o alerta `conteudo_divergente`.
        """
        if type(item) is not ItemDaQuarentena:
            raise TypeError("item precisa sair de listar_quarentena")
        if self._agora() >= item.expira_em:
            return None
        rota = self._rota(item.origem)
        if rota is None:
            return None
        try:
            corpo = desempacotar(
                self._cifra.decifrar(item.conteudo_cifrado), item.origem, item.id_evento
            )
        except (CifraIlegivel, ConteudoDivergente):
            self._alertas.anotar("conteudo_divergente", item.origem)
            raise
        return Preparado(
            conta=rota.tenant_id,
            origem=item.origem,
            id_evento=item.id_evento,
            corpo=corpo,
            recebido_em=item.recebido_em,
            rota=rota,
            janela=None,
            expira_em=item.expira_em,
        )

    def apagar(self, tx: Connection, item: ItemDaQuarentena) -> bool:
        """Apaga a cópia; chame só depois que a admissão do reprocesso confirmou."""
        if type(item) is not ItemDaQuarentena:
            raise TypeError("item precisa sair de listar_quarentena")
        conta = exigir_conta(tx, self.conta)
        return repositorio.apagar(tx, conta, item.id)

    def descartar_vencidas(self, tx: Connection, lote: int) -> list[RegistroDeDescarte]:
        """Apaga o que passou da retenção (`expira_em <= agora`) e registra sem conteúdo."""
        if isinstance(lote, bool) or not isinstance(lote, int) or lote < 1:
            raise ValueError("lote precisa ser inteiro positivo")
        conta = exigir_conta(tx, self.conta)
        agora = self._agora()
        registros = []
        for linha in repositorio.descartar_vencidas(tx, conta, agora, lote):
            origem = OrigemAutenticada(
                namespace=str(linha["namespace"]), conexao=str(linha["conexao"])
            )
            registros.append(
                RegistroDeDescarte(
                    origem=origem,
                    id_evento=str(linha["id_evento"]),
                    recebido_em=linha["recebido_em"].astimezone(UTC),
                    descartado_em=agora,
                )
            )
            self._alertas.anotar("descarte", origem)
        return registros
