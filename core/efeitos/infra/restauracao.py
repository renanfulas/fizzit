"""Restauração da conta: efeitos suspensos, itens em resultado desconhecido e liberação só depois
de reconciliar e reaplicar o diário de exclusões (ADR-53, ADR-60, ADR-75).

Recebe a transação da etapa e nunca confirma, desfaz nem abre outra (ADR-82). A conta sai sempre
da transação. O `bootstrap/` chama estas funções na ordem do runbook (`deploy/restauracao/`),
**antes** de subir qualquer worker ou o ingress da conta restaurada:

1. `iniciar_restauracao(tx, ...)`: trava os efeitos da conta (motivo reservado `restauracao`) e põe
   em resultado desconhecido todo item ainda não terminado da outbox, **na mesma transação**: não
   há instante em que a trava exista sem os itens marcados, nem o contrário.
2. O despachante segue lendo no provedor, com a mesma chave, só leitura (a trava segura todo envio).
   `EFETIVADO` fecha o item como `aceita`; `NAO_EFETIVADO` (depois da carência) e prazo vencido
   **escalam** para uma pessoa decidir; nada volta a `pendente` (ver `despacho.py`).
3. `reaplicar_exclusoes(...)` (em `diario.py`, fora de transação) devolve o recibo, preso ao id da
   restauração em curso (`restauracao_em_curso(tx)`).
4. `concluir_restauracao(tx, recibo)` solta a trava, se e só se não resta item a reconciliar e há
   recibo do diário desta conta e desta restauração.

O item que a restauração põe em dúvida fica com `da_restauracao` ligado, e o `CHECK` da tabela não o
deixa voltar a `pendente` nem a `em_voo`. Só a decisão de uma pessoa sobre o item escalado o desliga
(`reenviar_escalada`, ADR-131).
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Protocol
from uuid import UUID

from sqlalchemy import Connection, text

from core.base.api import conta_da_transacao, novo_id
from core.efeitos.dominio.modelos import CODIGO, LimitesDoDespacho
from core.efeitos.dominio.restauracao import (
    MOTIVO_DA_RESTAURACAO,
    EntradaDeExclusao,
    ExclusoesNaoReaplicadas,
    ExclusoesReaplicadas,
    ReconciliacaoPendente,
    RestauracaoConcluida,
    RestauracaoNaoIniciada,
    SituacaoDaRestauracao,
    TravaDeOutroMotivo,
)
from core.efeitos.infra.repositorio import serializar_restauracao
from core.observabilidade.api import iniciar_span

_PENDENCIA = "core.efeitos_pendencia_da_restauracao"
_TABELA = "core.efeitos_operacao"
_TRAVA = "core.efeitos_trava"
_MARCA = "core.efeitos_marca"


class AplicadorDeExclusoes(Protocol):
    """Quem sabe reaplicar a exclusão de um tipo, no módulo dono do dado (ligado pelo
    `bootstrap/`). Roda na transação curta da conta que recebe e **não** confirma nem desfaz.

    Idempotente: aplicar de novo uma exclusão já feita (linha que não existe mais) não faz nada e
    não falha. Acha a linha pela `referencia` (o HMAC que o módulo gravou ao excluir, em geral o
    índice cego que ele já mantém) e nunca precisa do dado apagado.
    """

    def aplicar(self, tx: Connection, entrada: EntradaDeExclusao) -> None: ...


def _agora_utc(agora: object) -> datetime:
    if not isinstance(agora, datetime) or agora.utcoffset() != timedelta(0):
        raise ValueError("o relógio precisa devolver data em UTC")
    return agora


def _motivo_da_trava(tx: Connection) -> str | None:
    motivo = tx.execute(text(f"SELECT motivo FROM {_TRAVA}")).scalar()
    return None if motivo is None else str(motivo)


def restauracao_em_curso(tx: Connection) -> UUID:
    """O id da restauração em curso na conta, ou `RestauracaoNaoIniciada`."""
    atual = tx.execute(
        text(f"SELECT restauracao_id FROM {_TRAVA} WHERE motivo = :m"),
        {"m": MOTIVO_DA_RESTAURACAO},
    ).scalar()
    if atual is None:
        raise RestauracaoNaoIniciada("a conta não está em restauração")
    return UUID(str(atual))


def geracao_do_diario(tx: Connection) -> UUID | None:
    """A geração do diário de exclusões que este banco conhece: o id da última restauração
    concluída, ou `None` se nunca houve uma. Quem publica no diário a passa a
    `registrar_exclusao`."""
    atual = tx.execute(text(f"SELECT geracao_do_diario FROM {_MARCA}")).scalar()
    return None if atual is None else UUID(str(atual))


def _contar(tx: Connection, estado: str) -> int:
    return int(
        tx.execute(
            text(f"SELECT count(*) FROM {_TABELA} WHERE da_restauracao AND estado = :e"),
            {"e": estado},
        ).scalar_one()
    )


def iniciar_restauracao(tx: Connection, *, agora: datetime, limites: LimitesDoDespacho) -> int:
    """Começa a restauração da conta da transação e devolve quantos itens ficaram desconhecidos.

    Trava os envios da conta com o motivo reservado e põe em `desconhecida`, com o motivo
    `restauracao`, todo item em `pendente`, `em_voo` ou `desconhecida`: o banco restaurado não sabe
    o que os provedores viram depois do ponto, e reenviar às cegas repetiria o efeito (critério 4).
    `aceita`, `falhou` e `bloqueada` ficam como estão. A `escalada` continua à espera de uma pessoa,
    mas sem a garantia de que nada saiu: ela pode ter sido reenviada depois do ponto (ADR-131). A
    data dela também muda, e uma decisão tomada antes do restore não vale mais.

    Os prazos recomeçam em `agora`: os do banco restaurado são do passado e escalariam o item antes
    da primeira leitura. A carência da primeira leitura é a maior entre `carencia` e `em_voo`: uma
    chamada do processo antigo ainda pode chegar ao provedor, e `NAO_EFETIVADO` lido antes dela não
    vale.

    Repetir com a restauração já iniciada faz tudo de novo, com id novo: o banco pode ter sido
    restaurado outra vez, para um ponto em que a trava já existia. O que estava `pendente` ali pode
    ter saído depois da liberação anterior, os prazos são do passado, e o recibo já emitido deixa de
    valer. Sem outro restore, o preço é a resposta registrada durante a trava ser lida no provedor
    e, se não saiu, escalar com alerta em vez de sair sozinha. Conta que já tem
    trava de **outro** motivo (um incidente, por exemplo) levanta `TravaDeOutroMotivo` sem mudar
    nada: a restauração não herda nem substitui a trava; uma pessoa a solta (`liberar_efeitos`) e
    repete o início. Assim `concluir_restauracao` nunca solta, por tabela, o que não é dela.
    """
    conta = conta_da_transacao(tx)
    agora = _agora_utc(agora)
    if not isinstance(limites, LimitesDoDespacho):
        raise TypeError("limites precisa ser LimitesDoDespacho")
    with iniciar_span(
        "efeitos.restauracao_iniciar",
        {"fizzit.modulo": "efeitos", "fizzit.etapa": "restore", "fizzit.tenant": conta},
    ) as span:
        # Duas pessoas iniciando ao mesmo tempo: a segunda espera e vê a trava já posta.
        serializar_restauracao(tx)
        atual = _motivo_da_trava(tx)
        if atual not in (None, MOTIVO_DA_RESTAURACAO):
            raise TravaDeOutroMotivo(conta, atual)
        # Só troca a trava da própria restauração: se outra conexão travou a conta entre a leitura
        # e a gravação, a trava dela vale e a restauração recusa, em vez de mudar o motivo calada.
        posta = tx.execute(
            text(
                f"INSERT INTO {_TRAVA} AS atual (tenant_id, motivo, restauracao_id) "
                "VALUES (:c, :m, :r) ON CONFLICT (tenant_id) DO UPDATE "
                "SET restauracao_id = excluded.restauracao_id WHERE atual.motivo = :m RETURNING 1"
            ),
            {"c": conta, "m": MOTIVO_DA_RESTAURACAO, "r": novo_id()},
        ).first()
        if posta is None:
            raise TravaDeOutroMotivo(conta, _motivo_da_trava(tx))
        carencia = max(limites.carencia or limites.espera, limites.em_voo)
        marcadas = tx.execute(
            text(
                f"UPDATE {_TABELA} SET estado = 'desconhecida', motivo = :m, "
                "da_restauracao = true, "
                "tentativa_id = NULL, tentativa_modo = NULL, em_voo_ate = NULL, "
                "proxima_em = :agora, prazo_de_reconciliacao = :prazo, carencia_ate = :carencia, "
                "sem_vaga_desde = NULL, "
                "atualizada_em = now() "
                "WHERE estado IN ('pendente', 'em_voo', 'desconhecida')"
            ),
            {
                "m": MOTIVO_DA_RESTAURACAO,
                "agora": agora,
                "prazo": agora + limites.prazo_de_reconciliacao,
                "carencia": agora + carencia,
            },
        ).rowcount
        tx.execute(
            text(
                f"UPDATE {_TABELA} SET saida_incerta = true, atualizada_em = now() "
                "WHERE estado = 'escalada'"
            )
        )
        span.definir_atributo("fizzit.itens", marcadas)
        return int(marcadas)


def prender_restauracao(tx: Connection, modulo: str) -> None:
    """O módulo tem o que resolver antes de a conta ser liberada. Repetir não muda nada.

    Chame na transação de `iniciar_restauracao`. Vale para um módulo de camada acima, que este não
    consulta: enquanto a pendência existe, `concluir_restauracao` recusa.
    """
    restauracao_em_curso(tx)
    if CODIGO.fullmatch(modulo) is None:
        raise ValueError("módulo fora do formato [a-z_]")
    tx.execute(
        text(
            f"INSERT INTO {_PENDENCIA} (tenant_id, modulo) VALUES (:c, :m) ON CONFLICT DO NOTHING"
        ),
        {"c": conta_da_transacao(tx), "m": modulo},
    )


def soltar_restauracao(tx: Connection, modulo: str) -> None:
    """O módulo resolveu o que prendia a restauração."""
    tx.execute(
        text(f"DELETE FROM {_PENDENCIA} WHERE tenant_id = :c AND modulo = :m"),
        {"c": conta_da_transacao(tx), "m": modulo},
    )


def situacao_da_restauracao(tx: Connection) -> SituacaoDaRestauracao:
    """Em que ponto a restauração da conta está (leitura)."""
    return SituacaoDaRestauracao(
        em_curso=_motivo_da_trava(tx) == MOTIVO_DA_RESTAURACAO,
        a_reconciliar=_contar(tx, "desconhecida"),
        escaladas=_contar(tx, "escalada"),
    )


def concluir_restauracao(tx: Connection, reaplicadas: ExclusoesReaplicadas) -> RestauracaoConcluida:
    """Solta a trava da conta, se a restauração está pronta; senão levanta e nada muda.

    Exige, nesta ordem: restauração em curso (`RestauracaoNaoIniciada`), recibo da reaplicação
    do diário **desta** conta e **desta** restauração (`ExclusoesNaoReaplicadas`), nenhum item
    ainda desconhecido pela restauração e nenhum módulo com pendência (`ReconciliacaoPendente`).
    Item escalado não bloqueia: ele não é elegível a envio e já gerou alerta; uma pessoa decide,
    e `RestauracaoConcluida.escaladas` conta quantos são. Na mesma transação o banco passa a
    conhecer a geração do diário que a reaplicação abriu, e volta a poder publicar exclusões.
    """
    conta = conta_da_transacao(tx)
    with iniciar_span(
        "efeitos.restauracao_concluir",
        {"fizzit.modulo": "efeitos", "fizzit.etapa": "restore", "fizzit.tenant": conta},
    ):
        serializar_restauracao(tx)
        restauracao = restauracao_em_curso(tx)
        if not isinstance(reaplicadas, ExclusoesReaplicadas) or reaplicadas.conta != conta:
            raise ExclusoesNaoReaplicadas("falta o recibo da reaplicação do diário desta conta")
        if reaplicadas.restauracao != restauracao:
            raise ExclusoesNaoReaplicadas("o recibo é de outra restauração: reaplique o diário")
        presa = tx.execute(text(f"SELECT count(*) FROM {_PENDENCIA}")).scalar_one()
        pendentes = _contar(tx, "desconhecida") + int(presa)
        if pendentes:
            raise ReconciliacaoPendente(pendentes)
        escaladas = _contar(tx, "escalada")
        # Só a trava da restauração: `DELETE` condicional, nunca a de outro motivo.
        solta = tx.execute(
            text(f"DELETE FROM {_TRAVA} WHERE tenant_id = :c AND motivo = :m RETURNING 1"),
            {"c": conta, "m": MOTIVO_DA_RESTAURACAO},
        ).first()
        if solta is None:
            raise RestauracaoNaoIniciada("a trava da conta não é da restauração")
        tx.execute(
            text(
                f"INSERT INTO {_MARCA} (tenant_id, marca, geracao_do_diario) VALUES (:c, 0, :g) "
                "ON CONFLICT (tenant_id) DO UPDATE "
                "SET geracao_do_diario = excluded.geracao_do_diario"
            ),
            {"c": conta, "g": restauracao},
        )
        return RestauracaoConcluida(
            conta=conta, escaladas=escaladas, exclusoes_reaplicadas=reaplicadas.total
        )
