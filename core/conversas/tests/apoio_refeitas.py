"""Apoio dos testes da C0.21: a loja inteira, da leitura ao envio (ADR-110).

- `Canal`: uma conversa num provedor falso, lida pelo `LeitorFalso` e respondida pelo
  `TransporteFalso` do contrato, que olham para as mesmas mensagens.
- `Loja`: o papel do `bootstrap/`: transações curtas e rede alternadas (ADR-89), um worker de turno
  e um de efeitos.

Só dados fictícios.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import timedelta
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import Engine

from contracts.canal import (
    ConversaNoCanal,
    Envio,
    IdentidadeNoCanal,
    RecusadoPeloProvedor,
    Texto,
)
from contracts.fakes.canal import (
    CONTATO_FICTICIO,
    CONVERSA_FICTICIA,
    TransporteFalso,
    capacidades_completas,
    descricao_ficticia,
)
from contracts.fakes.leitura import LeitorFalso
from contracts.interpretacao import MensagemRecebida
from contracts.leitura import AutorDaMensagem, MensagemLida
from core.base.api import transacao
from core.conversas.api import (
    AlertaDoTurno,
    ControlePeloCanal,
    LimitesDoTurno,
    Reivindicacao,
    TurnoRegistrado,
    Turnos,
    origem_da_resposta,
)
from core.conversas.tests.apoio import CANAL_A, A, Relogio
from core.efeitos import api as efeitos
from core.entrada import api as entrada
from core.envio import api as envio

CLIENTE, HUMANO = AutorDaMensagem.CLIENTE, AutorDaMensagem.HUMANO
ESPERA = timedelta(seconds=10)
PRAZO = timedelta(minutes=30)
PAUSA = timedelta(seconds=5)
CONVERSA = ConversaNoCanal(canal=CANAL_A, id=CONVERSA_FICTICIA)
REF = entrada.RefConversa(canal=CANAL_A, conversa=CONVERSA_FICTICIA)


class Canal:
    """O provedor: o que se escreve aqui aparece para o leitor e para a conferência do envio."""

    def __init__(self, relogio: Relogio, *, confere: bool) -> None:
        capacidades = capacidades_completas().model_copy(
            update={"confere_antes_de_enviar": confere}
        )
        self.relogio = relogio
        self.transporte = TransporteFalso(
            descricao=descricao_ficticia(capacidades=capacidades), relogio=relogio
        )
        self.leitor = LeitorFalso(
            canal=CANAL_A, conversas=[], mensagens={CONVERSA.id: []}, alheias=[]
        )
        self.tentados: list[Envio] = []
        self.reconciliacao = efeitos.Reconciliacao.INDETERMINADO

    def escrever(self, texto: str, autor: AutorDaMensagem = CLIENTE) -> str:
        id_mensagem = self.transporte.chega_mensagem(CONVERSA.id, autor)
        self._mostrar(id_mensagem, autor, texto)
        return id_mensagem

    def encerrar(self) -> None:
        """Uma pessoa da equipe encerra o atendimento (no Chatwoot, marca como resolvida)."""
        self.leitor.encerrar(CONVERSA.id)

    def _mostrar(self, id_mensagem: str, autor: AutorDaMensagem, texto: str) -> None:
        recebida = MensagemRecebida(
            conversa=CONVERSA.id,
            remetente="remetente-0001",
            id_mensagem=f"wamid.{id_mensagem}",
            texto=texto,
            contato=CONTATO_FICTICIO,
        )
        self.leitor.mensagens[CONVERSA.id].insert(
            0,
            MensagemLida(
                id=id_mensagem,
                autor=autor,
                escrita_em=self.relogio(),
                recebida=recebida if autor is CLIENTE else None,
            ),
        )

    # `ProvedorDeEfeito`, como o `bootstrap/` o liga ao transporte.

    def executar(self, efeito: Any) -> str:
        pedido = envio.montar_envio(efeito.carga, efeito.chave_idempotencia)
        self.tentados.append(pedido)
        try:
            recibo = self.transporte.enviar(pedido)
        except RecusadoPeloProvedor as erro:
            raise efeitos.EfeitoRecusado(erro.codigo, definitivo=erro.definitivo) from None
        self._mostrar(recibo.id_externo, AutorDaMensagem.BOT, "")
        return recibo.id_externo

    def reconciliar(self, efeito: Any) -> Any:
        return efeitos.Reconciliado(situacao=self.reconciliacao)

    @property
    def enviadas(self) -> list[str]:
        textos = [m.envio.conteudo for m in self.transporte.enviadas]
        return [t.corpo for t in textos if isinstance(t, Texto)]


class _Conferente:
    """O controle do `envio` para a conversa; o resto aceita (como `core/envio/tests/apoio.py`)."""

    def __init__(self) -> None:
        self.controle = envio.ConferenteDoControle()

    def conferir(self, tx: Any, conferencia: Any) -> str | None:
        if conferencia.agregado.tipo == envio.AGREGADO_CONVERSA:
            return self.controle.conferir(tx, conferencia)
        return None


@dataclass
class Loja:
    engine: Engine
    chaves: Mapping[str, Any]
    relogio: Relogio
    confere: bool = True
    refeitas: int = 5
    refaz: Any = "turnos"
    canal: Canal = field(init=False)
    destinatario: UUID = field(default_factory=uuid4)
    operacoes: list[UUID] = field(default_factory=list)
    recusadas: list[str] = field(default_factory=list)
    alertas_do_turno: list[AlertaDoTurno] = field(default_factory=list)

    def __post_init__(self) -> None:
        self.canal = Canal(self.relogio, confere=self.confere)
        self.reiniciar()

    def reiniciar(self) -> None:
        """Processo novo: nada além do banco sobrevive."""
        self.turnos = self.novo_turnos(self.relogio)
        self.leitura = entrada.LeituraDoCanal(
            chaves=lambda conta: self.chaves[conta],
            controle=ControlePeloCanal(),
            relogio=self.relogio,
            limites=entrada.LimitesDaLeitura(),
        )
        self.despachante = efeitos.Despachante(
            provedor=self.canal,
            conferente=_Conferente(),
            chaves=lambda conta: self.chaves[conta],
            alertar=lambda alerta: None,
            relogio=self.relogio,
            limites=efeitos.LimitesDoDespacho(
                em_voo=timedelta(seconds=60),
                espera=ESPERA,
                prazo_de_reconciliacao=PRAZO,
                lote=50,
            ),
            refaz=self.turnos if self.refaz == "turnos" else self.refaz,
        )

    def novo_turnos(self, relogio: Relogio) -> Turnos:
        return Turnos(
            chaves=lambda conta: self.chaves[conta],
            relogio=relogio,
            limites=LimitesDoTurno(
                reivindicacao=timedelta(seconds=60),
                lote=20,
                refeitas=self.refeitas,
                pausa_ao_refazer=PAUSA,
            ),
            alertar=self.alertas_do_turno.append,
        )

    # -- leitura --------------------------------------------------------------------------------

    def ler_da_rede(self) -> entrada.LeituraFeita:
        with transacao(self.engine, A) as tx:
            plano = self.leitura.planejar_aviso(tx, CONVERSA)
        return self.leitura.ler(self.canal.leitor, plano)

    def gravar(self, feita: entrada.LeituraFeita) -> None:
        with transacao(self.engine, A) as tx:
            assert self.leitura.gravar(tx, feita).completa

    def ler(self) -> None:
        """O aviso do canal acorda a leitura da conversa."""
        self.gravar(self.ler_da_rede())

    def reler(self) -> int:
        """O worker lê as conversas que esperam releitura; devolve quantas."""
        with transacao(self.engine, A) as tx:
            conversas = entrada.conversas_a_reler(tx, limite=10)
        for conversa in conversas:
            assert conversa == CONVERSA
            self.ler()
        return len(conversas)

    # -- turno ----------------------------------------------------------------------------------

    def reivindicar(self) -> Reivindicacao | None:
        with transacao(self.engine, A) as tx:
            return self.turnos.reivindicar(tx)

    def concluir(self, reivindicacao: Reivindicacao) -> TurnoRegistrado | None:
        """A etapa 3: registra o turno e, na mesma transação, a resposta dele. Com o humano no
        controle, a resposta é recusada e o motivo vai para `recusadas`."""
        with transacao(self.engine, A) as tx:
            versao = envio.estado_do_controle(tx, reivindicacao.conversa_id).versao
            turno = self.turnos.concluir(tx, reivindicacao)
            if turno is None:
                return None
            registrada = envio.responder(
                tx, self.chaves[A], self.pedido(reivindicacao, turno.turno_id, versao)
            )
            if isinstance(registrada, envio.RespostaRecusada):
                self.recusadas.append(registrada.motivo)
            else:
                self.operacoes.append(registrada.operacao_id)
            return turno

    def pedido(
        self, reivindicacao: Reivindicacao, turno_id: UUID, versao: int
    ) -> envio.PedidoDeResposta:
        return envio.montar_resposta(
            conversa_id=reivindicacao.conversa_id,
            origem=origem_da_resposta(turno_id),
            destinatario=self.destinatario,
            versao_controle=versao,
            capacidades=self.canal.transporte.descrever().capacidades,
            para=IdentidadeNoCanal(canal=CANAL_A, id_no_canal=CONTATO_FICTICIO),
            conteudo=Texto(
                corpo="R: " + " + ".join(e.texto or "" for e in reivindicacao.envelopes)
            ),
            ultima_entrada_em=self.relogio(),
            conversa=CONVERSA,
            ultima_vista=reivindicacao.ultima_vista,
        )

    def responder(self) -> bool:
        """Um turno inteiro; `False` se nenhuma conversa está livre."""
        reivindicacao = self.reivindicar()
        return reivindicacao is not None and self.concluir(reivindicacao) is not None

    # -- envio ----------------------------------------------------------------------------------

    def despachar(
        self,
        *,
        antes_de_executar: Callable[[], None] | None = None,
        antes_de_confirmar: Callable[[], None] | None = None,
    ) -> None:
        """Uma volta do worker de efeitos. `antes_de_executar` roda com a resposta já admitida e
        fora de transação; `antes_de_confirmar`, na transação da conclusão."""
        with transacao(self.engine, A) as tx:
            tentativas = list(self.despachante.admitir(tx))
        if antes_de_executar is not None:
            antes_de_executar()
        for tentativa in tentativas:
            desfecho = self.despachante.executar(tentativa)
            with transacao(self.engine, A) as tx:
                self.despachante.concluir(tx, tentativa, desfecho)
                if antes_de_confirmar is not None:
                    antes_de_confirmar()

    def situacao(self, operacao_id: UUID) -> Any:
        with transacao(self.engine, A, somente_leitura=True) as tx:
            return efeitos.situacao(tx, operacao_id)

    def alertas(self) -> list[tuple[str, str]]:
        with transacao(self.engine, A, somente_leitura=True) as tx:
            return [(a.modulo, a.motivo) for a in efeitos.listar_alertas_pendentes(tx)]

    def na_fila(self) -> list[str]:
        """Textos pendentes da conversa, na ordem da fila."""
        with transacao(self.engine, A) as tx:
            lidos = entrada.ler_pendentes(tx, self.chaves[A], REF, limite=50)
        return [e.texto or "" for e in lidos.envelopes]
