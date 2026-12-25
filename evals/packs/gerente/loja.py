"""Uma loja fictícia por processo. A chamada local serializa os comandos em memória."""

from dataclasses import dataclass
from datetime import UTC, datetime, time, timedelta
from typing import Literal
from uuid import uuid4
from zoneinfo import ZoneInfo

from pydantic import Field

from evals.packs.reposicao.agenda import Evento, Lembrete, Loja, calcular_agenda

from .fala import Item, interpretar
from .indicadores import Cenario, Dados, projetar, semana_exemplo
from .pausa import APLICATIVOS, Aplicativo, Pausas

type Passo = Literal["comprou", "voltou", "adiou_compra", "adiou_entrega", "encerrou"]
type Papel = Literal["gerente", "equipe"]
type Origem = Literal["texto", "audio", "agenda", "compra", "planilha"]


class Pedido(Dados):
    acao: Literal["revisar", "aprovar", "recusar", "agenda", "projetar", "compra"]
    texto: str = Field(default="", max_length=360)
    origem: Literal["texto", "audio"] = "texto"
    simples: bool = False
    id: str = Field(default="", max_length=40)
    falta: str = Field(default="", max_length=40)
    passo: Passo | None = None
    cenario: Cenario | None = None


@dataclass(frozen=True)
class Proposta:
    id: str
    base: int
    origem: Origem
    alteracoes: tuple[Item, ...] = ()
    fatos: tuple[Evento, ...] = ()
    compra: Cenario | None = None


