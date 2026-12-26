"""Um diálogo fictício da equipe. O ensaio não fala com provedores nem autentica pessoas."""

import re
from collections.abc import Callable
from contextlib import AbstractContextManager
from dataclasses import dataclass
from datetime import datetime
from hashlib import sha256
from secrets import token_hex
from threading import Lock
from time import monotonic
from typing import Literal, Self

from pydantic import Field, model_validator

from contracts.canal import Escolha, Opcao, Texto
from contracts.privacidade import redigir_cartoes

from .fala import Item, ler_preco, normalizar
from .indicadores import Dados
from .livre import Duvida, Indisponivel
from .loja import Ensaio, Pedido, Proposta

type Saida = Texto | Escolha
type Leitor = Callable[[str, tuple[Item, ...]], tuple[Item, ...]]


class Fala(Dados):
    evento: str = Field(pattern=r"^[a-f0-9]{32}$")
    origem: Literal["texto", "audio", "botao"] = "texto"
    texto: str = Field(default="", max_length=360)
    opcao: str = Field(default="", max_length=64)

    @model_validator(mode="after")
    def conferir(self) -> Self:
        if self.origem == "botao":
            if self.texto or not re.fullmatch("[a-f0-9]{32}", self.opcao):
                raise ValueError("Botão inválido.")
        elif self.opcao or not self.texto.strip() or redigir_cartoes(self.texto) != self.texto:
            raise ValueError("Confira o conteúdo da fala.")
        return self


def _brl(valor: int) -> str:
    return f"R$ {valor // 100},{valor % 100:02d}"


def revisao(loja: Ensaio, proposta: Proposta) -> str:
    """Somente diferenças da revisão armazenada e horários calculados na loja."""
    atuais = {i.id: i for i in loja.itens}
    linhas = ["Confira as mudanças"]
    for item in proposta.alteracoes:
        antes = atuais.get(item.id)
        if not antes:
            linhas.append(f"{item.nome} · novo produto\n{_brl(item.centavos)} por unidade")
            continue
        mudancas = []
        if antes.centavos != item.centavos:
            mudancas.append(f"{_brl(antes.centavos)} → {_brl(item.centavos)}")
        if antes.disponivel != item.disponivel:
            mudancas.append("Volta à venda" if item.disponivel else "Esgotado · pausar vendas")
        linhas.append(item.nome + "\n" + "\n".join(mudancas))
    for aviso in loja.avisos_da_proposta(proposta):
        data = datetime.fromisoformat(aviso["data"])
        dia = ("segunda", "terça", "quarta", "quinta", "sexta", "sábado", "domingo")[data.weekday()]
        quando = "agora" if data <= loja.agora else f"{dia}, {data:%d/%m às %H:%M}"
        linhas.append(f"Lembrar de comprar {aviso['nome'].lower()}\n{quando.capitalize()}")
    if any(e.tipo == "voltou" for e in proposta.fatos):
        linhas.append("Encerrar os lembretes dos itens que voltaram.")
    return "\n\n".join(linhas)


@dataclass(frozen=True)
class Etapa:
    base: int
    ate: float
    menu: Escolha
    proposta: str = ""
    preco: str = ""
    variantes: tuple[str, ...] = ()


