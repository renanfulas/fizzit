"""Pack falso e casos de contrato compartilhados. Contrato: pack v1.

``PackFalso`` é um pack sem segmento, para o core testar o agente sem importar ``packs/``.
``casos_do_pack`` são as verificações para qualquer pack que responda sobre itens e informações.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from contracts.catalogo import (
    Disponibilidade,
    EscopoDoCatalogo,
    ItemDeCatalogo,
    ItensConsultados,
)
from contracts.fakes.canal import CasoDeContrato
from contracts.fakes.catalogo import escopo_ficticio, item_ficticio
from contracts.fakes.informacoes import HORARIO_FICTICIO
from contracts.informacoes import InformacaoAprovada, InformacoesAprovadas
from contracts.pack import (
    CapacidadeDoPack,
    Encaminhamento,
    EntradaDoPack,
    IntencaoDeclarada,
    ManifestoDoPack,
    Pack,
    PedidoDeEscolha,
    Sugestao,
    conferir_proposta,
    conferir_resposta,
)
from contracts.proposta import IntencaoProposta, ItemProposto, MotivoDePessoa, Proposta

INTENCAO_DE_ITEM = "consultar_item"
INTENCAO_DE_INFORMACAO = "consultar_informacao"

_MANIFESTO = ManifestoDoPack(
    nome="pack_falso",
    versao="1.0.0",
    versao_do_payload=1,
    instrucoes="Atenda com frases curtas.",
    intencoes=(
        IntencaoDeclarada(
            nome=INTENCAO_DE_ITEM, descricao="Pergunta sobre um item.", usa_itens=True
        ),
        IntencaoDeclarada(
            nome=INTENCAO_DE_INFORMACAO, descricao="Pergunta sobre a loja.", usa_itens=False
        ),
    ),
    capacidades=frozenset({CapacidadeDoPack.CATALOGO, CapacidadeDoPack.INFORMACOES_APROVADAS}),
)


class PackFalso:
    """``Pack`` v1 mínimo, sem regra de segmento."""

    @property
    def manifesto(self) -> ManifestoDoPack:
        return _MANIFESTO

    def avaliar(self, entrada: EntradaDoPack) -> Sugestao | PedidoDeEscolha | Encaminhamento:
        if entrada.proposta.pessoa is not None:
            return Encaminhamento(motivo=entrada.proposta.pessoa)
        itens = {i.id: i for i in entrada.itens.itens} if entrada.itens else {}
        informacoes = {i.id: i for i in entrada.informacoes.itens} if entrada.informacoes else {}
        linhas: list[str] = []
        citados: list[str] = []
        for intencao in entrada.proposta.intencoes:
            for proposto in intencao.itens:
                achados = [itens[c] for c in proposto.candidatos if c in itens]
                if len(achados) > 1:
                    nomes = " ou ".join(item.nome for item in achados)
                    return PedidoDeEscolha(
                        texto=f"Qual deles: {nomes}?", opcoes=tuple(item.id for item in achados)
                    )
                if len(proposto.candidatos) > 1 and achados:
                    return Encaminhamento(motivo=MotivoDePessoa.FORA_DO_ALCANCE)
                linhas.append(_linha(achados[0]) if achados else _NAO_LOCALIZADO)
                citados += [item.id for item in achados]
            if intencao.nome == INTENCAO_DE_ITEM and not intencao.itens:
                linhas.append(_NAO_LOCALIZADO)
            if intencao.nome == INTENCAO_DE_INFORMACAO and not intencao.informacoes:
                return Encaminhamento(motivo=MotivoDePessoa.SEM_INFORMACAO)
            for assunto in intencao.informacoes:
                if assunto not in informacoes:
                    return Encaminhamento(motivo=MotivoDePessoa.SEM_INFORMACAO)
                linhas.append(informacoes[assunto].texto)
        return Sugestao(
            texto="\n".join(linhas),
            itens=tuple(dict.fromkeys(citados)),
            informacoes=entrada.proposta.ids_de_informacoes,
        )


_NAO_LOCALIZADO = "Não localizei esse item no catálogo desta loja."


def _linha(item: ItemDeCatalogo) -> str:
    preco = f"R$ {item.preco.centavos // 100},{item.preco.centavos % 100:02}"
    esgotado = item.disponibilidade is Disponibilidade.ESGOTADO
    return f"{item.nome}: {preco}" + (" (esgotado agora)" if esgotado else "")


# ---------------------------------------------------------------------------------------------
# Casos de contrato
# ---------------------------------------------------------------------------------------------


def entrada_ficticia(
    proposta: Proposta,
    *itens: ItemDeCatalogo,
    informacoes: tuple[InformacaoAprovada, ...] = (),
    escopo: EscopoDoCatalogo | None = None,
) -> EntradaDoPack:
    """Entrada como o servidor a monta: ``itens`` são o catálogo da loja.

    Id proposto que não está entre os itens vai para ``nao_encontrados``.
    """
    onde = escopo or escopo_ficticio()
    por_id = {item.id: item for item in itens}
    ids = proposta.ids_de_itens
    return EntradaDoPack(
        proposta=proposta,
        itens=ItensConsultados(
            escopo=onde,
            versao=1,
            itens=tuple(por_id[i] for i in ids if i in por_id),
            nao_encontrados=tuple(i for i in ids if i not in por_id),
        ),
        informacoes=InformacoesAprovadas(escopo=onde, versao="config-0001", itens=informacoes),
    )


def _exigir(condicao: bool, mensagem: str) -> None:
    if not condicao:
        raise AssertionError(mensagem)


def casos_do_pack(*, intencao_de_item: str, intencao_de_informacao: str) -> list[CasoDeContrato]:
    """Verificações de ``Pack`` v1. Cada caso recebe o pack.

    ``intencao_de_item`` é uma intenção do manifesto que pergunta sobre itens;
    ``intencao_de_informacao``, uma que se responde com informação aprovada.
    """
    pequena = item_ficticio("P", "Torta pequena", 1250, grupo="Torta", variacao="Pequena")
    grande = item_ficticio("G", "Torta grande", 2200, grupo="Torta", variacao="Grande")

    def sobre(*candidatos: str) -> Proposta:
        itens = (ItemProposto(candidatos=candidatos),) if candidatos else ()
        return Proposta(intencoes=(IntencaoProposta(nome=intencao_de_item, itens=itens),))

    def assunto(id: str) -> Proposta:
        return Proposta(
            intencoes=(IntencaoProposta(nome=intencao_de_informacao, informacoes=(id,)),)
        )

    def avaliar(pack: Pack, entrada: EntradaDoPack) -> Any:
        conferir_proposta(entrada.proposta, pack.manifesto)
        resposta = pack.avaliar(entrada)
        conferir_resposta(entrada, resposta)
        _exigir(pack.avaliar(entrada) == resposta, "a mesma entrada deu outra resposta")
        return resposta

    def com(*entradas: EntradaDoPack) -> Callable[[Pack], Any]:
        return lambda pack: [avaliar(pack, entrada) for entrada in entradas]

    def verificar_manifesto(saida: Any) -> None:
        _exigir(isinstance(saida[0], ManifestoDoPack), "manifesto de outro tipo")
        _exigir(saida[0] == saida[1], "o manifesto mudou entre leituras")
        usa_itens = {i.nome: i.usa_itens for i in saida[0].intencoes}
        _exigir(usa_itens.get(intencao_de_item) is True, "intenção de item sem usa_itens")
        _exigir(intencao_de_informacao in usa_itens, "intenção de informação não declarada")

    motivos = tuple(MotivoDePessoa)

    def verificar_pessoa(saida: Any) -> None:
        _exigir(
            saida == [Encaminhamento(motivo=motivo) for motivo in motivos],
            f"pedido de pessoa ignorado: {saida!r}",
        )

    def verificar_preco(saida: Any) -> None:
        barata, cara = saida
        for resposta in saida:
            _exigir(isinstance(resposta, Sugestao), f"item único sem sugestão: {resposta!r}")
            _exigir(resposta.itens == ("G",) and grande.nome in resposta.texto, "item não citado")
        _exigir(barata.texto != cara.texto, "o preço do texto não vem do catálogo")

    def verificar_esgotado(saida: Any) -> None:
        disponivel, esgotado = saida
        _exigir(not isinstance(esgotado, PedidoDeEscolha), "esgotado virou escolha")
        _exigir(disponivel != esgotado, "item esgotado respondido como disponível")
        if isinstance(esgotado, Sugestao):
            _exigir(pequena.nome not in esgotado.texto, "trocou o item esgotado por outro")

    def verificar_escolha(saida: Any) -> None:
        for resposta in saida:
            _exigir(isinstance(resposta, PedidoDeEscolha), f"escolheu pelo cliente: {resposta!r}")
            _exigir(set(resposta.opcoes) == {"P", "G"}, "opções diferentes dos candidatos")

    def verificar_fora_da_loja(saida: Any) -> None:
        for resposta in saida:
            _exigir(not isinstance(resposta, PedidoDeEscolha), "ofereceu escolha sem opção")
            if isinstance(resposta, Sugestao):
                _exigir(resposta.itens == (), "citou item que não existe na loja")
                _exigir("item-de-outra-loja" not in resposta.texto, "exibiu id não conferido")

    def verificar_informacao(saida: Any) -> None:
        aprovada, ausente = saida
        _exigir(isinstance(aprovada, Sugestao), f"informação aprovada sem sugestão: {aprovada!r}")
        _exigir(HORARIO_FICTICIO.texto in aprovada.texto, "texto aprovado foi alterado")
        _exigir(aprovada.informacoes == (HORARIO_FICTICIO.id,), "informação não citada")
        _exigir(isinstance(ausente, Encaminhamento), f"informação ausente respondida: {ausente!r}")

    mais_cara = item_ficticio("G", "Torta grande", 2450, grupo="Torta", variacao="Grande")
    esgotada = item_ficticio(
        "G", "Torta grande", 2200, esgotado=True, grupo="Torta", variacao="Grande"
    )
    return [
        CasoDeContrato(
            "manifesto estável", lambda pack: (pack.manifesto, pack.manifesto), verificar_manifesto
        ),
        CasoDeContrato(
            "pedido de pessoa encaminha com o mesmo motivo",
            com(*(entrada_ficticia(Proposta(pessoa=motivo)) for motivo in motivos)),
            verificar_pessoa,
        ),
        CasoDeContrato(
            "preço do texto vem do catálogo",
            com(entrada_ficticia(sobre("G"), grande), entrada_ficticia(sobre("G"), mais_cara)),
            verificar_preco,
        ),
        CasoDeContrato(
            "item esgotado é dito esgotado",
            com(
                entrada_ficticia(sobre("G"), grande, pequena),
                entrada_ficticia(sobre("G"), esgotada, pequena),
            ),
            verificar_esgotado,
        ),
        CasoDeContrato(
            "ambiguidade pede escolha",
            com(
                entrada_ficticia(sobre("P", "G"), pequena, grande),
                entrada_ficticia(sobre("G", "P"), pequena, esgotada),
            ),
            verificar_escolha,
        ),
        CasoDeContrato(
            "item fora da loja não é exibido",
            com(
                entrada_ficticia(sobre("item-de-outra-loja"), grande),
                entrada_ficticia(sobre(), grande),
            ),
            verificar_fora_da_loja,
        ),
        CasoDeContrato(
            "informação só com texto aprovado",
            com(
                entrada_ficticia(assunto("horario"), informacoes=(HORARIO_FICTICIO,)),
                entrada_ficticia(assunto("frete"), informacoes=(HORARIO_FICTICIO,)),
            ),
            verificar_informacao,
        ),
    ]
