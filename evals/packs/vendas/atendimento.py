"""Uma conversa fictícia por sessão. O pedido só existe na memória deste processo."""

import re
from collections.abc import Callable
from contextlib import AbstractContextManager, nullcontext
from dataclasses import dataclass
from hashlib import sha256
from secrets import token_hex
from threading import Lock
from time import monotonic
from typing import Literal, Self

from pydantic import Field, model_validator

from contracts.privacidade import redigir_cartoes
from evals.packs.gerente.fala import normalizar
from evals.packs.gerente.inferencia import Gerar

from .leitura import (
    Alteracao,
    Ambiguidade,
    Dados,
    Leitura,
    Pergunta,
    citados,
    interpretar,
    quantidade_curta,
)


@dataclass(frozen=True)
class Produto:
    nome: str
    descricao: str
    centavos: int
    disponivel: bool = True
    moeda: str = "BRL"


type AbrirCatalogo = Callable[[], AbstractContextManager[dict[str, Produto]]]


CARDAPIO = {
    "P": Produto("Torta pequena", "Porção individual", 1350),
    "G": Produto("Torta grande", "Torta inteira", 4200, False),
    "CF": Produto("Café coado", "Xícara de 150 ml", 500),
    "SL": Produto("Suco de laranja", "Copo de 300 ml", 750),
    "PQ": Produto("Pão de queijo", "Pacote com 6", 650),
}

_TRANSFERENCIA = re.compile(
    r"\b((?:falar|conversar) com (?:uma? )?(?:pessoa|atendente|humano|alguem)|"
    r"atendimento humano|(?:chama(?:r)?|chame) (?:uma? )?(?:pessoa|atendente|alguem))\b"
)
_NEGOU_TRANSFERENCIA = re.compile(
    r"\b(?:nao|nem) (?:(?:quero|preciso|precisa|vou|pode)(?: mais)?(?: de)? )?$"
)


def dinheiro(valor: int) -> str:
    return f"R$ {valor // 100},{valor % 100:02d}"


def vitrine(produtos: dict[str, Produto] | None = None) -> list[dict[str, object]]:
    return [
        dict(
            id=k,
            nome=p.nome,
            descricao=p.descricao,
            preco=dinheiro(p.centavos),
            disponivel=p.disponivel,
        )
        for k, p in (CARDAPIO if produtos is None else produtos).items()
    ]


class Entrada(Dados):
    evento: str = Field(pattern=r"^[0-9a-f]{32}$")
    versao: int = Field(ge=0)
    acao: Literal[
        "falar",
        "mais",
        "menos",
        "remover",
        "escolher",
        "voltar",
        "ver",
        "revisar",
        "confirmar",
        "limpar",
    ]
    texto: str = Field(default="", max_length=360)
    alvo: str = Field(default="", max_length=64)

    @model_validator(mode="after")
    def conferir(self) -> Self:
        if self.acao == "falar":
            if not self.texto.strip() or self.alvo or redigir_cartoes(self.texto) != self.texto:
                raise ValueError("Mensagem inválida.")
        elif self.texto or (
            not re.fullmatch(r"[A-Za-z0-9_-]{1,40}", self.alvo) or self.alvo == "T"
            if self.acao in {"mais", "menos", "remover"}
            else not re.fullmatch(r"[0-9a-f]{32}", self.alvo)
            if self.acao in {"escolher", "confirmar"}
            else bool(self.alvo)
        ):
            raise ValueError("Ação inválida.")
        return self


@dataclass(frozen=True)
class Revisao:
    chave: str
    limite: float
    linhas: tuple[tuple[str, int, Produto], ...]


type RegistrarPedido = Callable[[Revisao], str]


@dataclass(frozen=True)
class Escolha:
    chave: str
    pergunta: str
    rotulo: str
    itens: tuple[Alteracao, ...]
    consulta: bool
    alternativa: bool = True
    referencias: tuple[tuple[str, Produto], ...] = ()


