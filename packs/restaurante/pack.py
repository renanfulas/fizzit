"""Da proposta conferida ao texto para o atendente. Função pura, sem consulta nem relógio."""

from __future__ import annotations

from contracts.catalogo import Disponibilidade, ItemDeCatalogo, chave_de_texto
from contracts.dinheiro import Moeda, Money
from contracts.pack import (
    Encaminhamento,
    EntradaDoPack,
    ManifestoDoPack,
    PedidoDeEscolha,
    Sugestao,
)
from contracts.proposta import MotivoDePessoa
from packs.restaurante.manifesto import CONSULTAR_INFORMACAO, CONSULTAR_ITEM, MANIFESTO

LIMITE_DO_TEXTO = 4000
"""O de ``contracts.pack.TextoAoAtendente``."""

_SIMBOLO = {Moeda.BRL: "R$"}

_NAO_LOCALIZADO = "Não localizei esse item no cardápio desta loja."
_PARTE_NAO_LOCALIZADA = "Nem tudo o que você citou foi localizado no cardápio desta loja."
_PERGUNTA = "Qual destas opções você quer?"
_FALTA_O_RESTO = "Ainda não respondi o resto da sua mensagem."


class PackRestaurante:
    """``Pack`` v1 do segmento restaurante. Também é a fábrica do entry point ``fizzit.packs``."""

    @property
    def manifesto(self) -> ManifestoDoPack:
        return MANIFESTO

    def avaliar(self, entrada: EntradaDoPack) -> Sugestao | PedidoDeEscolha | Encaminhamento:
        """Uma pessoa vem antes da escolha, e a escolha antes da sugestão.

        Assim nenhuma parte da mensagem que precisa de uma pessoa some atrás de uma resposta
        parcial. Com mais de uma ambiguidade, pergunta a primeira.
        """
        proposta = entrada.proposta
        if proposta.pessoa is not None:
            return Encaminhamento(motivo=proposta.pessoa)

        catalogo = {i.id: i for i in entrada.itens.itens} if entrada.itens else {}
        aprovadas = {i.id: i for i in entrada.informacoes.itens} if entrada.informacoes else {}
        linhas: list[str] = []
        citados: list[str] = []
        ambiguos: list[list[ItemDeCatalogo]] = []
        falta_item = False
        for intencao in proposta.intencoes:
            falta_item |= intencao.nome == CONSULTAR_ITEM and not intencao.itens
            for proposto in intencao.itens:
                achados = [catalogo[id] for id in proposto.candidatos if id in catalogo]
                if len(achados) > 1:
                    ambiguos.append(achados)
                elif not achados:
                    falta_item = True
                elif len(proposto.candidatos) > 1:
                    # O candidato que sumiu podia ser o que o cliente quis.
                    return Encaminhamento(motivo=MotivoDePessoa.FORA_DO_ALCANCE)
                else:
                    linha = _linha(achados[0], proposto.quantidade)
                    # Sem quantidade, o mesmo item citado de novo não diz nada novo.
                    if proposto.quantidade is not None or linha not in linhas:
                        linhas.append(linha)
                    citados.append(achados[0].id)
            if intencao.nome == CONSULTAR_INFORMACAO and not intencao.informacoes:
                return Encaminhamento(motivo=MotivoDePessoa.SEM_INFORMACAO)
            for id in intencao.informacoes:
                if id not in aprovadas:
                    return Encaminhamento(motivo=MotivoDePessoa.SEM_INFORMACAO)
                if aprovadas[id].texto not in linhas:
                    linhas.append(aprovadas[id].texto)

        if ambiguos:
            opcoes = ambiguos[0]
            pergunta = [_PERGUNTA, *(_linha(opcao) for opcao in opcoes)]
            if linhas or falta_item or len(ambiguos) > 1:
                pergunta.append(_FALTA_O_RESTO)
            return PedidoDeEscolha(
                texto="\n".join(pergunta), opcoes=tuple(opcao.id for opcao in opcoes)
            )

        if falta_item:
            linhas.append(_PARTE_NAO_LOCALIZADA if linhas else _NAO_LOCALIZADO)
        texto = "\n".join(linhas)
        if len(texto) > LIMITE_DO_TEXTO:
            return Encaminhamento(motivo=MotivoDePessoa.FORA_DO_ALCANCE)
        return Sugestao(
            texto=texto,
            itens=tuple(dict.fromkeys(citados)),
            informacoes=proposta.ids_de_informacoes,
        )


def _linha(item: ItemDeCatalogo, quantidade: int | None = None) -> str:
    """Nome, preço de uma unidade e aviso de esgotado, só com dado do catálogo.

    Não soma total: total é do pedido, com preço decomposto (ADR-09).
    """
    nome = formatar_nome_do_item(item.nome, item.variacao)
    texto = f"{nome}: {formatar_preco(item.preco)}"
    if quantidade is not None and quantidade > 1:
        texto = f"{quantidade} x {texto} cada"
    if item.disponibilidade is Disponibilidade.ESGOTADO:
        texto += ", esgotado agora"
    return texto


def formatar_nome_do_item(nome: str, variacao: str | None) -> str:
    """Mostra a variação quando o fim do nome ainda não a identifica."""
    if variacao and not f" {chave_de_texto(nome)}".endswith(f" {chave_de_texto(variacao)}"):
        return f"{nome} ({variacao})"
    return nome


def formatar_preco(preco: Money) -> str:
    sinal = "-" if preco.centavos < 0 else ""
    reais, centavos = divmod(abs(preco.centavos), 100)
    inteiro = f"{reais:,}".replace(",", ".")
    return f"{sinal}{_SIMBOLO[preco.moeda]} {inteiro},{centavos:02}"
