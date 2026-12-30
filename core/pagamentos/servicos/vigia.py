"""A varredura de uma conta: acha pelo banco o que ficou parado e faz uma etapa de cada vez.

Não depende de aviso do provedor, de memória do processo nem de uma volta anterior ter terminado.
O ponto de entrada injeta quem abre a transação curta (ADR-82); nenhuma chamada ao provedor
acontece com uma aberta.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator, Sequence
from contextlib import AbstractContextManager
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any, Protocol
from uuid import UUID

from sqlalchemy import Connection

from core.base.api import ChaveDaConta, conta_da_transacao
from core.efeitos.api import registrar_alerta
from core.pagamentos.dominio.modelos import Conexao, DestinoDaCobranca
from core.pagamentos.infra import repositorio as repo
from core.pagamentos.servicos import cobranca, conferencia, esquecidas, estorno, excecoes
from core.pagamentos.servicos.comum import MODULO, PortasDaCobranca, alertar


class SinalDeParada(Protocol):
    """`threading.Event` serve."""

    def is_set(self) -> bool: ...

    def wait(self, timeout: float) -> bool: ...


@dataclass(slots=True)
class Vigia:
    """Uma instância por conta e processo. Duas ao mesmo tempo não repetem chamada com efeito.

    - `abrir`: transação curta da conta, que confirma ao sair sem exceção.
    - `conectar`: as portas do provedor e do recebedor **gravados** na cobrança, sem usar banco.
      Exceção conta como provedor fora do ar.
    - `em_voo`: maior que o tempo-limite somado das chamadas de uma etapa.
    - `ao_falhar`: recebe só o nome da etapa e o tipo da exceção.
    """

    abrir: Callable[[], AbstractContextManager[Connection]]
    chave: ChaveDaConta = field(repr=False)
    conectar: Callable[[DestinoDaCobranca], Conexao]
    portas: PortasDaCobranca
    relogio: Callable[[], datetime]
    em_voo: timedelta
    pagina: int
    ao_falhar: Callable[[str, str], None]

    def __post_init__(self) -> None:
        if self.em_voo <= timedelta() or self.pagina < 1:
            raise ValueError("prazo de chamada e página precisam ser positivos")

    def rodar(self, parar: SinalDeParada, *, intervalo: timedelta) -> None:
        """Uma volta logo, e outra a cada intervalo. Nenhuma falha derruba o laço."""
        while not parar.is_set():
            try:
                self.ciclo(parar)
            except Exception as erro:  # noqa: BLE001 - o banco pode ter caído; a próxima recomeça
                self.ao_falhar("ciclo", type(erro).__name__)
            if parar.wait(intervalo.total_seconds()):
                return

    def ciclo(self, parar: SinalDeParada | None = None) -> None:
        """Uma etapa de cada cobrança e devolução em andamento, e as exceções atrasadas.

        A falha de um item alerta e não segura os outros. Só sai exceção se nem o alerta grava.
        """
        incompleta = False
        varreduras = (
            ("cobranca", repo.listar_acompanhadas, self.etapa),
            ("estorno", repo.listar_estornos_abertos, self.etapa_do_estorno),
            ("esquecida", repo.listar_esquecidas, self.etapa_da_esquecida),
        )
        for nome, listar, etapa in varreduras:
            try:
                for id_ in self._ids(listar):
                    if parar is not None and parar.is_set():
                        return
                    try:
                        etapa(id_)
                    except Exception as erro:  # noqa: BLE001 - um item não derruba os outros
                        self.ao_falhar(nome, type(erro).__name__)
                        self._alertar_falha(nome, id_)
            except Exception as erro:  # noqa: BLE001 - uma varredura não derruba a outra
                self.ao_falhar(nome, type(erro).__name__)
                incompleta = True
        with self.abrir() as tx:
            excecoes.alertar_excecoes_vencidas(tx, agora=self.relogio(), limite=self.pagina)
        if incompleta:
            raise VarreduraIncompleta("uma varredura não terminou")

    def etapa(self, id_: UUID) -> None:
        """Admite, chama o provedor fora de transação e conclui. Vale também logo após o aceite,
        o aviso do provedor ou o toque em iniciar preparo, sem esperar a volta."""
        agora = self.relogio()
        with self.abrir() as tx:
            tentativa = cobranca.admitir_etapa(
                tx, id_, portas=self.portas, agora=agora, em_voo_ate=agora + self.em_voo
            )
        if tentativa is None:
            return
        resultado = cobranca.executar_etapa(tentativa, self._conectar(tentativa.destino))
        with self.abrir() as tx:
            cobranca.concluir_etapa(
                tx, self.chave, tentativa, resultado, portas=self.portas, agora=self.relogio()
            )

    def etapa_do_estorno(self, id_: UUID) -> None:
        agora = self.relogio()
        with self.abrir() as tx:
            tentativa = estorno.admitir_estorno(
                tx,
                self.chave,
                id_,
                portas=self.portas,
                agora=agora,
                em_voo_ate=agora + self.em_voo,
            )
        if tentativa is None:
            return
        outra = tentativa.outro_destino
        resultado = estorno.executar_estorno(
            tentativa,
            self._conectar(tentativa.destino),
            None if outra is None else self._conectar(outra),
        )
        with self.abrir() as tx:
            estorno.concluir_estorno(
                tx, self.chave, tentativa, resultado, portas=self.portas, agora=self.relogio()
            )

    def etapa_da_esquecida(self, id_: UUID) -> None:
        """Relê uma cobrança que só o provedor conhece. Não tem efeito."""
        ler_politica = self.portas.ler_politica
        with self.abrir() as tx:
            leitura = esquecidas.preparar_leitura(
                tx, id_, ler_politica=ler_politica, agora=self.relogio()
            )
        if leitura is None:
            return
        lida = esquecidas.ler(leitura, self._conectar(leitura.destino))
        with self.abrir() as tx:
            esquecidas.concluir_leitura(
                tx, leitura, lida, ler_politica=ler_politica, agora=self.relogio()
            )

    def reler_pedido(self, pedido: str) -> None:
        """Lê agora as cobranças do pedido. Chame antes de `iniciar_preparo`, fora de transação."""
        agora = self.relogio()
        with self.abrir() as tx:
            conta = conta_da_transacao(tx)
            ids = [x.id for x in repo.cobrancas_do_pedido(tx, conta, pedido)]
            repo.reler_ja(tx, conta, ids, agora)
        for id_ in ids:
            self.etapa(id_)

    def conferir(self, destino: DestinoDaCobranca, *, desde: datetime, ate: datetime) -> int | None:
        """A conferência diária de um destino. `None`: a lista não veio, e o alerta já saiu."""
        with self.abrir() as tx:
            aberta = conferencia.abrir_conferencia(tx, destino, desde=desde, ate=ate)
        return self._conferir(aberta)

    def conferir_restauracao(self) -> conferencia.PendenciasDaRestauracao:
        """Lê as listas que faltam e relê cada cobrança em dúvida. Diz o que ainda prende a conta.

        Não libera nada: isso é de `concluir_restauracao`.
        """
        with self.abrir() as tx:
            abertas = conferencia.conferencias_da_restauracao(tx, agora=self.relogio())
        for aberta in abertas:
            self._conferir(aberta)
        self.ciclo()
        with self.abrir() as tx:
            return conferencia.pendencias_da_restauracao(tx)

    def _conferir(self, aberta: conferencia.Conferencia) -> int | None:
        lida = conferencia.ler_lista(aberta, self._conectar(aberta.destino))
        with self.abrir() as tx:
            return conferencia.concluir_conferencia(
                tx, aberta, lida, ler_politica=self.portas.ler_politica, agora=self.relogio()
            )

    def _conectar(self, destino: DestinoDaCobranca) -> Conexao:
        try:
            return self.conectar(destino)
        except Exception as erro:  # noqa: BLE001 - credencial ou conector ausente
            self.ao_falhar("conectar", type(erro).__name__)
            fora: Any = _ForaDoAr()
            return Conexao(fora, fora, fora)

    def _ids(
        self, listar: Callable[[Connection, str, int, UUID | None], Sequence[object]]
    ) -> Iterator[UUID]:
        apos: UUID | None = None
        while True:
            with self.abrir() as tx:
                pagina = listar(tx, conta_da_transacao(tx), self.pagina, apos)
            ids = [x.id for x in pagina]  # type: ignore[attr-defined]
            yield from ids
            if len(ids) < self.pagina:
                return
            apos = ids[-1]

    def _alertar_falha(self, nome: str, id_: UUID) -> None:
        with self.abrir() as tx:
            if nome == "cobranca":
                alertar(tx, id_, "etapa_falhou")
            else:
                registrar_alerta(
                    tx,
                    modulo=MODULO,
                    motivo="etapa_falhou",
                    referencia=id_,
                    enquanto_pendente=True,
                )


class VarreduraIncompleta(Exception):
    """Uma varredura parou no meio. A causa foi só como tipo para `ao_falhar`."""


class ProvedorForaDoAr(Exception):
    """Nenhuma conexão com o provedor gravado. Nada foi enviado."""


class _ForaDoAr:
    """Toda porta falha: a etapa conclui sem leitura, com o prazo e o alerta de sempre."""

    def __getattr__(self, nome: str) -> Callable[..., object]:
        def falhar(*_: object, **__: object) -> object:
            raise ProvedorForaDoAr("sem conexão com o provedor")

        return falhar