class Conversa:
    def __init__(
        self,
        gerar: Gerar | None,
        catalogo: dict[str, Produto] | None = None,
        *,
        abrir_catalogo: AbrirCatalogo | None = None,
        registrar_pedido: RegistrarPedido | None = None,
    ):
        self.gerar = gerar
        self.catalogo = CARDAPIO.copy() if catalogo is None else catalogo
        self.abrir_catalogo = abrir_catalogo
        self.registrar_pedido = registrar_pedido
        self.pedido: str | None = None
        self.carrinho: dict[str, int] = {}
        self.versao = 0
        self.revisao: Revisao | None = None
        self.escolha: Escolha | None = None
        self.ambiguidade: Ambiguidade | None = None
        self.foco = ""
        self.fim: Literal["", "confirmado", "humano"] = ""
        self.trava = Lock()
        self.vistos: dict[str, tuple[bytes, dict[str, object]]] = {}
        self.ultimo_acesso = monotonic()

    def _vitrine(self) -> AbstractContextManager[dict[str, Produto]]:
        return self.abrir_catalogo() if self.abrir_catalogo else nullcontext(self.catalogo)

    def _disponivel(self, codigo: str) -> bool:
        item = self.catalogo.get(codigo)
        return item is not None and item.disponivel

    def _revisar(self) -> None:
        if not self.carrinho:
            self.revisao = None
            return
        self.revisao = Revisao(
            token_hex(16),
            monotonic() + 600,
            tuple((k, n, self.catalogo[k]) for k, n in self.carrinho.items()),
        )

    def estado(self, mensagem: str = "") -> dict[str, object]:
        r = self.revisao
        linhas = r.linhas if r else ()
        total = sum(n * p.centavos for _, n, p in linhas)
        e = self.escolha
        return {
            "mensagem": mensagem,
            "versao": self.versao,
            "cardapio": vitrine(self.catalogo),
            "fim": self.fim,
            "pedido": self.pedido,
            "itens": [
                {
                    "id": k,
                    "qtd": n,
                    "nome": p.nome,
                    "descricao": p.descricao,
                    "valor": dinheiro(n * p.centavos),
                    "disponivel": self._disponivel(k),
                }
                for k, n, p in linhas
            ],
            "total": dinheiro(total),
            "confirmar": r.chave
            if r
            and not (self.fim or e or self.ambiguidade)
            and monotonic() < r.limite
            and all(self._disponivel(k) for k, _, _ in linhas)
            else "",
            "escolha": {"chave": e.chave, "rotulo": e.rotulo, "pergunta": e.pergunta}
            if e
            else None,
        }

    def resposta_vigente(self, versao: int) -> bool:
        """Confere a resposta recusada sem recriar a oferta nem renovar o prazo da revisão."""
        if versao != self.versao or self.fim == "humano":
            return False
        if self.fim == "confirmado":
            return True  # O aviso registra uma confirmação que já ocorreu.
        with self._vitrine() as catalogo:
            if self.escolha:
                return all(catalogo.get(k) == p for k, p in self.escolha.referencias)
            if self.revisao:
                return monotonic() < self.revisao.limite and all(
                    k in catalogo and catalogo[k].disponivel for k, _, _ in self.revisao.linhas
                )
            return True

    def responder(self, entrada: Entrada) -> dict[str, object]:
        if not self.trava.acquire(blocking=False):
            raise ValueError("O atendimento ainda está ocupado.")
        try:
            self.ultimo_acesso = monotonic()
            resumo = sha256(entrada.model_dump_json().encode()).digest()
            anterior = self.vistos.get(entrada.evento)
            if anterior:
                if resumo != anterior[0]:
                    raise ValueError("Evento divergente.")
                return anterior[1]
            if self.fim or entrada.versao != self.versao:
                raise ValueError("Revisão encerrada ou antiga.")
            try:
                with self._vitrine() as catalogo:
                    self.catalogo = catalogo
                texto = self._executar(entrada)
            except Pergunta as erro:
                texto = str(erro)
            self.versao += 1
            resposta = self.estado(texto)
            if len(self.vistos) >= 64:
                del self.vistos[next(iter(self.vistos))]
            self.vistos[entrada.evento] = (resumo, resposta)
            return resposta
        finally:
            self.trava.release()

    def _executar(self, entrada: Entrada) -> str:
        acao, alvo = entrada.acao, entrada.alvo
        if acao == "confirmar":
            with self._vitrine() as catalogo:
                self.catalogo = catalogo
                r = self.revisao
                if (
                    not r
                    or self.escolha
                    or self.ambiguidade
                    or alvo != r.chave
                    or monotonic() >= r.limite
                ):
                    raise Pergunta("Esta confirmação não vale mais. Confira o pedido atual.")
                if any(not self._disponivel(k) for k, _, _ in r.linhas):
                    raise Pergunta("Um item esgotou. Remova esse item para continuar.")
                if self.registrar_pedido is not None:
                    self.pedido = self.registrar_pedido(r)
                self.fim = "confirmado"
                if self.pedido is not None:
                    return "Pedido enviado à loja de teste. Aguarde o aceite."
                return "Pedido confirmado na simulação. Sem cobrança ou envio à loja."
        pendencia, self.ambiguidade = self.ambiguidade, None
        if acao == "escolher":
            if not self.escolha or self.escolha.chave != alvo:
                raise Pergunta("A opção mudou. Confira a última mensagem.")
            return self._escolher()
        if acao == "voltar":
            self.escolha = None
            return "Tudo bem, mantive o pedido como estava."
        if acao == "limpar":
            self.carrinho = {}
            self.escolha = self.revisao = None
            self.foco = ""
            return "Esvaziei o pedido. O que você gostaria de pedir agora?"
        if acao in ("revisar", "ver"):
            return self._mostrar_pedido(recalcular=acao == "revisar")
        if acao in ("mais", "menos", "remover"):
            operacao = {"mais": "somar", "menos": "diminuir", "remover": "tirar"}[acao]
            item = Alteracao.model_validate({"item": alvo, "acao": operacao, "qtd": 1})
            return self._aplicar((item,))
        frase = normalizar(entrada.texto).strip(" !.,?")
        pedidos_humanos = tuple(_TRANSFERENCIA.finditer(frase))
        if any(
            not _NEGOU_TRANSFERENCIA.search(frase[: pedido.start()]) for pedido in pedidos_humanos
        ):
            self.fim = "humano"
            self.escolha = None
            return "Parei o atendimento automático. Este teste não tem uma equipe conectada."
        if pedidos_humanos:
            return "Tudo bem, podemos continuar por aqui."
        if frase in {
            "cancela tudo",
            "cancelar pedido",
            "cancela o pedido",
            "esvaziar",
            "limpar pedido",
        }:
            return "Para remover todos os itens, toque em Esvaziar pedido."
        if self.escolha:
            if not self.escolha.alternativa and len(self.escolha.itens) == 1:
                corrigir = quantidade_curta(frase)
                if corrigir:
                    item = self.escolha.itens[0].model_copy(update={"qtd": corrigir})
                    return self._aplicar((item,), consulta=True, escolha=self.escolha)
            tamanho = re.fullmatch(
                r"(?:(?:pode ser|quero|prefiro) )?(?:a |as |(\w+) )?"
                r"(?:tortas? )?(?:pequenas?|menor|pequeninha)(?: mesmo)?",
                frase,
            )
            if self.escolha.alternativa and tamanho:
                if tamanho[1]:
                    qtd = quantidade_curta(tamanho[1])
                    if not qtd:
                        raise Pergunta("Quantas tortas pequenas você quer?")
                    alterados = tuple(
                        i.model_copy(update={"qtd": qtd}) if i.item == "P" else i
                        for i in self.escolha.itens
                    )
                    return self._aplicar(alterados, self.escolha.consulta, escolha=self.escolha)
                return self._escolher()
            if not self.escolha.alternativa and re.fullmatch(
                r"(?:sim[, ]+)?(?:pode )?(?:colocar|incluir|adicionar|adiciona|coloca|quero)"
                r"(?: sim| por favor)?",
                frase,
            ):
                return self._escolher()
            if frase in {"nao", "nao quero", "deixa pra la", "cancelar"}:
                self.escolha = None
                return "Tudo bem. Mantive o pedido anterior."
            if frase in {"sim", "ok", "confirmar", "pode ser"}:
                return "Confira a opção abaixo. Seu pedido ainda não mudou."
        if re.fullmatch(
            r"(?:(?:oi|ola)[, ]+)?(?:o que (?:voce )?(?:recomenda|sugere|indica|combina)|"
            r"(?:tem )?alguma sugestao|algo (?:pra|para) acompanhar)"
            r"(?: (?:pra acompanhar|para acompanhar|com)(?: (?:o |a |meu )?"
            r"(?:cafe|suco|torta|pao de queijo))?)?",
            frase,
        ):
            return self._sugerir(frase)
        foco = self.foco
        varios = [k for k, n in self.carrinho.items() if n > 1]
        if len(varios) == 1 and re.search(r"\b(so|apenas) (um|uma|1)\b", frase):
            foco = varios[0]
        nomes = {k: p.nome for k, p in self.catalogo.items()}
        aliases = {
            k for k, original in CARDAPIO.items() if k in nomes and nomes[k] == original.nome
        }
        texto = entrada.texto
        if pendencia is not None:
            resolvido = pendencia.resolver(frase, nomes)
            if resolvido is not None:
                texto = resolvido
            elif re.fullmatch(r"(?:sim|ok|pode ser|o primeiro|o segundo)", frase):
                self.ambiguidade = pendencia
                return str(pendencia)
        try:
            leitura = interpretar(
                texto,
                self.carrinho.copy(),
                foco,
                self.gerar,
                nomes=nomes,
                aliases=aliases,
            )
        except Ambiguidade as ambiguidade:
            self.ambiguidade = ambiguidade
            raise
        return self._responder_leitura(leitura, nomes)

    def _mostrar_pedido(self, *, recalcular: bool) -> str:
        with self._vitrine() as catalogo:
            self.catalogo = catalogo
            self.escolha = None
            if recalcular:
                self._revisar()
            if not self.revisao:
                return "Ainda não há itens no pedido."
            if any(not self._disponivel(k) for k, _, _ in self.revisao.linhas):
                return "Um item esgotou. Remova esse item para continuar."
            if monotonic() >= self.revisao.limite:
                return "Esta revisão venceu. Toque em Revisar de novo."
            return "Confira seu pedido para retirada."

    def _opcao(
        self,
        pergunta: str,
        rotulo: str,
        itens: tuple[Alteracao, ...],
        *,
        consulta: bool = False,
        alternativa: bool = False,
    ) -> None:
        self.escolha = Escolha(
            token_hex(16),
            pergunta,
            rotulo,
            itens,
            consulta,
            alternativa,
            tuple((i.item, self.catalogo[i.item]) for i in itens),
        )

    def _sugerir(self, frase: str) -> str:
        """Combinações desta cafeteria, só quando o cliente pede uma sugestão."""
        ids = citados(frase) or set(self.carrinho)
        ordem = ("PQ", "P", "SL", "CF") if ids & {"CF", "SL"} else ("CF", "SL", "PQ", "P")
        for k in ordem:
            p = self.catalogo[k]
            if p.disponivel and k not in self.carrinho and k not in ids:
                item = Alteracao(item=k, acao="somar", qtd=1)
                self._opcao("Quer incluir no pedido?", "Adicionar", (item,))
                return (
                    f"Minha sugestão é {p.nome.lower()} · {p.descricao.lower()}, "
                    f"por {dinheiro(p.centavos)}."
                )
        return "Você já escolheu todas as opções disponíveis."

    def _responder_leitura(self, leitura: Leitura, nomes: dict[str, str]) -> str:
        if leitura.tipo == "menu":
            self.escolha = None
            return (
                "Hoje temos "
                + ", ".join(p.nome.lower() for p in self.catalogo.values() if p.disponivel)
                + ". O que você prefere?"
            )
        if leitura.tipo == "resumo":
            return self._mostrar_pedido(recalcular=False)
        if leitura.tipo == "duvida":
            return "Pode me dizer o produto e a quantidade? Mantive seu pedido como estava."
        return self._aplicar(tuple(leitura.itens), leitura.tipo == "consulta", nomes_lidos=nomes)

    def _escolher(self) -> str:
        e = self.escolha
        assert e
        return self._aplicar(e.itens, e.consulta, escolha=e)

    def _aplicar(
        self,
        itens: tuple[Alteracao, ...],
        consulta: bool = False,
        *,
        escolha: Escolha | None = None,
        nomes_lidos: dict[str, str] | None = None,
    ) -> str:
        with self._vitrine() as catalogo:
            self.catalogo = catalogo
            if escolha and any(catalogo.get(k) != p for k, p in escolha.referencias):
                self.escolha = None
                raise Pergunta("A oferta mudou. Consulte o item novamente para ver o preço atual.")
            if nomes_lidos is not None and any(
                i.item in catalogo and nomes_lidos.get(i.item) != catalogo[i.item].nome
                for i in itens
            ):
                raise Pergunta("O nome de um item mudou. Confira o cardápio e diga de novo.")
            return self._aplicar_vigente(itens, consulta)

    def _aplicar_vigente(self, itens: tuple[Alteracao, ...], consulta: bool) -> str:
        if any(i.item != "T" and i.item not in self.catalogo for i in itens):
            raise Pergunta("Não encontrei esse item. Confira o cardápio atual.")
        ajuste = tuple(
            com_item(i, "P")
            if i.item == "T" and "P" in self.carrinho and i.acao in ("tirar", "diminuir", "fixar")
            else i
            for i in itens
        )
        if len({i.item for i in ajuste}) != len(ajuste):
            raise Pergunta("Quantas unidades de cada item você quer no final?")
        if (
            consulta
            and {i.item for i in ajuste} == {"G", "P"}
            and not self.catalogo["G"].disponivel
        ):
            pequenas = tuple(i for i in ajuste if i.item == "P")
            return "A torta grande esgotou.\n" + self._aplicar_vigente(pequenas, consulta=True)
        for i in ajuste:
            if i.item == "T" or (i.item == "G" and not self.catalogo["G"].disponivel):
                if i.item == "G" and i.item in self.carrinho and i.acao in ("tirar", "diminuir"):
                    continue
                if i.acao in ("tirar", "diminuir"):
                    raise Pergunta("Essa torta não está no pedido. Mantive os outros itens.")
                if not self.catalogo["P"].disponivel or any(j.item == "P" for j in ajuste):
                    raise Pergunta("A grande esgotou. Prefere outro produto? Nada mudou.")
                rotulo = "Ver a pequena" if consulta else "Usar a pequena"
                pergunta = ("Qual tamanho você prefere? " if i.item == "T" else "") + (
                    "A torta grande esgotou. Temos a pequena por "
                    + dinheiro(self.catalogo["P"].centavos)
                    + ". Pode ser?"
                )
                novos = tuple(com_item(j, "P") if j.item == i.item else j for j in ajuste)
                self._opcao(pergunta, rotulo, novos, consulta=consulta, alternativa=True)
                return "Mantive o pedido anterior." if self.carrinho else ""
        if consulta:
            valores = [(self.catalogo[i.item], i.qtd) for i in ajuste]
            linhas = [
                f"{n} × {p.nome} · {dinheiro(p.centavos * n)}"
                if p.disponivel
                else p.nome + " esgotado"
                for p, n in valores
            ]
            if len(linhas) > 1 and all(p.disponivel for p, n in valores):
                linhas.append("Total de " + dinheiro(sum(p.centavos * n for p, n in valores)))
            self.escolha = None
            if all(p.disponivel for p, _ in valores):
                incluir = tuple(i.model_copy(update={"acao": "somar"}) for i in ajuste)
                self._opcao("Quer adicionar ao pedido?", "Adicionar", incluir)
            return "\n".join(linhas)
        novos_itens = self.carrinho.copy()
        for i in ajuste:
            k = i.item
            antes = novos_itens.get(k, 0)
            if not antes and i.acao in ("tirar", "diminuir"):
                raise Pergunta(
                    f"{self.catalogo[k].nome} não está no pedido. Não mudei os outros itens."
                )
            depois = {
                "somar": antes + i.qtd,
                "tirar": 0,
                "fixar": i.qtd,
                "diminuir": antes - i.qtd,
            }[i.acao]
            if not 0 <= depois <= 12:
                raise Pergunta("Confira as quantidades. O limite do teste é 12 por produto.")
            if depois:
                novos_itens[k] = depois
            else:
                del novos_itens[k]
        if any(
            not self._disponivel(k) and n > self.carrinho.get(k, 0) for k, n in novos_itens.items()
        ):
            raise Pergunta("Um item esgotou. Confira o cardápio antes de continuar.")
        tinha = bool(self.carrinho)
        self.carrinho = novos_itens
        self.foco = next(
            (i.item for i in reversed(ajuste) if i.item in novos_itens),
            next(iter(novos_itens), "") if len(novos_itens) == 1 else "",
        )
        self.escolha = None
        self._revisar()
        if not self.carrinho:
            return "Removi o último item. O que você gostaria de pedir?"
        return (
            "Atualizei seu pedido. Ficou assim."
            if tinha
            else "Combinado! Confira se entendi direitinho."
        )


def com_item(i: Alteracao, codigo: str) -> Alteracao:
    return i.model_copy(update={"item": codigo})
