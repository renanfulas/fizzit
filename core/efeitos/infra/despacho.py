"""Despachante da outbox: admissão curta, rede sem transação, conclusão curta (ADR-50, ADR-68,
ADR-79, ADR-89).

O worker do `bootstrap/` chama, a cada volta e por conta: `admitir(tx)` numa transação curta que
ele confirma; `executar(tentativa)` para cada tentativa, sem transação nem conexão; e
`concluir(tx, tentativa, desfecho)` noutra transação curta. O despachante não guarda conexão,
engine nem trava entre as chamadas.

Garantias:

- Admissão serializada por conta com trava consultiva de transação (`pg_try_advisory_xact_lock`):
  um segundo despachante na mesma conta, ao mesmo tempo, não admite nada nessa volta. Assim a
  cabeça da fila de cada destinatário é lida com o estado confirmado e nunca há duas tentativas em
  voo para o mesmo destinatário. A trava some no commit, antes da rede.
- Cada tentativa tem um id próprio gravado na linha; a conclusão só vale para a tentativa vigente.
  Conclusão tardia (despachante que caiu ou atrasou) não muda nada.
- Tempo esgotado, exceção desconhecida e tentativa em voo com prazo vencido viram resultado
  desconhecido, reconciliado por leitura com a mesma chave antes de qualquer reenvio. Leitura
  indeterminada segue tentando até o prazo; vencido, a operação escala e a fila segue, sem reenvio
  (ADR-96, condição 1).
- Toda chamada ao provedor roda numa thread de um pool com teto, com tempo-limite (ADR-06).
  Estourou: a chamada é abandonada (segue na thread) e o envio vira resultado desconhecido. Duas
  proteções dependem desse registro, que vale **só para este `Despachante`, no mesmo processo**
  (outro despachante ou processo não enxerga a chamada; vale o prazo em voo do provedor):
  - envio abandonado que ainda não terminou: a leitura `NAO_EFETIVADO` da mesma operação vale como
    indeterminada e o mesmo envio não é chamado de novo, senão um provedor pendurado além do
    prazo e da carência duplicaria o efeito (critério 4; provedor que não deduplica, ADR-96). Quando
    a chamada termina, a leitura volta a valer; se ela não termina, a operação escala no prazo de
    reconciliação, com alerta;
  - vagas: teto global (`VAGAS_NO_PROVEDOR`) e teto por conta (`VAGAS_POR_CONTA`); a vaga só volta
    quando a chamada termina, inclusive a abandonada. Envio sem vaga por `prazo_sem_vaga` seguido
    escala com alerta (#158). Sem vaga nada é chamado: `NAO_TENTADO` com
    o alerta `pool_esgotado`, e a operação tenta de novo depois da espera sem ler antes.
- Alerta e span sem carga, id externo nem mensagem de erro do provedor (ADR-85). Nada aqui loga.
- Alerta durável (issue #63): `admitir` e `concluir` gravam o alerta em `core.efeitos_alerta` na
  mesma transação da transição, sem chamar o coletor. Depois do commit, o worker entrega em três
  passos: `reservar_alertas(tx)` curta, `entregar_alertas(alertas)` sem transação (chama o
  `alertar` injetado) e `confirmar_alertas(tx, entrega)` curta. O coletor nunca roda com
  transação ou trava abertas; exceção dele deixa o alerta pendente e visível, para reentrega com o
  mesmo `Alerta.id`, sem desfazer a transição.
"""

from __future__ import annotations

import contextvars
import threading
from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
from concurrent.futures import TimeoutError as FuturoTimeout
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from typing import Any, Protocol
from uuid import UUID, uuid4

from sqlalchemy import Connection, text

from contracts.canal import CODIGO_CONVERSA_DE_OUTRO_CONTATO
from contracts.status_de_entrega import StatusLido
from core.base.api import (
    ChaveDaConta,
    CifraIlegivel,
    conta_da_transacao,
    decifrar,
    exigir_chave_da_transacao,
    ponto_de_salvamento,
)
from core.efeitos.dominio.modelos import (
    MOTIVO_CONVERSA_MUDOU,
    REGISTRO_DA_MARCA_ILEGIVEL,
    SEM_REGISTRO_DA_MARCA,
    Alerta,
    AlertaGravado,
    ClasseDoEfeito,
    Conferencia,
    Desfecho,
    Efeito,
    EfeitoRecusado,
    EntregaDeAlertas,
    EstadoDaOperacao,
    LeituraDeStatus,
    LimitesDoDespacho,
    ModoDaTentativa,
    MotivoDoAlerta,
    Reconciliacao,
    Reconciliado,
    RefAgregado,
    Tentativa,
    TipoDeDesfecho,
    VencidosDaVigia,
    codigo_seguro,
    id_externo_fora_do_contrato,
    id_externo_valido,
)
from core.efeitos.dominio.restauracao import (
    MOTIVO_DA_RESTAURACAO,
    MOTIVO_NAO_EFETIVADO_NA_RESTAURACAO,
)
from core.efeitos.infra import acompanhamento
from core.efeitos.infra import alertas as alertas_duraveis
from core.efeitos.infra.repositorio import (
    TABELA,
    associado_da_carga,
    avancar_marca,
    efeitos_travados,
    marca_do_banco,
    precondicoes_da_linha,
)
from core.observabilidade.api import iniciar_span, retomar_contexto


class ProvedorDeEfeito(Protocol):
    """Porta do provedor com efeito, ligada pelo `bootstrap/` ao conector da conta."""

    def executar(self, efeito: Efeito) -> str:
        """Faz o efeito e devolve o id externo.

        Levanta `EfeitoDesconhecido` no tempo esgotado, `EfeitoRecusado` quando nada saiu. O
        tempo-limite de rede tem de terminar antes de `efeito.prazo` com folga (na prática, menor
        que `LimitesDoDespacho.em_voo` menos a margem do relógio entre processos); passado o
        prazo, outro despachante pode reconciliar e reenviar. Chamada abandonada pelo tempo-limite
        do despachante pode seguir na rede até esse prazo; por isso a carência da leitura conta
        do prazo da tentativa. Se o provedor descumprir isto e a chamada seguir além do prazo, o
        mesmo despachante não confia em `NAO_EFETIVADO` nem repete o envio enquanto ela não
        terminar; outro despachante ou processo não enxerga a chamada.
        """
        ...

    def reconciliar(self, efeito: Efeito) -> Reconciliado:
        """Lê no provedor, sem efeito, se a operação com esta chave saiu."""
        ...


class LeitorDeStatusDoEfeito(Protocol):
    """Porta de leitura do status de entrega, ligada pelo `bootstrap/` ao conector (ADR-116)."""

    def ler_status(self, efeito: Efeito, id_externo: str) -> StatusLido:
        """Sem efeito. Com `id_externo` do aceite e a carga registrada, o que o provedor diz agora;
        `indeterminado` quando não deu para saber."""
        ...


class ConferenteDePrecondicoes(Protocol):
    """Dono do agregado (camada acima), ligado pelo `bootstrap/` (ADR-68).

    Confere, na transação recebida e com trava da linha do agregado, a versão do estado, a
    revisão e as precondições registradas. Para operação `conversacional`, também compara
    `versao_controle` com a versão de controle atual da conversa: tomada por humano invalida a
    mensagem do bot (ADR-54, ADR-58). O `transacional` não carrega nem confere versão de
    controle. Exceção aqui não barra a operação: ela recua e tenta de novo, com alerta.
    """

    def conferir(self, tx: Connection, conferencia: Conferencia) -> str | None:
        """`None` se as precondições valem na transação de admissão; senão o motivo curto."""
        ...


