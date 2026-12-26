"""Lista do que a pessoa pausa à mão em cada aplicativo de venda. Nada aqui chama provedor."""

import json
import re
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit
from uuid import uuid4

from pydantic import Field, TypeAdapter, field_validator

from .fala import Item, normalizar
from .indicadores import Dados

type Acao = Literal["pausar", "reativar"]
_LIGACOES = {"de", "do", "da", "com", "e"}


class Aplicativo(Dados):
    id: str = Field(pattern=r"^[a-z0-9-]{1,20}$")
    nome: str = Field(min_length=2, max_length=30)
    link: str = Field(max_length=500)

    @field_validator("link")
    @classmethod
    def endereco_seguro(cls, link: str) -> str:
        partes = urlsplit(link)
        if partes.scheme != "https" or not partes.hostname or partes.username or partes.password:
            raise ValueError("Use um endereço https, sem usuário nem senha.")
        return link


# Página inicial dos painéis. O endereço exato do cardápio depende da loja e vem de `--apps`.
APLICATIVOS = (
    Aplicativo(id="ifood", nome="iFood", link="https://portal.ifood.com.br/"),
    Aplicativo(id="99food", nome="99Food", link="https://merchant.99app.com/pt-BR/store"),
    Aplicativo(id="keeta", nome="Keeta", link="https://merchant.mykeeta.com/"),
)


def ler_aplicativos(arquivo: Path) -> tuple[Aplicativo, ...]:
    dados = json.loads(arquivo.read_text(encoding="utf-8"))
    apps = TypeAdapter(list[Aplicativo]).validate_python(dados)
    if not 1 <= len(apps) <= 6 or len({a.id for a in apps}) != len(apps):
        raise ValueError("Informe de um a seis aplicativos, cada um com um id diferente.")
    return tuple(apps)


class Marcacao(Dados):
    lista: str = Field(pattern=r"^[a-f0-9]{32}$")
    app: str = Field(max_length=20)
    feito: bool


class Lista:
    def __init__(self, acao: Acao, itens: tuple[Item, ...]) -> None:
        self.id = uuid4().hex
        self.acao = acao
        self.itens = itens
        self.feitos: set[str] = set()


def _palavras(nome: str) -> list[str]:
    return re.findall(r"[a-z0-9]+", normalizar(nome))


def termo_de_busca(itens: tuple[Item, ...]) -> str:
    """A palavra que acha todos os itens na busca do aplicativo, com a grafia do cardápio."""
    if len(itens) > 1:
        for palavra in reversed(itens[0].nome.split()):
            chave = normalizar(palavra)
            if chave not in _LIGACOES and all(chave in _palavras(i.nome) for i in itens):
                return palavra.lower()
    return itens[0].nome


class Pausas:
    """Listas em aberto da sessão. Marcar registra só o que a pessoa disse ter feito."""

    def __init__(self, apps: tuple[Aplicativo, ...] = APLICATIVOS) -> None:
        self.apps = apps
        self.listas: list[Lista] = []

    def registrar(self, antes: tuple[Item, ...], alterados: tuple[Item, ...]) -> None:
        atuais = {i.id: i.disponivel for i in antes}
        mudou = [i for i in alterados if i.id in atuais and atuais[i.id] != i.disponivel]
        ids = {i.id for i in mudou}
        # A mudança mais nova do item vale. A lista antiga não pode pedir o contrário.
        for lista in self.listas:
            lista.itens = tuple(i for i in lista.itens if i.id not in ids)
        self.listas = [li for li in self.listas if li.itens]
        acoes: tuple[tuple[Acao, bool], ...] = (("pausar", False), ("reativar", True))
        for acao, disponivel in acoes:
            itens = tuple(i for i in mudou if i.disponivel is disponivel)
            if itens:
                self.listas.append(Lista(acao, itens))
        completas = [li for li in self.listas if len(li.feitos) == len(self.apps)]
        for lista in completas[:-5]:
            self.listas.remove(lista)

    def marcar(self, marcacao: Marcacao) -> None:
        lista = next((li for li in self.listas if li.id == marcacao.lista), None)
        if not lista or marcacao.app not in {a.id for a in self.apps}:
            raise ValueError("Essa lista mudou. Confira a lista atual.")
        if marcacao.feito:
            lista.feitos.add(marcacao.app)
        else:
            lista.feitos.discard(marcacao.app)

    def estado(self) -> dict[str, object]:
        return {
            "listas": [
                {
                    "id": li.id,
                    "acao": li.acao,
                    "itens": [i.nome for i in li.itens],
                    "busca": termo_de_busca(li.itens),
                    "apps": [
                        {"id": a.id, "nome": a.nome, "link": a.link, "feito": a.id in li.feitos}
                        for a in self.apps
                    ],
                }
                for li in self.listas
            ],
            "faltam": sum(len(self.apps) - len(li.feitos) for li in self.listas),
        }


def _com_ingrediente(termo: str, itens: tuple[Item, ...]) -> list[Item]:
    """Itens que levam o ingrediente. `torta` é o próprio produto, então não entra aqui."""
    alvo = _palavras(termo)
    achados = []
    for item in itens:
        nome = _palavras(item.nome)
        if nome == alvo:
            achados.append(item)
            continue
        posicoes = [
            i for i in range(len(nome) - len(alvo) + 1) if alvo and nome[i : i + len(alvo)] == alvo
        ]
        if any(i > 0 and nome[i - 1] in _LIGACOES for i in posicoes):
            achados.append(item)
        elif posicoes:
            return []
    return achados


def interpretar_ingrediente(texto: str, itens: tuple[Item, ...]) -> tuple[Item, ...] | None:
    """`Acabou o morango` atinge todos os itens com morango. None deixa a fala seguir o fluxo."""
    frase = normalizar(texto).strip(" .!")
    partes = re.fullmatch(r"(acabou|voltou) (.+)|(.+) (acabou|voltou)", frase)
    if not partes:
        return None
    volta = (partes[1] or partes[4]) == "voltou"
    achados: dict[str, Item] = {}
    varios = False
    for trecho in re.split(r", | e ", partes[2] or partes[3]):
        encontrados = _com_ingrediente(re.sub(r"^(?:a|o|as|os) ", "", trecho), itens)
        if not encontrados:
            return None
        varios = varios or len(encontrados) > 1
        achados.update({i.id: i for i in encontrados})
    novos = tuple(
        i.model_copy(update={"disponivel": volta})
        for i in achados.values()
        if i.disponivel != volta
    )
    return novos if varios and novos else None