class Ensaio:
    conta = "empresa-aaaa"
    loja = "norte"
    fuso = "America/Sao_Paulo"

    def __init__(
        self, papel: Papel = "gerente", apps: tuple[Aplicativo, ...] = APLICATIVOS
    ) -> None:
        self.papel = papel
        self.pausas = Pausas(apps)
        self.versao = 1
        self.agora = datetime(2026, 12, 18, 17, tzinfo=UTC)
        self.itens: tuple[Item, ...] = (
            Item(id="P", nome="Torta pequena", centavos=1250),
            Item(id="G", nome="Torta grande", centavos=2200),
            Item(id="SL", nome="Suco de laranja", centavos=750, unidade="Copo"),
            Item(id="CF", nome="Café coado", centavos=500, unidade="Xícara"),
            Item(id="PQ", nome="Pão de queijo", centavos=650, unidade="Pacote de 6"),
        )
        self.eventos: tuple[Evento, ...] = ()
        self.pendentes: dict[str, Proposta] = {}
        self.historico: dict[str, dict[str, object]] = {}
        self.comprado = 0

    def _agenda(self, eventos: tuple[Evento, ...]) -> list[Lembrete]:
        loja = Loja(
            tenant_id=self.conta,
            loja_id=self.loja,
            fuso=self.fuso,
            dia_compra=0,
            hora_compra=time(8),
            criticos=("CF",),
            eventos=eventos,
        )
        return calcular_agenda([loja], ate=self.agora)

    def _exibir(self, avisos: list[Lembrete]) -> list[dict[str, str]]:
        nomes = {i.id: i.nome for i in self.itens}
        return [
            {
                "id": a.produto,
                "nome": nomes[a.produto],
                "falta": a.falta,
                "motivo": a.motivo,
                "data": a.previsto_em.astimezone(ZoneInfo(self.fuso)).isoformat(),
            }
            for a in avisos
        ]

    def _catalogo(self, itens: tuple[Item, ...], versao: int) -> dict[str, object]:
        return {
            "conta": self.conta,
            "loja": self.loja,
            "versao": str(versao),
            "moeda": "BRL",
            "itens": [i.model_dump() for i in itens],
        }

    def avisos_da_proposta(self, p: Proposta) -> list[dict[str, str]]:
        avisos = self._agenda(self.eventos + p.fatos)
        alterados = {e.produto for e in p.fatos}
        return self._exibir([a for a in avisos if a.produto in alterados])

    def _proposta(self, p: Proposta) -> dict[str, object]:
        if p.base != self.versao:
            return {"id": p.id, "base": p.base, "origem": p.origem, "antiga": True}
        return {
            "id": p.id,
            "base": p.base,
            "origem": p.origem,
            "entrada": self._catalogo(p.alteracoes, p.base + 1),
            "agenda": self.avisos_da_proposta(p),
            "fatos": [{"produto": e.produto, "tipo": e.tipo} for e in p.fatos],
            "compra": projetar(p.compra) if p.compra else None,
        }

    def estado(self) -> dict[str, object]:
        gerente = self.papel == "gerente"
        return {
            "atual": self._catalogo(self.itens, self.versao),
            "agenda": self._exibir(self._agenda(self.eventos)),
            "pendentes": [self._proposta(p) for p in reversed(self.pendentes.values()) if gerente],
            "historico": list(reversed(self.historico.values()))[:20] if gerente else [],
            "semana": semana_exemplo(financeiro=gerente),
            "gerente": gerente,
            "comprado": self.comprado if gerente else 0,
        }

    def _editar(self, origem: Origem, ident: str, novos: tuple[Item, ...]) -> Proposta:
        agenda = {a.produto: a for a in self._agenda(self.eventos)}
        antes = {i.id: i for i in self.itens}
        fatos = []
        for item in novos:
            anterior = antes.get(item.id)
            if not anterior or anterior.disponivel == item.disponivel:
                continue
            if not item.disponivel:
                fatos.append(
                    Evento(
                        produto=item.id, falta=ident + "-" + item.id, tipo="esgotou", em=self.agora
                    )
                )
            elif item.id in agenda:
                fatos.append(
                    Evento(
                        produto=item.id, falta=agenda[item.id].falta, tipo="voltou", em=self.agora
                    )
                )
        return Proposta(ident, self.versao, origem, novos, tuple(fatos))

    def _passo(self, pedido: Pedido, ident: str) -> Proposta:
        a = next((a for a in self._agenda(self.eventos) if a.falta == pedido.falta), None)
        tipo = pedido.passo
        if (
            not a
            or not tipo
            or (tipo in ("comprou", "adiou_compra") and a.motivo != "comprar")
            or (tipo == "adiou_entrega" and a.motivo != "conferir_entrega")
        ):
            raise ValueError("O lembrete mudou. Confira a agenda atual.")
        evento = Evento(produto=a.produto, falta=a.falta, tipo=tipo, em=self.agora)
        novos = tuple(
            i.model_copy(update={"disponivel": True})
            for i in self.itens
            if i.id == a.produto and tipo == "voltou"
        )
        return Proposta(ident, self.versao, "agenda", novos, (evento,))

    def _decidir(self, pedido: Pedido) -> dict[str, object]:
        aprovado = pedido.acao == "aprovar"
        if pedido.id in self.historico:
            recibo = self.historico[pedido.id]
            if recibo["aprovado"] != aprovado:
                raise ValueError("Essa decisão já foi encerrada.")
            return {"recibo": recibo, "repetido": True}
        p = self.pendentes.get(pedido.id)
        if not p:
            raise ValueError("Revisão não encontrada nesta sessão.")
        if aprovado and p.base != self.versao:
            raise ValueError("A loja mudou. Recuse esta revisão e confira os dados de novo.")
        nomes = {i.id: i.nome for i in self.itens}
        resultado = ", ".join(i.nome for i in p.alteracoes)
        if not resultado and p.fatos:
            resultado = nomes[p.fatos[0].produto]
        if p.compra:
            resultado = f"Compra simulada · {projetar(p.compra)['compra']} latas"
        if aprovado:
            self._agenda(self.eventos + p.fatos)
            itens = {i.id: i for i in self.itens}
            itens.update({i.id: i for i in p.alteracoes})
            if len(itens) > 100:
                raise ValueError("Limite de 100 itens do ensaio.")
            if p.compra:
                quantidade = projetar(p.compra)["compra"]
                if self.comprado or not isinstance(quantidade, int) or quantidade <= 0:
                    raise ValueError("Confira a sugestão de compra.")
                self.comprado = quantidade
            self.pausas.registrar(self.itens, p.alteracoes)
            self.itens = tuple(itens.values())
            self.eventos += p.fatos
            self.versao += 1
            self.agora += timedelta(seconds=1)
        del self.pendentes[p.id]
        recibo = {
            "id": p.id,
            "origem": p.origem,
            "aprovado": aprovado,
            "base": p.base,
            "versao": self.versao,
            "nome": resultado,
        }
        self.historico[p.id] = recibo
        return {"recibo": recibo}

    def importar_planilha(self, itens: tuple[Item, ...]) -> dict[str, object]:
        if self.papel != "gerente":
            raise ValueError("Apenas a gerência pode revisar a planilha da loja.")
        atuais = {i.id: i for i in self.itens}
        codigos = {i.id.casefold(): i.id for i in self.itens}
        for i in itens:
            if codigos.get(i.id.casefold(), i.id) != i.id:
                raise ValueError(f"Use a grafia do código que já existe para {i.id}.")
        if len(atuais.keys() | {i.id for i in itens}) > 100:
            raise ValueError("A publicação ultrapassaria o limite de 100 itens do ensaio.")
        alterados = tuple(i for i in itens if atuais.get(i.id) != i)
        if not alterados:
            raise ValueError("A planilha não traz mudanças em relação ao cardápio atual.")
        proposta = self._editar("planilha", uuid4().hex, alterados)
        return {**self._guardar(proposta), "linhas": len(itens)}

    def _guardar(self, proposta: Proposta, substituir: str = "") -> dict[str, object]:
        if substituir and substituir not in self.pendentes:
            raise ValueError("Essa proposta já foi decidida.")
        if len(self.pendentes) >= 20 and not substituir:
            raise ValueError("Revise as pendências antes de continuar.")
        if substituir:
            del self.pendentes[substituir]
        self.pendentes[proposta.id] = proposta
        return {"revisar": proposta.id}

    def executar(
        self, pedido: Pedido, *, interpretados: tuple[Item, ...] | None = None
    ) -> dict[str, object]:
        if self.papel != "gerente":
            raise ValueError("O perfil de consulta não pode alterar a loja ou ver custos.")
        if pedido.acao in ("aprovar", "recusar"):
            return self._decidir(pedido)
        ident = uuid4().hex
        if pedido.acao == "revisar":
            novos = (
                interpretados
                if interpretados is not None
                else interpretar(pedido.texto, self.itens)
            )
            p = self._editar(pedido.origem, ident, novos)
        elif pedido.acao == "agenda":
            p = self._passo(pedido, ident)
        elif pedido.cenario:
            if pedido.acao == "projetar":
                return {"projecao": projetar(pedido.cenario)}
            if not projetar(pedido.cenario)["compra"] or self.comprado:
                raise ValueError("Não há compra nova para aprovar.")
            p = Proposta(ident, self.versao, "compra", compra=pedido.cenario)
        else:
            raise ValueError("Confira a simulação.")
        return self._guardar(p, pedido.id)