class RefazResposta(Protocol):
    """Dono da resposta (camada acima), ligado pelo `bootstrap/` (ADR-110).

    Chamado na transação que encerra, sem envio, a operação conversacional recusada porque a
    conversa mudou: o que ele grava confirma ou cai junto com o encerramento. Não registra a
    resposta nova: só devolve as mensagens a quem decide.
    """

    def refazer(self, tx: Connection, origem: str) -> bool:
        """`True` se cuidou da operação de `origem`. `False` ou exceção: sai o alerta `recusado`.
        Na exceção, o que ele gravou é desfeito."""
        ...


MODULO_DOS_ALERTAS = alertas_duraveis.MODULO_DE_EFEITOS
_ATIVOS = "('pendente', 'em_voo', 'desconhecida')"
_LINHA = (
    "id, acao, classe, agregado_tipo, agregado_id, revisao, versao, precondicoes, "
    "versao_controle, destinatario, sequencia, chave_idempotencia, estado, tentativa_id, "
    "em_voo_ate, proxima_em, carga_cifrada, traceparent"
)

# Pode sair agora: sem tentativa em voo, espera cumprida, e envio só se a conta não está travada
# (a leitura de reconciliação segue durante a trava). `_elegivel` repete a regra em Python.
_ELEGIVEL = (
    "tentativa_id IS NULL AND (proxima_em IS NULL OR proxima_em <= :agora) "
    "AND (estado = 'desconhecida' OR (estado = 'pendente' AND NOT :travada))"
)


VAGAS_NO_PROVEDOR = 32
"""Teto de chamadas simultâneas ao provedor por `Despachante`, de todas as contas, inclusive as
abandonadas pelo tempo-limite que ainda não terminaram."""

VAGAS_POR_CONTA = VAGAS_NO_PROVEDOR // 4
"""Teto por conta, abaixo do global (ADR-06, vizinho barulhento): um conector pendurado numa conta
prende no máximo estas vagas e nunca o pool inteiro. Um quarto do pool é um padrão conservador,
**a confirmar** com a carga medida (ADR-70); o worker que chama `executar` a partir de uma conta
em paralelo acima disto recebe `NAO_TENTADO` (`pool_esgotado`) e tenta de novo depois da espera."""


class _Abandonada(TimeoutError):
    """O despachante desistiu da chamada, que segue numa thread."""


class _SemVaga(Exception):
    """Nenhuma vaga (da conta ou do pool) para chamar o provedor: nada foi chamado."""


class _Vagas:
    """Vagas de chamada ao provedor: teto global e teto por conta, sem bloquear.

    Uma vaga fica tomada até a chamada **terminar**, inclusive a abandonada pelo tempo-limite; por
    isso a conta com chamadas penduradas só consome a cota dela e não o pool inteiro. `tomar`
    devolve falso na hora quando a conta ou o pool estão cheios.
    """

    def __init__(self, total: int, por_conta: int) -> None:
        self._total = total
        self._por_conta = por_conta
        self._trava = threading.Lock()
        self._em_uso = 0
        self._da_conta: dict[str, int] = {}

    def tomar(self, conta: str) -> bool:
        with self._trava:
            usadas = self._da_conta.get(conta, 0)
            if self._em_uso >= self._total or usadas >= self._por_conta:
                return False
            self._em_uso += 1
            self._da_conta[conta] = usadas + 1
            return True

    def devolver(self, conta: str) -> None:
        with self._trava:
            self._em_uso -= 1
            restantes = self._da_conta[conta] - 1
            if restantes:
                self._da_conta[conta] = restantes
            else:
                del self._da_conta[conta]  # o dicionário não cresce com as contas que passaram


class _Abortar(Exception):
    """A chave da conta não abre o que ela cifrou: a volta para sem mudar operação."""


@dataclass
class _Volta:
    conta: str
    agora: datetime
    chave: ChaveDaConta
    alertas: list[Alerta]
    chave_ok: bool = False


def _banco_atrasado(no_banco: int, externa: int) -> bool:
    if externa == REGISTRO_DA_MARCA_ILEGIVEL:
        return True
    if externa == SEM_REGISTRO_DA_MARCA:
        return no_banco > 0
    return no_banco < externa


