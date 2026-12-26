"""Montagem local dos dois ensaios com o mesmo cardápio confirmado."""

from collections.abc import Iterator
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
from http.server import ThreadingHTTPServer
from pathlib import Path
from threading import Lock, Thread
from zoneinfo import ZoneInfo

from evals.packs.gerente.inferencia import Gerar
from evals.packs.gerente.loja import Ensaio
from evals.packs.gerente.pausa import APLICATIVOS, Aplicativo
from evals.packs.gerente.servidor import PainelPedidos, Transcrever
from evals.packs.gerente.servidor import criar_servidor as montar_gerente
from evals.packs.vendas.atendimento import CARDAPIO, Produto
from evals.packs.vendas.servidor import criar_servidor as montar_cliente

from .pedidos import Decisao, Fila, SemanaFila
from .roteiro import paginas


@dataclass(frozen=True)
class Enderecos:
    gerente: str
    cliente: str

    @property
    def pedidos(self) -> str:
        return self.gerente.removesuffix("/conversa") + "/pedidos"

    @property
    def roteiro(self) -> str:
        return self.gerente.removesuffix("/conversa") + "/ensaio"


@contextmanager
def _em_execucao(servidor: ThreadingHTTPServer) -> Iterator[None]:
    thread = Thread(target=servidor.serve_forever, kwargs={"poll_interval": 0.1}, daemon=True)
    thread.start()
    try:
        yield
    finally:
        servidor.shutdown()
        thread.join()


@contextmanager
def servir(
    *,
    gerar: Gerar | None = None,
    transcrever: Transcrever | None = None,
    exemplos_gerente: tuple[Path, ...] = (),
    exemplos_cliente: tuple[Path, ...] = (),
    apps: tuple[Aplicativo, ...] = APLICATIVOS,
) -> Iterator[Enderecos]:
    loja = Ensaio(apps=apps)
    # A descrição longa do cardápio só vale enquanto a unidade de venda não muda.
    unidades = {item.id: item.unidade for item in loja.itens}
    loja.itens = tuple(
        item.model_copy(
            update={
                "centavos": CARDAPIO[item.id].centavos,
                "disponivel": CARDAPIO[item.id].disponivel,
            }
        )
        for item in loja.itens
    )
    trava_loja = Lock()
    fila_modelo = Lock()
    fila_audio = Lock()
    fuso = ZoneInfo(loja.fuso)
    pedidos = Fila(lambda: loja.agora.astimezone(fuso))

    @contextmanager
    def leitura() -> Iterator[dict[str, Produto]]:
        with trava_loja:
            yield {
                item.id: Produto(
                    item.nome,
                    CARDAPIO[item.id].descricao
                    if item.id in CARDAPIO and item.unidade == unidades.get(item.id)
                    else item.unidade,
                    item.centavos,
                    item.disponivel,
                )
                for item in loja.itens
            }

    def inferir(sistema: str, dados: str, esquema: dict[str, object]) -> str:
        assert gerar is not None
        if not fila_modelo.acquire(blocking=False):
            raise ValueError("Há outra fala em análise. Aguarde um instante.")
        try:
            return gerar(sistema, dados, esquema)
        finally:
            fila_modelo.release()

    def ouvir(dados: bytes) -> str:
        assert transcrever is not None
        if not fila_audio.acquire(blocking=False):
            raise ValueError("Há outro áudio em análise. Aguarde um instante.")
        try:
            return transcrever(dados)
        finally:
            fila_audio.release()

    def listar_pedidos() -> dict[str, object]:
        with trava_loja:
            return pedidos.painel()

    def semana() -> SemanaFila:
        with trava_loja:
            return pedidos.semana()

    def decidir_pedido(dados: bytes) -> dict[str, object]:
        decisao = Decisao.model_validate_json(dados)
        with trava_loja:
            disponiveis = {i.id for i in loja.itens if i.disponivel}
            return pedidos.decidir(decisao, disponivel=disponiveis.__contains__)

    def consultar_pedido(numero: str) -> dict[str, object] | None:
        with trava_loja:
            return pedidos.consultar(numero)

    leitor = ouvir if transcrever else None
    modelo = inferir if gerar else None
    with ExitStack() as pilha:
        cliente = pilha.enter_context(
            montar_cliente(
                gerar=modelo,
                transcrever=leitor,
                exemplos=exemplos_cliente,
                abrir_catalogo=leitura,
                registrar_pedido=pedidos.registrar,
                consultar_pedido=consultar_pedido,
            )
        )
        endereco_cliente = f"http://127.0.0.1:{cliente.server_port}/"
        gerente = pilha.enter_context(
            montar_gerente(
                loja,
                gerar=modelo,
                transcrever=leitor,
                exemplos=exemplos_gerente,
                trava_loja=trava_loja,
                pedidos=PainelPedidos(Path(__file__).parent, listar_pedidos, decidir_pedido),
                paginas=paginas(endereco_cliente, semana, voz=bool(transcrever)),
            )
        )
        pilha.enter_context(_em_execucao(gerente))
        pilha.enter_context(_em_execucao(cliente))
        yield Enderecos(
            gerente=f"http://127.0.0.1:{gerente.server_port}/conversa",
            cliente=endereco_cliente,
        )