class Conversa:
    """Uma conversa local por loja. As opções opacas só existem nesta instância."""

    def __init__(
        self,
        loja: Ensaio,
        trava: AbstractContextManager[object],
        ler: Leitor,
        relogio: Callable[[], float] = monotonic,
    ) -> None:
        self.loja = loja
        self.trava = trava
        self.ler = ler
        self.relogio = relogio
        self.fila = Lock()
        self.etapa: Etapa | None = None
        self.vistos: dict[str, tuple[bytes, Saida]] = {}

    def _perguntar(
        self,
        corpo: str,
        rotulos: tuple[str, ...],
        *,
        proposta: str = "",
        preco: str = "",
        variantes: tuple[str, ...] = (),
    ) -> Escolha:
        menu = Escolha(
            corpo=corpo, opcoes=tuple(Opcao(id=token_hex(16), rotulo=r) for r in rotulos)
        )
        self.etapa = Etapa(self.loja.versao, self.relogio() + 600, menu, proposta, preco, variantes)
        return menu

    def _duvida(self, erro: Duvida, frase: str) -> Saida:
        if erro.dados["preco"]:
            return self._perguntar(str(erro), ("Cancelar",), preco=frase)
        nomes = erro.dados["opcoes"]
        trecho = erro.dados["trecho"]
        if isinstance(nomes, tuple) and 1 < len(nomes) <= 3 and isinstance(trecho, str) and trecho:
            padrao = re.compile(r"(?<!\w)" + re.escape(trecho) + r"(?!\w)", re.I)
            if len(padrao.findall(frase)) == 1 and all(len(n) <= 20 for n in nomes):
                frases = tuple(padrao.sub(n, frase) for n in nomes)
                return self._perguntar(str(erro), nomes, variantes=frases)
        return Texto(corpo=str(erro))

    def _vigente(self, e: Etapa) -> bool:
        return (
            e.base == self.loja.versao
            and self.relogio() < e.ate
            and (not e.proposta or e.proposta in self.loja.pendentes)
        )

    def atual(self) -> Escolha | None:
        with self.trava:
            e = self.etapa
            if e and self.loja.papel == "gerente" and self._vigente(e):
                return e.menu
        return None

    def _responder_etapa(self, entrada: Fala, frase: str) -> Saida | str:
        e = self.etapa
        if not e:
            if entrada.opcao:
                return Texto(corpo="Esse botão não está mais ativo. Confira a última mensagem.")
            return frase
        if not self._vigente(e):
            if e.proposta in self.loja.pendentes:
                self.loja.executar(Pedido(acao="recusar", id=e.proposta))
            self.etapa = None
            if not entrada.opcao and not e.preco:
                return frase
            return Texto(corpo="Essa revisão perdeu a validade. Envie a mudança de novo.")
        indice = next((i for i, o in enumerate(e.menu.opcoes) if o.id == entrada.opcao), None)
        if entrada.opcao and indice is None:
            return Texto(corpo="Botão antigo. Use a última mensagem para decidir.")
        if e.proposta:
            if indice is None:
                return e.menu.model_copy(
                    update={"corpo": "Use os botões para decidir.\n\n" + e.menu.corpo}
                )
            pedido = Pedido(acao="aprovar" if indice == 0 else "recusar", id=e.proposta)
            self.loja.executar(pedido)
            self.etapa = None
            if indice == 0:
                return Texto(corpo="Confirmado na simulação. Atualizei a Loja Norte.")
            if indice == 1:
                return Texto(
                    corpo="Descartei a revisão anterior. Como deve ficar? Mande a mudança completa."
                )
            return Texto(corpo="Descartado. A loja continua como estava.")
        if e.preco:
            if indice is not None:
                self.etapa = None
                return Texto(corpo="Cancelei a alteração. Nada mudou.")
            try:
                centavos = ler_preco(frase.rstrip("!.").replace(".", ","))
            except ValueError:
                return e.menu.model_copy(
                    update={"corpo": "Diga só o preço final, como doze reais."}
                )
            self.etapa = None
            return e.preco.rstrip(".!") + ". Preço final de " + _brl(centavos)[3:] + "."
        if indice is None:
            resposta = normalizar(frase).strip(".!").removeprefix("a ").removeprefix("o ")
            if resposta in {"cancelar", "desistir", "descartar"}:
                self.etapa = None
                return Texto(corpo="Cancelei a alteração. Nada mudou.")
            candidatas = [
                i
                for i, opcao in enumerate(e.menu.opcoes)
                if resposta and set(resposta.split()) <= set(normalizar(opcao.rotulo).split())
            ]
            if len(candidatas) != 1:
                return e.menu
            indice = candidatas[0]
        self.etapa = None
        return e.variantes[indice]

    def _turno(self, entrada: Fala) -> Saida:
        with self.trava:
            frase = self._responder_etapa(entrada, " ".join(entrada.texto.split()))
            if not isinstance(frase, str):
                return frase
            if normalizar(frase).strip(".!") in {"sim", "ok", "confirmo", "confirmar", "aprovar"}:
                return Texto(
                    corpo="A confirmação exige o botão de uma revisão. O que mudou na loja?"
                )
            if len(frase) > 360:
                return Texto(corpo="Envie a mudança em uma frase mais curta.")
            base, itens = self.loja.versao, self.loja.itens
        # Nenhuma espera pelo modelo com a loja travada.
        try:
            novos = self.ler(frase, itens)
        except Duvida as erro:
            with self.trava:
                if self.loja.versao != base or self.loja.papel != "gerente":
                    raise ValueError("Sessão alterada.") from None
                return self._duvida(erro, frase)
        with self.trava:
            if self.loja.versao != base:
                return Texto(corpo="O cardápio mudou durante a leitura. Envie a mudança de novo.")
            pedido = Pedido(
                acao="revisar", origem="audio" if entrada.origem == "audio" else "texto"
            )
            resultado = self.loja.executar(pedido, interpretados=novos)
            p = self.loja.pendentes[str(resultado["revisar"])]
            return self._perguntar(
                revisao(self.loja, p), ("Confirmar", "Corrigir", "Descartar"), proposta=p.id
            )

    def responder(self, entrada: Fala) -> Saida:
        if not self.fila.acquire(blocking=False):
            raise ValueError("Aguarde a resposta anterior.")
        try:
            if self.loja.papel != "gerente":
                raise ValueError("Sem acesso à conversa de gestão.")
            resumo = sha256(entrada.model_dump_json().encode()).digest()
            anterior = self.vistos.get(entrada.evento)
            if anterior:
                if anterior[0] != resumo:
                    raise ValueError("Evento divergente.")
                return anterior[1]
            try:
                saida = self._turno(entrada)
            except Indisponivel:
                saida = Texto(corpo="Não consegui interpretar agora. Tente novamente em instantes.")
            except ValueError:
                saida = Texto(corpo="Não foi possível concluir. Confira a loja e tente novamente.")
            if len(self.vistos) >= 128:
                del self.vistos[next(iter(self.vistos))]
            self.vistos[entrada.evento] = (resumo, saida)
            return saida
        finally:
            self.fila.release()
