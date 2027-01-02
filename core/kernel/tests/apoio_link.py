"""O link de pagamento sobre o pedido e a cobrança de verdade.

`CenaDoLink` faz o papel de quem manda o link na conversa, da página pública e do atendimento, cada
passo na própria transação curta. O link sai daqui só pela carga da outbox, como na instalação.
"""

from __future__ import annotations

import os
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import timedelta
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import Connection, Engine, text

from contracts.conta import LojaRef
from contracts.fakes.pedido import Roteiro
from contracts.pagador import Pagador
from contracts.pedido import AcaoDoPedido, PedidoRef
from core.base.api import ChaveDoSelo, transacao
from core.efeitos import api as efeitos
from core.kernel import api
from core.kernel.tests.apoio_pagamentos import EMAIL, Cena, aplicado
from core.organizacao import api as organizacao

A = AcaoDoPedido
SEGREDO_DO_LINK = b"segredo-ficticio-so-do-link-0001"
NOME_CADASTRAL = "EMPRESA XXXX ALIMENTOS LTDA"
POLITICA_DO_LINK = api.PoliticaDoLink(
    validade=timedelta(hours=2), prazo_da_confirmacao=timedelta(minutes=5)
)
"""Do ensaio: não é sugestão para loja."""

ENDERECO = "https://pagar.example.com/p/"


