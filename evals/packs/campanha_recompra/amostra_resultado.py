"""Vendas e mensagens fictícias das pessoas atribuídas no cenário da campanha."""

from dataclasses import replace
from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo

from .publico import Revisao
from .resultado import Apuracao, Cobertura, Estorno, Experimento, Janela, Mensagem, Venda, apurar


def fatos(
    revisao: Revisao,
) -> tuple[Experimento, Cobertura, tuple[Venda, ...], tuple[Estorno, ...], tuple[Mensagem, ...]]:
    inicio = datetime.combine(revisao.dia, time(9), ZoneInfo("America/Sao_Paulo"))
    fim = inicio + timedelta(days=7)
    fechamento = fim + timedelta(days=2)
    experimento = Experimento(revisao, Janela(inicio, fim, fechamento), minimo_por_grupo=5)
    campanha = revisao.campanha
    produto = campanha.produto
    compra = inicio + timedelta(days=2)
    vendas = (
        *(
            Venda(campanha.loja, f"v-o-{n}", compra, contato, produto, campanha.preco_oferta, 290)
            for n, contato in enumerate(revisao.oferta[:9])
        ),
        *(
            Venda(campanha.loja, f"v-c-{n}", compra, contato, produto, campanha.preco_cheio, 290)
            for n, contato in enumerate(revisao.controle[:2])
        ),
    )
    estornos = (
        Estorno(
            campanha.loja, "estorno-1", fim + timedelta(hours=1), "v-o-0", campanha.preco_oferta
        ),
    )
    mensagens = tuple(
        Mensagem(
            campanha.loja,
            f"m-{n}",
            inicio,
            campanha.experimento,
            contato,
            "entregue" if n < 14 else "falhou",
            campanha.custo_mensagem,
        )
        for n, contato in enumerate(revisao.oferta[:17])
    )
    return experimento, Cobertura(fim, fim, fechamento), vendas, estornos, mensagens


def exemplo_resultado(revisao: Revisao) -> tuple[Experimento, Apuracao, Apuracao]:
    experimento, cobertura, vendas, estornos, mensagens = fatos(revisao)
    completa = apurar(experimento, cobertura, vendas, estornos, mensagens)
    incompleta = apurar(
        experimento,
        replace(cobertura, estornos_ate=experimento.janela.fim),
        vendas,
        (),
        mensagens,
    )
    return experimento, completa, incompleta