class Despachante:
    """Despacha as operações registradas; ver o docstring do módulo.

    `chaves(conta)` devolve a chave da conta e **não pode fazer I/O** (rede, cofre remoto, disco):
    é chamada com a transação de admissão aberta e a trava da conta tomada. O `bootstrap/` resolve
    as chaves antes e entrega um dicionário em memória. Chave que falha, ou que é de outra conta,
    é erro de infraestrutura: a volta termina sem mudar nenhuma operação, com o alerta
    `chave_indisponivel`.

    **Instância única:** o worker mantém um só `Despachante` por processo, para todas as contas. O
    registro de envios abandonados (#132) e as vagas do pool (#133) vivem na instância: recriá-lo
    por volta ou por conta apaga a proteção contra reenvio duplicado. O paralelismo de `executar`
    por conta fica em no máximo `VAGAS_POR_CONTA`, senão o excedente vira `pool_esgotado`.

    `refaz` cuida da resposta recusada porque a conversa mudou. Sem ele, ela alerta `recusado`.

    `alertar(alerta)` é o coletor (destino externo do alerta). Só é chamado por
    `entregar_alertas`, fora de transação; nunca por `admitir` nem por `concluir`.
    `alertas_nao_entregues` conta as entregas que falharam neste processo (o estado durável está
    em `listar_alertas_pendentes`).
    """

    def __init__(
        self,
        *,
        provedor: ProvedorDeEfeito,
        conferente: ConferenteDePrecondicoes,
        chaves: Callable[[str], ChaveDaConta],
        alertar: Callable[[Alerta], None],
        relogio: Callable[[], datetime],
        limites: LimitesDoDespacho,
        refaz: RefazResposta | None = None,
        leitor_de_status: LeitorDeStatusDoEfeito | None = None,
    ) -> None:
        if not isinstance(limites, LimitesDoDespacho):
            raise TypeError("limites precisa ser LimitesDoDespacho")
        if limites.acompanhamento is not None and leitor_de_status is None:
            raise ValueError("acompanhamento de status exige leitor_de_status")
        self._leitor_de_status = leitor_de_status
        self._vencidos_da_vigia = VencidosDaVigia()
        self._provedor = provedor
        self._conferente = conferente
        self._chaves = chaves
        self._alertar = alertar
        self._relogio = relogio
        self._limites = limites
        self._refaz = refaz
        self.alertas_nao_entregues = 0
        # Pool compartilhado com teto de threads: chamada abandonada segura a vaga até terminar,
        # com teto também por conta para que uma conta não prenda as vagas das outras (ADR-06).
        self._pool = ThreadPoolExecutor(
            max_workers=VAGAS_NO_PROVEDOR, thread_name_prefix="efeitos-provedor"
        )
        self._vagas = _Vagas(VAGAS_NO_PROVEDOR, VAGAS_POR_CONTA)
        # Envios abandonados pelo tempo-limite cuja chamada ainda não terminou, por operação. Só
        # deste processo e deste despachante: não é estado durável.
        self._trava_abandonadas = threading.Lock()
        self._abandonadas: dict[UUID, set[Future[Any]]] = {}

    @property
    def envios_abandonados(self) -> int:
        """Quantos envios abandonados pelo tempo-limite ainda têm a chamada viva, neste processo.

        Sinal de provedor pendurado (candidato a métrica do worker): enquanto for maior que zero,
        a leitura `NAO_EFETIVADO` dessas operações vale como indeterminada.
        """
        with self._trava_abandonadas:
            return sum(1 for futuros in self._abandonadas.values() for f in futuros if not f.done())

    def _envio_abandonado_vivo(self, operacao_id: UUID) -> bool:
        with self._trava_abandonadas:
            return any(not f.done() for f in self._abandonadas.get(operacao_id, ()))

    def _guardar_abandonada(self, operacao_id: UUID, futuro: Future[Any]) -> None:
        with self._trava_abandonadas:
            self._abandonadas.setdefault(operacao_id, set()).add(futuro)
        # Fora da trava: se a chamada já terminou, o callback roda aqui mesmo e esquece o registro.
        futuro.add_done_callback(lambda f: self._esquecer(operacao_id, f))

    def _esquecer(self, operacao_id: UUID, futuro: Future[Any]) -> None:
        with self._trava_abandonadas:
            pendentes = self._abandonadas.get(operacao_id)
            if pendentes is None:
                return
            pendentes.discard(futuro)
            if not pendentes:
                del self._abandonadas[operacao_id]

    # -- relógio e alertas --------------------------------------------------------------------

    def _agora(self) -> datetime:
        agora = self._relogio()
        if not isinstance(agora, datetime) or agora.utcoffset() != timedelta(0):
            raise ValueError("o relógio precisa devolver data em UTC")
        return agora

    def _gravar_alertas(self, tx: Connection, alertas: list[Alerta], agora: datetime) -> None:
        # Na transação da transição: desfeita, o alerta some junto; confirmada, ele fica
        # pendente até ser entregue. O coletor não é chamado aqui (ADR-89). O alerta da conta
        # (sem operação) respeita a janela de silêncio: não cresce uma linha por volta.
        for alerta in alertas:
            silencio = self._limites.silencio_da_conta if alerta.operacao_id is None else None
            alertas_duraveis.registrar_alerta(
                tx,
                modulo=MODULO_DOS_ALERTAS,
                motivo=alerta.motivo.value,
                referencia=alerta.operacao_id,
                acao=alerta.acao,
                classe=alerta.classe,
                agora=agora,
                silencio=silencio,
            )

    # -- entrega dos alertas, depois do commit --------------------------------------------------

    def reservar_alertas(self, tx: Connection) -> list[Alerta]:
        """Transação curta: reserva até `lote` alertas pendentes da conta pelo prazo `em_voo`."""
        reservados = alertas_duraveis.reservar_alertas(
            tx,
            modulo=MODULO_DOS_ALERTAS,
            agora=self._agora(),
            reserva=self._limites.em_voo,
            limite=self._limites.lote,
        )
        return [self._alerta_gravado(gravado) for gravado in reservados]

    def entregar_alertas(self, alertas: list[Alerta]) -> EntregaDeAlertas:
        """Sem transação nem conexão: chama o coletor para cada alerta reservado.

        Exceção do coletor não decide nada: o alerta segue pendente (adiado por `espera`) e a
        falha conta em `alertas_nao_entregues`. A mensagem da exceção é descartada.
        """
        entrega = alertas_duraveis.entregar_alertas(alertas, self._alertar, id_de=_id_do_alerta)
        self.alertas_nao_entregues += len(entrega.falhos)
        return entrega

    def confirmar_alertas(self, tx: Connection, entrega: EntregaDeAlertas) -> None:
        """Transação curta: grava os entregues (idempotente), adia os que falharam e devolve
        à fila, sem contar tentativa, os que o disjuntor não tentou."""
        alertas_duraveis.confirmar_alertas(
            tx,
            entrega,
            modulo=MODULO_DOS_ALERTAS,
            agora=self._agora(),
            espera=self._limites.espera,
        )

    @staticmethod
    def _alerta_gravado(gravado: AlertaGravado) -> Alerta:
        # Uma linha fora do catálogo (gravada à mão, motivo renomeado num deploy) não pode
        # derrubar a entrega da conta: vai como `motivo_desconhecido`, com o mesmo id.
        try:
            motivo = MotivoDoAlerta(gravado.motivo)
        except ValueError:
            motivo = MotivoDoAlerta.MOTIVO_DESCONHECIDO
        return Alerta(
            motivo=motivo,
            conta=gravado.conta,
            operacao_id=gravado.referencia,
            acao=gravado.acao,
            classe=gravado.classe,
            id=gravado.id,
        )

    @staticmethod
    def _alerta_da_conta(motivo: MotivoDoAlerta, conta: str) -> Alerta:
        return Alerta(motivo=motivo, conta=conta, operacao_id=None, acao=None, classe=None)

    @staticmethod
    def _alerta(motivo: MotivoDoAlerta, conta: str, linha: Any) -> Alerta:
        return Alerta(
            motivo=motivo,
            conta=conta,
            operacao_id=linha.id,
            acao=linha.acao,
            classe=ClasseDoEfeito(linha.classe),
        )

    # -- admissão -----------------------------------------------------------------------------

    def admitir(self, tx: Connection, *, marca_externa: int | None = None) -> list[Tentativa]:
        """Admite até `lote` tentativas da conta da transação; uma em voo por destinatário.

        `marca_externa` é a marca da conta guardada fora do banco (#137, B2), ou
        `SEM_REGISTRO_DA_MARCA`. Banco atrás dela voltou no tempo: a volta só lê, como na trava, e
        alerta `marca_do_banco_divergente`. Admitido um envio, a marca do banco avança e vai em
        `Tentativa.marca`; quem chama grava esse valor fora **depois** do commit e **antes** de
        executar. `None` desliga a conferência (testes do kernel).
        """
        conta = conta_da_transacao(tx)
        agora = self._agora()
        try:
            chave = self._chaves(conta)
            exigir_chave_da_transacao(tx, chave)
        except Exception:  # noqa: BLE001 - qualquer falha da chave aborta a volta
            # Nenhuma operação muda; só o alerta da conta é gravado (um enquanto não entregue).
            self._gravar_alertas(
                tx, [self._alerta_da_conta(MotivoDoAlerta.CHAVE_INDISPONIVEL, conta)], agora
            )
            return []
        livre = tx.execute(
            text("SELECT pg_try_advisory_xact_lock(hashtextextended(:k, 0))"),
            {"k": f"fizzit:efeitos:admissao:{conta}"},
        ).scalar_one()
        if not livre:
            return []
        volta = _Volta(conta=conta, agora=agora, chave=chave, alertas=[])
        self._vencer_em_voo(tx, conta, agora, volta.alertas)
        self._escalar(tx, conta, agora, volta.alertas)
        atrasado = marca_externa is not None and _banco_atrasado(marca_do_banco(tx), marca_externa)
        if atrasado and marca_externa != REGISTRO_DA_MARCA_ILEGIVEL:
            volta.alertas.append(self._alerta_da_conta(MotivoDoAlerta.MARCA_DIVERGENTE, conta))
        travada = atrasado or efeitos_travados(tx)
        tentativas: list[Tentativa] = []
        candidatas = self._cabecas(tx, agora, travada)
        try:
            while candidatas and len(tentativas) < self._limites.lote:
                linha = candidatas.pop(0)
                if not self._elegivel(linha, agora, travada):
                    continue
                tentativa, terminou = self._admitir_linha(tx, linha, volta)
                if tentativa is not None:
                    tentativas.append(tentativa)
                elif terminou and linha.destinatario is not None:
                    # A operação barrada terminou: a fila do destinatário segue nesta volta.
                    proxima = self._cabeca_do_destinatario(tx, linha.destinatario)
                    if proxima is not None:
                        candidatas.insert(0, proxima)
        except _Abortar:
            # Sem tentativa admitida (nenhuma carga abriu), nada mais muda nesta volta.
            volta.alertas.append(self._alerta_da_conta(MotivoDoAlerta.CHAVE_INDISPONIVEL, conta))
            self._gravar_alertas(tx, volta.alertas, agora)
            return []
        if marca_externa is not None and any(t.modo is ModoDaTentativa.ENVIAR for t in tentativas):
            marca = avancar_marca(tx)
            tentativas = [
                replace(t, marca=marca) if t.modo is ModoDaTentativa.ENVIAR else t
                for t in tentativas
            ]
        self._gravar_alertas(tx, volta.alertas, agora)
        return tentativas

    def _vencer_em_voo(
        self, tx: Connection, conta: str, agora: datetime, alertas: list[Alerta]
    ) -> None:
        # Tentativa cujo prazo em voo venceu (despachante caiu): envio vira resultado desconhecido;
        # leitura vencida só libera a operação para ler de novo.
        vencidas = tx.execute(
            text(
                "WITH vencidas AS ("
                f"  SELECT id, tentativa_modo FROM {TABELA} "
                "   WHERE tentativa_id IS NOT NULL AND em_voo_ate <= :agora FOR UPDATE"
                f") UPDATE {TABELA} o SET estado = 'desconhecida', "
                "prazo_de_reconciliacao = coalesce(o.prazo_de_reconciliacao, :prazo), "
                "proxima_em = :carencia, carencia_ate = CASE WHEN vencidas.tentativa_modo = "
                "'enviar' THEN :carencia ELSE o.carencia_ate END, "
                "tentativa_id = NULL, tentativa_modo = NULL, "
                "em_voo_ate = NULL, sem_vaga_desde = NULL, atualizada_em = now() "
                "FROM vencidas WHERE o.id = vencidas.id "
                "RETURNING o.id, o.acao, o.classe, vencidas.tentativa_modo AS modo"
            ),
            {
                "agora": agora,
                "prazo": agora + self._limites.prazo_de_reconciliacao,
                "carencia": agora + (self._limites.carencia or self._limites.espera),
            },
        ).all()
        for linha in sorted(vencidas, key=lambda v: v.id):
            if linha.modo == ModoDaTentativa.ENVIAR.value:
                alertas.append(self._alerta(MotivoDoAlerta.RESULTADO_DESCONHECIDO, conta, linha))

    def _escalar(self, tx: Connection, conta: str, agora: datetime, alertas: list[Alerta]) -> None:
        # Prazo de reconciliação vencido sem leitura confiável: escala, nunca reenvia, e a fila do
        # destinatário segue (ADR-79).
        escaladas = tx.execute(
            text(
                f"UPDATE {TABELA} SET estado = 'escalada', proxima_em = NULL, "
                "atualizada_em = now() WHERE estado = 'desconhecida' AND tentativa_id IS NULL "
                "AND prazo_de_reconciliacao <= :agora RETURNING id, acao, classe"
            ),
            {"agora": agora},
        ).all()
        for linha in sorted(escaladas, key=lambda e: e.id):
            alertas.append(self._alerta(MotivoDoAlerta.PRAZO_DE_RECONCILIACAO, conta, linha))

    def _cabecas(self, tx: Connection, agora: datetime, travada: bool) -> list[Any]:
        # A cabeça de cada destinatário é a operação de menor sequência ainda não terminada; as
        # sem destinatário são independentes. A elegibilidade é filtrada no SQL, antes do LIMIT:
        # operações que esperam não podem ocupar o lote e esconder as que já podem sair. A operação
        # que uma pessoa reenviou volta com a sequência antiga e passa à frente da que já está em
        # voo: o destinatário com tentativa em aberto espera (ADR-79).
        parametros = {"agora": agora, "travada": travada, "lote": self._limites.lote}
        com_destino = tx.execute(
            text(
                f"SELECT * FROM (SELECT DISTINCT ON (destinatario) {_LINHA} FROM {TABELA} "
                f"WHERE destinatario IS NOT NULL AND estado IN {_ATIVOS} "
                f"ORDER BY destinatario, sequencia) cabeca WHERE {_ELEGIVEL} "
                f"AND NOT EXISTS (SELECT 1 FROM {TABELA} aberta "
                "WHERE aberta.destinatario = cabeca.destinatario "
                f"AND aberta.estado IN {_ATIVOS} AND aberta.tentativa_id IS NOT NULL) "
                "ORDER BY id LIMIT :lote"
            ),
            parametros,
        ).all()
        sem_destino = tx.execute(
            text(
                f"SELECT {_LINHA} FROM {TABELA} WHERE destinatario IS NULL "
                f"AND estado IN {_ATIVOS} AND {_ELEGIVEL} ORDER BY id LIMIT :lote"
            ),
            parametros,
        ).all()
        return sorted([*com_destino, *sem_destino], key=lambda linha: linha.id)

    def _cabeca_do_destinatario(self, tx: Connection, destinatario: UUID) -> Any:
        return tx.execute(
            text(
                f"SELECT {_LINHA} FROM {TABELA} WHERE destinatario = :d "
                f"AND estado IN {_ATIVOS} ORDER BY sequencia LIMIT 1"
            ),
            {"d": destinatario},
        ).first()

    @staticmethod
    def _elegivel(linha: Any, agora: datetime, travada: bool) -> bool:
        if linha.tentativa_id is not None:
            return False  # em voo (envio ou leitura) dentro do prazo
        if linha.proxima_em is not None and linha.proxima_em > agora:
            return False
        if linha.estado == EstadoDaOperacao.PENDENTE.value:
            return not travada  # travada, a conta registra e reconcilia, mas não envia
        return bool(linha.estado == EstadoDaOperacao.DESCONHECIDA.value)

    def _chave_confere(self, tx: Connection, chave: ChaveDaConta, exceto: UUID) -> bool:
        """A chave abre a carga de outra operação da conta? Sem outra, não dá para confirmar."""
        outra = tx.execute(
            text(
                f"SELECT id, carga_cifrada FROM {TABELA} "
                "WHERE id <> :i AND carga_cifrada IS NOT NULL ORDER BY id DESC LIMIT 1"
            ),
            {"i": exceto},
        ).first()
        if outra is None:
            return False
        try:
            decifrar(chave, bytes(outra.carga_cifrada), associado=associado_da_carga(outra.id))
        except CifraIlegivel:
            return False
        return True

    def _admitir_linha(
        self, tx: Connection, linha: Any, volta: _Volta
    ) -> tuple[Tentativa | None, bool]:
        """Devolve a tentativa admitida, ou `None` e se a operação terminou barrada."""
        conta, agora, alertas = volta.conta, volta.agora, volta.alertas
        if linha.estado == EstadoDaOperacao.PENDENTE.value:
            conferencia = Conferencia(
                conta=conta,
                operacao_id=linha.id,
                acao=linha.acao,
                classe=ClasseDoEfeito(linha.classe),
                agregado=RefAgregado(tipo=linha.agregado_tipo, id=linha.agregado_id),
                revisao=int(linha.revisao),
                versao=int(linha.versao),
                precondicoes=precondicoes_da_linha(linha),
                versao_controle=(
                    None if linha.versao_controle is None else int(linha.versao_controle)
                ),
            )
            try:
                # Ponto de salvamento: se o conferente falhar (inclusive com erro de SQL), só o
                # que ele fez é desfeito, e a transação da volta segue utilizável.
                with ponto_de_salvamento(tx):
                    motivo = self._conferente.conferir(tx, conferencia)
            except Exception:  # noqa: BLE001 - falha do conferente não decide a operação
                # Não admitida e não barrada: recua e tenta de novo depois da espera, com alerta;
                # as outras filas seguem.
                tx.execute(
                    text(
                        f"UPDATE {TABELA} SET proxima_em = :p, atualizada_em = now() "
                        "WHERE id = :i AND tentativa_id IS NULL"
                    ),
                    {"p": agora + self._limites.espera, "i": linha.id},
                )
                alertas.append(self._alerta(MotivoDoAlerta.CONFERENTE_INDISPONIVEL, conta, linha))
                return None, False
            if motivo is not None:
                self._terminar(
                    tx, linha, EstadoDaOperacao.BLOQUEADA, motivo, "precondicao_invalida"
                )
                alertas.append(self._alerta(MotivoDoAlerta.PRECONDICAO_INVALIDA, conta, linha))
                return None, True
            modo = ModoDaTentativa.ENVIAR
        else:
            modo = ModoDaTentativa.RECONCILIAR
        try:
            carga = decifrar(
                volta.chave, bytes(linha.carga_cifrada), associado=associado_da_carga(linha.id)
            )
        except CifraIlegivel:
            # Só é defeito do cifrado desta linha se a mesma chave abre outra carga da conta;
            # senão é a chave (infraestrutura) e nada é marcado.
            if not volta.chave_ok and not self._chave_confere(tx, volta.chave, linha.id):
                raise _Abortar from None
            volta.chave_ok = True
            if modo is ModoDaTentativa.RECONCILIAR:
                return None, False  # segue desconhecida até o prazo, e então escala
            self._terminar(tx, linha, EstadoDaOperacao.FALHOU, "carga_ilegivel", "carga_ilegivel")
            alertas.append(self._alerta(MotivoDoAlerta.RECUSADO, conta, linha))
            return None, True
        volta.chave_ok = True
        tentativa_id = uuid4()
        novo_estado = (
            EstadoDaOperacao.EM_VOO
            if modo is ModoDaTentativa.ENVIAR
            else EstadoDaOperacao(linha.estado)
        )
        admitida = tx.execute(
            text(
                f"UPDATE {TABELA} SET estado = :novo, tentativa_id = :t, tentativa_modo = :m, "
                "em_voo_ate = :ate, proxima_em = NULL, atualizada_em = now() "
                "WHERE id = :i AND estado = :atual AND tentativa_id IS NULL"
            ),
            {
                "novo": novo_estado.value,
                "t": tentativa_id,
                "m": modo.value,
                "ate": agora + self._limites.em_voo,
                "i": linha.id,
                "atual": linha.estado,
            },
        )
        if admitida.rowcount != 1:
            return None, False
        return (
            Tentativa(
                conta=conta,
                operacao_id=linha.id,
                destinatario=linha.destinatario,
                modo=modo,
                tentativa_id=tentativa_id,
                acao=linha.acao,
                chave_idempotencia=linha.chave_idempotencia,
                prazo=agora + self._limites.em_voo,
                carga=carga,
                traceparent=linha.traceparent,
            ),
            False,
        )

    @staticmethod
    def _terminar(
        tx: Connection, linha: Any, estado: EstadoDaOperacao, motivo: object, padrao: str
    ) -> None:
        tx.execute(
            text(
                f"UPDATE {TABELA} SET estado = :e, motivo = :m, proxima_em = NULL, "
                "atualizada_em = now() WHERE id = :i AND tentativa_id IS NULL"
            ),
            {"e": estado.value, "m": codigo_seguro(motivo, padrao), "i": linha.id},
        )

    # -- rede, sem transação ------------------------------------------------------------------

    def executar(self, tentativa: Tentativa) -> Desfecho:
        """Chama o provedor fora de qualquer transação; só o tipo da exceção é considerado."""
        efeito = Efeito(
            conta=tentativa.conta,
            operacao_id=tentativa.operacao_id,
            acao=tentativa.acao,
            chave_idempotencia=tentativa.chave_idempotencia,
            destinatario=tentativa.destinatario,
            prazo=tentativa.prazo,
            carga=tentativa.carga,
        )
        enviar = tentativa.modo is ModoDaTentativa.ENVIAR
        if self._agora() >= tentativa.prazo:
            # Prazo em voo já vencido (worker atrasado): outro despachante pode estar com a
            # operação; não chama a rede.
            return Desfecho(tipo=TipoDeDesfecho.NAO_TENTADO)
        atributos = {
            "fizzit.modulo": "efeitos",
            "fizzit.etapa": "outbox" if enviar else "reconciliacao",
            "fizzit.operacao": "enviar" if enviar else "reconciliar",
            "fizzit.efeito_id": str(tentativa.operacao_id),
            "fizzit.tenant": tentativa.conta,
        }
        # O trace volta do que a outbox gravou, não de campo do cliente (ADR-85).
        with (
            retomar_contexto(tentativa.traceparent),
            iniciar_span("efeitos.executar", atributos) as span,
        ):
            desfecho = self._enviar(efeito) if enviar else self._ler(efeito)
            span.definir_atributo("fizzit.resultado", _resultado_do_span(desfecho))
        return desfecho

    def _com_tempo_limite[R](
        self, chamada: Callable[[Efeito], R], efeito: Efeito, *, envio: bool = False
    ) -> R:
        """Toda chamada ao provedor tem tempo-limite (ADR-06): `min(tempo_limite, em_voo / 2)`.

        Estourou: `_Abandonada` (um `TimeoutError`), que `_enviar` trata como resultado
        desconhecido e `_ler` como leitura indeterminada, sem nova tentativa no turno (reconciliar
        com a mesma chave, ADR-68). A chamada roda numa thread própria, com o contexto do trace; o
        que ela devolver depois do tempo-limite é descartado. Se a chamada terminou no instante do
        estouro, vale o que ela devolveu (inclusive `EfeitoRecusado`), nunca o estouro. Chamada de
        envio abandonada fica registrada até terminar (`_guardar_abandonada`).

        Sem vaga (da conta ou do pool), levanta `_SemVaga` antes de qualquer chamada.
        """
        limite = min(self._limites.tempo_limite, self._limites.em_voo / 2).total_seconds()
        conta = efeito.conta
        if not self._vagas.tomar(conta):
            raise _SemVaga  # nada foi chamado
        try:
            futuro = self._pool.submit(contextvars.copy_context().run, chamada, efeito)
        except BaseException:
            self._vagas.devolver(conta)
            raise
        futuro.add_done_callback(lambda _: self._vagas.devolver(conta))
        try:
            return futuro.result(timeout=limite)
        except FuturoTimeout:
            if futuro.done():
                # O tempo-limite e o fim da chamada se cruzaram, ou o `TimeoutError` é do próprio
                # provedor: o que a chamada devolveu (ou levantou) é o resultado real.
                return futuro.result()
            if envio:
                self._guardar_abandonada(efeito.operacao_id, futuro)
            raise _Abandonada from None

    def _enviar(self, efeito: Efeito) -> Desfecho:
        if self._envio_abandonado_vivo(efeito.operacao_id):
            # Defesa em profundidade: a chamada anterior desta operação ainda está na rede. Repetir
            # o envio duplicaria o efeito num provedor que não deduplica pela chave (critério 4);
            # fica como resultado desconhecido e a leitura decide quando ela terminar.
            return Desfecho(tipo=TipoDeDesfecho.DESCONHECIDO, chamada_em_curso=True)
        try:
            id_externo = self._com_tempo_limite(self._provedor.executar, efeito, envio=True)
        except EfeitoRecusado as recusa:
            return Desfecho(
                tipo=TipoDeDesfecho.RECUSADO,
                codigo=codigo_seguro(recusa.codigo, "recusado"),
                definitivo=recusa.definitivo is True,
            )
        except _SemVaga:
            # Nada foi chamado: é seguro repetir direto, sem ler antes.
            return Desfecho(tipo=TipoDeDesfecho.NAO_TENTADO, pool_esgotado=True)
        except _Abandonada:
            return Desfecho(tipo=TipoDeDesfecho.DESCONHECIDO, chamada_em_curso=True)
        except Exception:  # noqa: BLE001 - qualquer outra falha é resultado desconhecido
            return Desfecho(tipo=TipoDeDesfecho.DESCONHECIDO)
        fora_do_contrato = id_externo_fora_do_contrato(id_externo)
        valido = None if fora_do_contrato else id_externo_valido(id_externo)
        # Recusado (WAMID real, issue #67, ou forma de telefone, ADR-100): o valor sai do quadro.
        del id_externo
        if fora_do_contrato:
            # O transporte confirmou o envio, mas devolveu um WAMID (ADR-98) ou um id com forma de
            # telefone (ADR-100; inclusive o falso positivo do id numérico longo): o efeito saiu e
            # não se repete. Tratar como desconhecido abriria reenvio se a leitura dissesse
            # `NAO_EFETIVADO` depois da carência (critério 4). Fica `aceita` sem o id, com alerta.
            return Desfecho(tipo=TipoDeDesfecho.ACEITO, id_fora_do_contrato=True)
        if valido is None:
            # Voltou sem um id utilizável (vazio ou longo demais): não dá para saber o que saiu;
            # lê antes de repetir, com o alerta `resultado_desconhecido`.
            return Desfecho(tipo=TipoDeDesfecho.DESCONHECIDO)
        return Desfecho(tipo=TipoDeDesfecho.ACEITO, id_externo=valido)

    def _ler(self, efeito: Efeito) -> Desfecho:
        # Estado da chamada abandonada **antes** de ler: se ela estava viva quando a leitura
        # começou, o efeito pode chegar ao provedor depois da leitura, e `NAO_EFETIVADO` não prova
        # que nada vai sair. Medir depois da leitura seria tarde (a chamada pode ter terminado
        # durante ela, com o efeito pousando depois do instante lido).
        viva = self._envio_abandonado_vivo(efeito.operacao_id)
        try:
            lido = self._com_tempo_limite(self._provedor.reconciliar, efeito)
        except _SemVaga:
            return Desfecho(tipo=TipoDeDesfecho.NAO_TENTADO, pool_esgotado=True)
        except Exception:  # noqa: BLE001 - leitura que falha é leitura indeterminada
            return Desfecho(tipo=TipoDeDesfecho.INDETERMINADO)
        if not isinstance(lido, Reconciliado):
            return Desfecho(tipo=TipoDeDesfecho.INDETERMINADO)
        if lido.situacao is Reconciliacao.EFETIVADO:
            # Efetivado vale mesmo sem id utilizável: o efeito saiu e não se repete. Um WAMID
            # real (issue #67) ou forma de telefone (ADR-100) lido aqui é descartado: `aceita`
            # fica sem `id_externo`.
            return Desfecho(
                tipo=TipoDeDesfecho.EFETIVADO,
                id_externo=id_externo_valido(lido.id_externo),
                id_fora_do_contrato=lido.id_fora_do_contrato is True,
            )
        if lido.situacao is Reconciliacao.NAO_EFETIVADO and not viva:
            return Desfecho(tipo=TipoDeDesfecho.NAO_EFETIVADO)
        return Desfecho(tipo=TipoDeDesfecho.INDETERMINADO)

    # -- conclusão ----------------------------------------------------------------------------

    def concluir(self, tx: Connection, tentativa: Tentativa, desfecho: Desfecho) -> None:
        """Grava o desfecho se a tentativa ainda é a vigente; tentativa velha é ignorada."""
        conta = conta_da_transacao(tx)
        agora = self._agora()
        linha = tx.execute(
            text(
                "SELECT id, origem, acao, classe, tentativa_modo, prazo_de_reconciliacao, recusas, "
                f"primeira_recusa_em, sem_vaga_desde, carencia_ate, da_restauracao FROM {TABELA} "
                "WHERE id = :i AND tentativa_id = :t FOR UPDATE"
            ),
            {"i": tentativa.operacao_id, "t": tentativa.tentativa_id},
        ).first()
        if linha is None or linha.tentativa_modo != tentativa.modo.value:
            return
        alertas: list[Alerta] = []
        tipo = desfecho.tipo if isinstance(desfecho, Desfecho) else None
        espera = agora + self._limites.espera
        prazo = agora + self._limites.prazo_de_reconciliacao
        if tipo is TipoDeDesfecho.NAO_TENTADO:
            # Nada foi chamado: a operação volta como estava (o prazo de reconciliação não
            # recomeça) e é seguro repetir. Prazo da tentativa vencido: na próxima volta. Pool sem
            # vaga: depois da espera, para não girar em falso nem gravar alerta a cada volta.
            sem_vaga = desfecho.pool_esgotado is True
            enviar = tentativa.modo is ModoDaTentativa.ENVIAR
            estado = EstadoDaOperacao.PENDENTE if enviar else EstadoDaOperacao.DESCONHECIDA
            # Só o envio conta: nele nada saiu. A leitura já tem o prazo de reconciliação, e a
            # operação dela pode ter saído, então nunca escala como "sem vaga".
            desde = (linha.sem_vaga_desde or (agora if sem_vaga else None)) if enviar else None
            if sem_vaga and desde is not None and self._cansou_de_esperar_vaga(desde, agora):
                self._gravar(
                    tx,
                    linha,
                    EstadoDaOperacao.ESCALADA,
                    motivo=MotivoDoAlerta.SEM_VAGA_ESGOTADA.value,
                    prazo=agora,
                )
                alertas.append(self._alerta(MotivoDoAlerta.SEM_VAGA_ESGOTADA, conta, linha))
            else:
                self._gravar(
                    tx,
                    linha,
                    estado,
                    proxima_em=espera if sem_vaga else agora,
                    prazo=linha.prazo_de_reconciliacao,
                    motivo=_motivo_da_restauracao(linha),
                    sem_vaga_desde=desde,
                )
            if sem_vaga:
                # Da conta (não da operação): a janela de silêncio impede uma linha por volta.
                alertas.append(self._alerta_da_conta(MotivoDoAlerta.POOL_ESGOTADO, conta))
        elif tentativa.modo is ModoDaTentativa.ENVIAR:
            if tipo is TipoDeDesfecho.ACEITO:
                self._gravar(tx, linha, EstadoDaOperacao.ACEITA, id_externo=desfecho.id_externo)
                self._acompanhar(tx, linha, agora)
                self._alertar_id_fora(desfecho, conta, linha, alertas)
            elif tipo is TipoDeDesfecho.RECUSADO and desfecho.definitivo:
                motivo = codigo_seguro(desfecho.codigo, "recusado")
                self._gravar(tx, linha, EstadoDaOperacao.FALHOU, motivo=motivo)
                if not self._refeita(tx, linha, motivo):
                    alerta = _ALERTA_DA_RECUSA.get(motivo, MotivoDoAlerta.RECUSADO)
                    alertas.append(self._alerta(alerta, conta, linha))
            elif tipo is TipoDeDesfecho.RECUSADO:
                self._tentar_de_novo(tx, conta, linha, agora, espera, alertas)
            else:
                # Tempo esgotado: o envio pode ainda chegar ao provedor; `NAO_EFETIVADO` lido antes
                # da carência vale como indeterminado, como no envio em voo vencido.
                self._gravar(
                    tx,
                    linha,
                    EstadoDaOperacao.DESCONHECIDA,
                    proxima_em=espera,
                    prazo=prazo,
                    # A chamada abandonada pelo tempo-limite pode seguir na rede até o prazo em voo
                    # da tentativa: a carência conta dele, nunca de antes (senão a leitura roda com
                    # o envio ainda a caminho e o reenvio duplica).
                    carencia_ate=(
                        max(agora, tentativa.prazo) if desfecho.chamada_em_curso is True else agora
                    )
                    + (self._limites.carencia or self._limites.espera),
                )
                alertas.append(self._alerta(MotivoDoAlerta.RESULTADO_DESCONHECIDO, conta, linha))
        elif tipo is TipoDeDesfecho.EFETIVADO:
            self._gravar(tx, linha, EstadoDaOperacao.ACEITA, id_externo=desfecho.id_externo)
            self._acompanhar(tx, linha, agora)
            self._alertar_id_fora(desfecho, conta, linha, alertas)
        elif tipo is TipoDeDesfecho.NAO_EFETIVADO and (
            linha.carencia_ate is None or agora >= linha.carencia_ate
        ):
            if linha.da_restauracao:
                # Item que a restauração pôs em dúvida: a leitura diz que nada saiu, mas o banco
                # voltou no tempo e o contexto pode ter mudado (cancelamento, handoff). Quem
                # decide é uma pessoa; nada volta a `pendente` sozinho (ADR-60).
                self._escalar_restauracao(tx, conta, linha, agora, alertas)
            else:
                # Nada saiu: reenvia com a mesma chave, contando no mesmo teto da recusa transitória
                # (o ciclo tempo esgotado, leitura NAO_EFETIVADO, reenvio não pode repetir sem fim).
                self._tentar_de_novo(tx, conta, linha, agora, agora, alertas)
        else:
            self._gravar(
                tx,
                linha,
                EstadoDaOperacao.DESCONHECIDA,
                proxima_em=espera,
                prazo=linha.prazo_de_reconciliacao,
                motivo=_motivo_da_restauracao(linha),
            )
        self._gravar_alertas(tx, alertas, agora)

    def _acompanhar(self, tx: Connection, linha: Any, agora: datetime) -> None:
        # Na transação do aceite: nenhum envio aceito fica sem releitura agendada (critério 6).
        if self._limites.acompanhamento is not None:
            acompanhamento.agendar(tx, linha.id, agora=agora, limites=self._limites.acompanhamento)

    # -- status depois do aceite (ADR-116) ------------------------------------------------------

    def reservar_leituras_de_status(self, tx: Connection) -> list[LeituraDeStatus]:
        """Transação curta: reserva as releituras devidas da conta, até `lote_da_releitura`, por
        `em_voo`.

        A trava de efeitos não as segura: ler não tem efeito.
        """
        if self._limites.acompanhamento is None:
            return []
        conta = conta_da_transacao(tx)
        agora = self._agora()
        try:
            chave = self._chaves(conta)
            exigir_chave_da_transacao(tx, chave)
        except Exception:  # noqa: BLE001 - qualquer falha da chave aborta a volta
            self._gravar_alertas(
                tx, [self._alerta_da_conta(MotivoDoAlerta.CHAVE_INDISPONIVEL, conta)], agora
            )
            return []
        return acompanhamento.reservar(
            tx,
            conta,
            chave,
            agora=agora,
            reserva=self._limites.em_voo,
            limite=self._limites.lote_da_releitura,
        )

    def ler_status(self, leitura: LeituraDeStatus) -> StatusLido | None:
        """Lê no provedor, sem transação. `None`: não havia vaga no pool e nada foi chamado."""
        leitor, id_externo = self._leitor_de_status, leitura.id_externo
        if leitor is None or id_externo is None or not leitura.carga:
            return StatusLido.indeterminado()
        efeito = Efeito(
            conta=leitura.conta,
            operacao_id=leitura.operacao_id,
            acao=leitura.acao,
            chave_idempotencia=leitura.chave_idempotencia,
            destinatario=leitura.destinatario,
            prazo=leitura.reservada_ate,
            carga=leitura.carga,
        )
        try:
            with retomar_contexto(leitura.traceparent):
                lido = self._com_tempo_limite(
                    lambda alvo: leitor.ler_status(alvo, id_externo), efeito
                )
        except _SemVaga:
            return None
        except Exception:  # noqa: BLE001 - leitura que falha é leitura indeterminada
            return StatusLido.indeterminado()
        return lido if isinstance(lido, StatusLido) else StatusLido.indeterminado()

    def concluir_leitura_de_status(
        self, tx: Connection, leitura: LeituraDeStatus, lido: StatusLido | None
    ) -> None:
        """Transação curta: grava o status e, na mesma transação, o alerta que ele pede."""
        limites = self._limites.acompanhamento
        if limites is None:
            return
        agora = self._agora()
        motivo = acompanhamento.concluir(
            tx, leitura, lido, agora=agora, limites=limites, espera=self._limites.espera
        )
        if motivo is not None:
            alerta = Alerta(
                motivo=motivo,
                conta=conta_da_transacao(tx),
                operacao_id=leitura.operacao_id,
                acao=leitura.acao,
                classe=leitura.classe,
            )
            self._gravar_alertas(tx, [alerta], agora)
        elif lido is None:
            # Sem vaga: o mesmo alerta da conta que o envio dá, com a janela de silêncio.
            esgotado = self._alerta_da_conta(MotivoDoAlerta.POOL_ESGOTADO, conta_da_transacao(tx))
            self._gravar_alertas(tx, [esgotado], agora)

    def vigiar_leituras_de_status(self, tx: Connection) -> int:
        """Transação curta, da vigia: acompanhamento que passou do prazo sem ser concluído é
        encerrado com `entrega_sem_leitura`. Devolve quantos.

        Roda fora da etapa de leitura, porque é o que precisa funcionar quando ela para. Só encerra
        o que já vê vencido há `tolerancia`, para a releitura fazer antes a leitura final do que
        venceu enquanto o processo estava parado.
        """
        limites = self._limites.acompanhamento
        if limites is None:
            return 0
        conta = conta_da_transacao(tx)
        agora = self._agora()
        liberados = self._vencidos_da_vigia.liberados(
            conta,
            acompanhamento.vencidos(tx, agora=agora),
            agora=agora,
            tolerancia=limites.tolerancia,
        )
        parados = acompanhamento.encerrar_parados(tx, liberados)
        self._gravar_alertas(
            tx,
            [
                self._alerta(MotivoDoAlerta.ENTREGA_SEM_LEITURA, conta, linha)
                for linha in sorted(parados, key=lambda linha: linha.id)
            ],
            agora,
        )
        return len(parados)

    def _refeita(self, tx: Connection, linha: Any, motivo: str) -> bool:
        """A resposta caiu porque a conversa mudou, e o dono dela já cuidou das mensagens. O aviso
        transacional não passa por aqui (ADR-58)."""
        if (
            self._refaz is None
            or motivo != MOTIVO_CONVERSA_MUDOU
            or linha.classe != ClasseDoEfeito.CONVERSACIONAL.value
        ):
            return False
        try:
            with ponto_de_salvamento(tx):
                return self._refaz.refazer(tx, linha.origem) is True
        except Exception:  # noqa: BLE001 - a operação termina do mesmo jeito, com alerta
            return False

    def _alertar_id_fora(
        self, desfecho: Desfecho, conta: str, linha: Any, alertas: list[Alerta]
    ) -> None:
        # Só o fato, nunca o valor: o id fora do contrato já foi descartado no `Desfecho`.
        if desfecho.id_fora_do_contrato is True:
            alertas.append(self._alerta(MotivoDoAlerta.ID_EXTERNO_FORA_DO_CONTRATO, conta, linha))

    def _escalar_restauracao(
        self, tx: Connection, conta: str, linha: Any, agora: datetime, alertas: list[Alerta]
    ) -> None:
        self._gravar(
            tx,
            linha,
            EstadoDaOperacao.ESCALADA,
            motivo=MOTIVO_NAO_EFETIVADO_NA_RESTAURACAO,
            proxima_em=None,
            prazo=agora,
        )
        alertas.append(self._alerta(MotivoDoAlerta.RESTAURACAO_NAO_EFETIVADA, conta, linha))

    def _cansou_de_esperar_vaga(self, desde: datetime, agora: datetime) -> bool:
        prazo = self._limites.prazo_sem_vaga or self._limites.prazo_de_reconciliacao
        return agora - desde >= prazo

    def _tentar_de_novo(
        self,
        tx: Connection,
        conta: str,
        linha: Any,
        agora: datetime,
        proxima_em: datetime,
        alertas: list[Alerta],
    ) -> None:
        # Nada saiu (recusa transitória ou leitura NAO_EFETIVADO): a mesma operação, com a mesma
        # chave, segura a fila e volta em `proxima_em`, conferindo as precondições de novo.
        # Repetida demais (em número ou em tempo), escala com alerta e a fila segue: não pode
        # segurar o destinatário para sempre.
        recusas = int(linha.recusas) + 1
        primeira = linha.primeira_recusa_em or agora
        prazo = self._limites.prazo_de_recusas or self._limites.prazo_de_reconciliacao
        esgotou = recusas >= self._limites.maximo_de_recusas or agora - primeira >= prazo
        self._gravar(
            tx,
            linha,
            EstadoDaOperacao.ESCALADA if esgotou else EstadoDaOperacao.PENDENTE,
            motivo="recusas_esgotadas" if esgotou else None,
            proxima_em=None if esgotou else proxima_em,
            prazo=agora if esgotou else None,
        )
        tx.execute(
            text(f"UPDATE {TABELA} SET recusas = :r, primeira_recusa_em = :p WHERE id = :i"),
            {"r": recusas, "p": primeira, "i": linha.id},
        )
        if esgotou:
            alertas.append(self._alerta(MotivoDoAlerta.RECUSAS_ESGOTADAS, conta, linha))

    @staticmethod
    def _gravar(
        tx: Connection,
        linha: Any,
        estado: EstadoDaOperacao,
        *,
        id_externo: str | None = None,
        motivo: str | None = None,
        proxima_em: datetime | None = None,
        prazo: datetime | None = None,
        carencia_ate: datetime | None = None,
        sem_vaga_desde: datetime | None = None,
    ) -> None:
        # Sem `sem_vaga_desde`, o relógio da falta de vaga recomeça (#158).
        tx.execute(
            text(
                f"UPDATE {TABELA} SET estado = :e, id_externo = coalesce(:x, id_externo), "
                "motivo = :m, proxima_em = :p, prazo_de_reconciliacao = :prazo, "
                "tentativa_id = NULL, tentativa_modo = NULL, em_voo_ate = NULL, "
                "carencia_ate = CASE WHEN :e = 'desconhecida' "
                "THEN coalesce(CAST(:car AS timestamptz), carencia_ate) END, "
                "sem_vaga_desde = CAST(:s AS timestamptz), "
                "atualizada_em = now() WHERE id = :i"
            ),
            {
                "e": estado.value,
                "x": id_externo_valido(id_externo),
                "m": motivo,
                "p": proxima_em,
                "prazo": prazo,
                "car": carencia_ate,
                "s": sem_vaga_desde,
                "i": linha.id,
            },
        )


