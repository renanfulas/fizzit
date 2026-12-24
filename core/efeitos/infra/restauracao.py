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
3. `reaplicar_exclusoes(...)` (em `diario.py`, fora de transação) devolve o recibo.
4. `concluir_restauracao(tx, recibo)` solta a trava, se e só se não resta item a reconciliar e há
   recibo do diário desta conta.

O item que a restauração marca é reconhecido pela coluna `motivo`, que o despachante preserva
enquanto o item segue desconhecido e que nenhum caminho de volta a `pendente` aceita.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Protocol

from sqlalchemy import Connection, text

from core.base.api import conta_da_transacao
from core.efeitos.dominio.modelos import LimitesDoDespacho
from core.efeitos.dominio.restauracao import (
    MOTIVO_DA_RESTAURACAO,
    MOTIVOS_DA_RESTAURACAO,
    EntradaDeExclusao,
    ExclusoesNaoReaplicadas,
    ExclusoesReaplicadas,
    ReconciliacaoPendente,
    RestauracaoConcluida,
    RestauracaoNaoIniciada,
    SituacaoDaRestauracao,
    TravaDeOutroMotivo,
)
from core.observabilidade.api import iniciar_span

_TABELA = "core.efeitos_operacao"
_TRAVA = "core.efeitos_trava"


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


def _contar(tx: Connection, estados: str, motivos: tuple[str, ...]) -> int:
    marcadores = ", ".join(f":m{i}" for i in range(len(motivos)))
    return int(
        tx.execute(
            text(
                f"SELECT count(*) FROM {_TABELA} "
                f"WHERE estado IN ({estados}) AND motivo IN ({marcadores})"
            ),
            {f"m{i}": motivo for i, motivo in enumerate(motivos)},
        ).scalar_one()
    )


def _a_reconciliar(tx: Connection) -> int:
    # Desconhecido pela restauração e ainda não lido. `pendente` e `em_voo` não deveriam ter o
    # motivo da restauração (nenhum caminho os devolve a esses estados); se um dia tiverem, a
    # conta fica presa em vez de liberar um envio.
    return _contar(tx, "'pendente', 'em_voo', 'desconhecida'", (MOTIVO_DA_RESTAURACAO,))


def _escaladas(tx: Connection) -> int:
    return _contar(tx, "'escalada'", MOTIVOS_DA_RESTAURACAO)


def iniciar_restauracao(tx: Connection, *, agora: datetime, limites: LimitesDoDespacho) -> int:
    """Começa a restauração da conta da transação e devolve quantos itens ficaram desconhecidos.

    Trava os envios da conta com o motivo reservado e põe em `desconhecida`, com o motivo
    `restauracao`, todo item em `pendente`, `em_voo` ou `desconhecida`: o banco restaurado não sabe
    o que os provedores viram depois do ponto, e reenviar às cegas repetiria o efeito (critério 4).
    `aceita`, `falhou`, `bloqueada` e `escalada` ficam como estão. Os prazos recomeçam em `agora`:
    os do banco restaurado são do passado e escalariam o item antes da primeira leitura. A
    carência da primeira leitura é a maior entre `carencia` e `em_voo`: uma chamada do processo
    antigo ainda pode chegar ao provedor, e `NAO_EFETIVADO` lido antes dela não vale.

    Idempotente: com a restauração já iniciada, não muda nada e devolve 0 (o que foi marcado fica
    marcado, e a operação registrada depois, durante a trava, segue `pendente`). Conta que já tem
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
        tx.execute(
            text("SELECT pg_advisory_xact_lock(hashtextextended(:k, 0))"),
            {"k": f"fizzit:efeitos:restauracao:{conta}"},
        )
        atual = _motivo_da_trava(tx)
        if atual == MOTIVO_DA_RESTAURACAO:
            span.definir_atributo("fizzit.itens", 0)
            return 0
        if atual is not None:
            raise TravaDeOutroMotivo(conta, atual)
        # Sem sobrescrever: se outra conexão travou a conta entre a leitura e a gravação, a
        # trava dela vale e a restauração recusa, em vez de trocar o motivo em silêncio.
        criada = tx.execute(
            text(
                f"INSERT INTO {_TRAVA} (tenant_id, motivo) VALUES (:c, :m) "
                "ON CONFLICT (tenant_id) DO NOTHING RETURNING 1"
            ),
            {"c": conta, "m": MOTIVO_DA_RESTAURACAO},
        ).first()
        if criada is None:
            raise TravaDeOutroMotivo(conta, _motivo_da_trava(tx))
        carencia = max(limites.carencia or limites.espera, limites.em_voo)
        marcadas = tx.execute(
            text(
                f"UPDATE {_TABELA} SET estado = 'desconhecida', motivo = :m, "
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
        span.definir_atributo("fizzit.itens", marcadas)
        return int(marcadas)


def situacao_da_restauracao(tx: Connection) -> SituacaoDaRestauracao:
    """Em que ponto a restauração da conta está (leitura)."""
    return SituacaoDaRestauracao(
        em_curso=_motivo_da_trava(tx) == MOTIVO_DA_RESTAURACAO,
        a_reconciliar=_a_reconciliar(tx),
        escaladas=_escaladas(tx),
    )


def concluir_restauracao(tx: Connection, reaplicadas: ExclusoesReaplicadas) -> RestauracaoConcluida:
    """Solta a trava da conta, se a restauração está pronta; senão levanta e nada muda.

    Exige, nesta ordem: restauração em curso (`RestauracaoNaoIniciada`), recibo da reaplicação do
    diário **desta** conta (`ExclusoesNaoReaplicadas`) e nenhum item ainda desconhecido pela
    restauração (`ReconciliacaoPendente`). Item escalado não bloqueia: ele não é elegível a envio e
    já gerou alerta; uma pessoa decide, e `RestauracaoConcluida.escaladas` conta quantos são.
    """
    conta = conta_da_transacao(tx)
    with iniciar_span(
        "efeitos.restauracao_concluir",
        {"fizzit.modulo": "efeitos", "fizzit.etapa": "restore", "fizzit.tenant": conta},
    ):
        tx.execute(
            text("SELECT pg_advisory_xact_lock(hashtextextended(:k, 0))"),
            {"k": f"fizzit:efeitos:restauracao:{conta}"},
        )
        if _motivo_da_trava(tx) != MOTIVO_DA_RESTAURACAO:
            raise RestauracaoNaoIniciada("a conta não está em restauração")
        if not isinstance(reaplicadas, ExclusoesReaplicadas) or reaplicadas.conta != conta:
            raise ExclusoesNaoReaplicadas("falta o recibo da reaplicação do diário desta conta")
        pendentes = _a_reconciliar(tx)
        if pendentes:
            raise ReconciliacaoPendente(pendentes)
        escaladas = _escaladas(tx)
        # Só a trava da restauração: `DELETE` condicional, nunca a de outro motivo.
        solta = tx.execute(
            text(f"DELETE FROM {_TRAVA} WHERE tenant_id = :c AND motivo = :m RETURNING 1"),
            {"c": conta, "m": MOTIVO_DA_RESTAURACAO},
        ).first()
        if solta is None:
            raise RestauracaoNaoIniciada("a trava da conta não é da restauração")
        return RestauracaoConcluida(
            conta=conta, escaladas=escaladas, exclusoes_reaplicadas=reaplicadas.total
        )