@dataclass
class CenaDoLink:
    cena: Cena
    referencias: api.ReferenciasDoLink = field(
        default_factory=lambda: api.ReferenciasDoLink(SEGREDO_DO_LINK)
    )
    selo: ChaveDoSelo = field(default_factory=lambda: ChaveDoSelo(os.urandom(32)))
    politica: api.PoliticaDoLink | None = POLITICA_DO_LINK
    avisos: list[api.AvisoDoLink] = field(default_factory=list)
    cargas: dict[UUID, bytes] = field(default_factory=dict, repr=False)

    @classmethod
    def nova(cls, engine: Engine, **provedor: Any) -> CenaDoLink:
        nova = cls(Cena.nova(engine, **provedor))
        nova.nomear(NOME_CADASTRAL)
        return nova

    # --- Montagem --------------------------------------------------------------------------------

    @property
    def conta(self) -> str:
        return self.cena.kernel.conta

    @property
    def loja(self) -> LojaRef:
        return self.cena.kernel.cenario.escopo.loja

    @property
    def cliente(self) -> str:
        return self.cena.kernel.cenario.cliente.id

    @property
    def chave(self) -> Any:
        return self.cena.estado.chaves[self.conta]

    @property
    def portas(self) -> api.PortasDoLink:
        return api.PortasDoLink(
            pedido=self.cena.estado.portas,
            ler_politica=lambda tx, loja: self.politica,
            avisar=lambda tx, aviso: self.avisos.append(aviso),
        )

    def nomear(self, nome: str) -> None:
        with self.cena.abrir() as tx:
            empresa = organizacao.empresa_da_loja(tx, UUID(self.loja.id))
            assert empresa is not None
            organizacao.gravar_nome_cadastral(tx, self.chave, empresa, nome)

    # --- Conversa --------------------------------------------------------------------------------

    def rascunho(self, numero: int = 1, *, mostrar: bool = True, **mudancas: Any) -> Roteiro:
        r = self.cena.roteiro(numero)
        self.cena.kernel.comandos.revisar(r.pedir(**mudancas))
        if mostrar and "destino" not in mudancas:
            r.mostrar_destino()
        return r

    def enviar(self, r: Roteiro, cliente: str | None = None) -> api.LinkEnviado | api.LinkNegado:
        with self.cena.abrir() as tx:
            return self.enviar_na(tx, r.pedido, cliente)

    def enviar_na(
        self, tx: Connection, pedido: PedidoRef, cliente: str | None = None
    ) -> api.LinkEnviado | api.LinkNegado:
        return api.enviar_link(
            tx,
            self.chave,
            self.loja,
            pedido,
            cliente=cliente or self.cliente,
            origem=f"teste:link:{uuid4()}",
            montar_carga=lambda referencia: f"Pague em {ENDERECO}{referencia}".encode(),
            referencias=self.referencias,
            agora=self.cena.kernel.agora(),
            portas=self.portas,
        )

    def link(self, r: Roteiro) -> str:
        """Manda o link e o lê de onde o cliente o leria: a mensagem que sai pela outbox."""
        enviado = self.enviar(r)
        assert isinstance(enviado, api.LinkEnviado), enviado
        return self.no_canal(enviado.operacao)

    def no_canal(self, operacao: UUID) -> str:
        """O link como o canal o recebeu. Uma volta do despacho pode levar outras mensagens."""
        canal = self.cena.kernel.canal
        original = canal.executar

        def executar(efeito: efeitos.Efeito) -> str:
            self.cargas[efeito.operacao_id] = efeito.carga
            return original(efeito)

        canal.executar = executar  # type: ignore[method-assign]
        try:
            for _ in range(5):
                if operacao not in self.cargas:
                    self.cena.kernel._despachar(self.conta)
        finally:
            canal.executar = original  # type: ignore[method-assign]
        return self.cargas[operacao].decode().rsplit("/", 1)[1]

    # --- Página ----------------------------------------------------------------------------------

    def ver(self, link: str) -> api.PaginaAberta | None:
        with transacao(self.cena.kernel.engine, self.conta, somente_leitura=True) as tx:
            return api.ler_pagina(tx, self.referencias, link, agora=self.cena.kernel.agora())

    def pagina(self, link: str) -> api.PaginaDoPedido:
        aberta = self.ver(link)
        assert aberta is not None, "a página sumiu"
        return aberta.pagina

    def tocar(self, link: str, email: str | None = EMAIL, **visto: int) -> api.RespostaDoToque:
        """O botão da página, com o que ela mostra agora ou com o que a pessoa tinha na tela."""
        with self.cena.abrir() as tx:
            return self.tocar_na(tx, link, email, **visto)

    def tocar_na(
        self, tx: Connection, link: str, email: str | None = EMAIL, **visto: int
    ) -> api.RespostaDoToque:
        agora = self.cena.kernel.agora()
        aberta = api.ler_pagina(tx, self.referencias, link, agora=agora)
        padrao = (1, 1) if aberta is None else (aberta.pagina.revisao, aberta.pagina.versao)
        return api.pedir_confirmacao(
            tx,
            self.referencias,
            self.selo.publico,
            link,
            revisao=visto.get("revisao", padrao[0]),
            versao=visto.get("versao", padrao[1]),
            pagador=None if email is None else Pagador(email=email),
            agora=agora,
        )

    # --- Atendimento -----------------------------------------------------------------------------

    def esperando(self) -> tuple[UUID, ...]:
        with self.cena.abrir() as tx:
            return api.listar_confirmacoes(tx, limite=100)

    def atender(self) -> list[api.Atendimento]:
        return [self.atender_um(id_) for id_ in self.esperando()]

    def atender_um(self, id_: UUID) -> api.Atendimento:
        with self.cena.abrir() as tx:
            return self.atender_na(tx, id_)

    def atender_na(self, tx: Connection, id_: UUID) -> api.Atendimento:
        saida = api.atender_confirmacao(
            tx,
            self.chave,
            id_,
            selo=self.selo,
            referencias=self.referencias,
            agora=self.cena.kernel.agora(),
            portas=self.portas,
        )
        assert saida is not None
        return saida

    def confirmado(self, numero: int = 1) -> tuple[Roteiro, str]:
        r = self.rascunho(numero)
        link = self.link(r)
        assert self.tocar(link) is api.RespostaDoToque.REGISTRADO
        [feito] = self.atender()
        assert feito.resposta is api.RespostaDaConfirmacao.FEITO, feito
        return r, link

    def com_pix(self, numero: int = 1) -> tuple[Roteiro, str]:
        r, link = self.confirmado(numero)
        aplicado(r.fazer(A.ACEITAR))
        self.cena.ciclos()
        assert self.pagina(link).pagamento is not None
        return r, link

    # --- Leituras --------------------------------------------------------------------------------

    def linhas(self, tabela: str) -> Sequence[Any]:
        with transacao(self.cena.kernel.engine, self.conta, somente_leitura=True) as tx:
            return tx.execute(text(f"SELECT * FROM core.kernel_{tabela}")).all()

    def alertas(self) -> list[str]:
        return sorted(motivo for motivo, _ in self.cena.kernel.alertas())