_ALERTA_DA_RECUSA = {
    codigo_seguro(CODIGO_CONVERSA_DE_OUTRO_CONTATO, ""): MotivoDoAlerta.CONVERSA_DE_OUTRO_CONTATO,
}


def _motivo_da_restauracao(linha: Any) -> str | None:
    """O item em dúvida pela restauração mantém o motivo enquanto a leitura não o resolve."""
    return MOTIVO_DA_RESTAURACAO if linha.da_restauracao else None


def _id_do_alerta(alerta: Alerta) -> UUID:
    if alerta.id is None:
        raise ValueError("alerta sem id durável")
    return alerta.id


def _resultado_do_span(desfecho: Desfecho) -> str:
    """Valor de `fizzit.resultado`: pool sem vaga é `erro` (anomalia), e não o `expirado` do prazo
    da tentativa vencido."""
    if desfecho.pool_esgotado is True:
        return "erro"
    return _RESULTADO_DO_SPAN[desfecho.tipo]


_RESULTADO_DO_SPAN = {
    TipoDeDesfecho.ACEITO: "ok",
    TipoDeDesfecho.EFETIVADO: "ok",
    TipoDeDesfecho.NAO_EFETIVADO: "ok",
    TipoDeDesfecho.RECUSADO: "recusado",
    TipoDeDesfecho.DESCONHECIDO: "tempo_esgotado",
    TipoDeDesfecho.INDETERMINADO: "erro",
    TipoDeDesfecho.NAO_TENTADO: "expirado",
}
