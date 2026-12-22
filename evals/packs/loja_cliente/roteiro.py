"""Entradas do ensaio local e relatório da fila fictícia em tempo real."""

from collections.abc import Callable
from datetime import date
from html import escape
from pathlib import Path

from evals.packs.campanha_recompra import tela as campanhas
from evals.packs.campanha_recompra.amostra_resultado import exemplo_resultado
from evals.packs.campanha_recompra.cenario import exemplo
from evals.packs.gerente.servidor import PaginaLocal
from evals.packs.relatorio_semanal import visualizacao as relatorio
from evals.packs.relatorio_semanal.cenario import AGORA, ESTORNOS, INICIO, LOJA, VENDAS
from evals.packs.relatorio_semanal.resumo import montar
from evals.packs.vendas.atendimento import dinheiro

from .pedidos import SemanaFila

ESTILO = """
:root { color-scheme: light; font: 100%/1.52 system-ui, sans-serif; background: #eef4ee;
  color: #1b342b; }
* { box-sizing: border-box; }
body { margin: 0; }
main { max-width: 850px; width: calc(100% - 32px); margin: 34px auto; }
h1 { font-size: clamp(2rem, 8vw, 3.6rem); letter-spacing: -.05em; line-height: 1.05;
  margin: .45rem 0; }
h2 { font-size: 1.15rem; margin: 0 0 .6rem; }
p { margin: .45rem 0; }
.marca { color: #226047; font-weight: 750; }
.grade { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 12px; margin: 16px 0; }
.cartao { background: white; border: 1px solid #d2e2d6; padding: 16px;
  border-radius: 14px; min-width: 0; }
a { color: #146648; font-weight: 650; text-underline-offset: .16em; }
:focus-visible { outline: 2px solid #176e51; outline-offset: 4px; }
.principal { display: inline-flex; min-height: 44px; align-items: center; padding: 6px 12px;
  margin-top: 6px; background: #166349; color: white; border-radius: 8px; text-decoration: none; }
.links { display: flex; flex-direction: column; gap: .4rem; }
dl { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 8px; margin: 0; }
dl div { background: #eef4ee; padding: 8px; border-radius: 8px; }
dt { font-size: .88rem; }
dd { font-weight: 750; margin: 0; font-size: 1.2rem; overflow-wrap: anywhere; }
li { margin: .25rem 0; }
ul { padding-left: 1.25rem; }
nav { margin: 14px 0; }
@media (max-width: 530px) {
  main { margin: 21px auto; }
  .grade { grid-template-columns: 1fr; }
  dl { grid-template-columns: repeat(2, minmax(0, 1fr)); }
}
"""


def _pagina(titulo: str, corpo: str) -> str:
    return f"""<!doctype html>
<html lang="pt-BR">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>{titulo} · Fizzit</title>
  <link rel="stylesheet" href="/roteiro.css">
</head>
<body>
<main>
  <header>
    <p class="marca">Fizzit · Ensaio local</p>
    <h1>{titulo}</h1>
  </header>
  {corpo}
</main>
</body>
</html>
"""


def _roteiro(cliente: str, *, voz: bool) -> str:
    gravacao = "Grave, anexe um áudio ou escreva." if voz else "Escreva no chat ou use o cardápio."
    return _pagina("Experimente o Fizzit", f"""
  <p>Faça um pedido como cliente e veja a loja receber a revisão confirmada.</p>
  <div class="grade">
    <section class="cartao">
      <h2>Conversa do cliente</h2>
      <p>{gravacao} Mude o pedido e confirme a versão desejada.</p>
      <a class="principal" href="{escape(cliente)}" target="_blank" rel="noopener">Abrir cliente</a>
    </section>
    <section class="cartao">
      <h2>Conversa do gerente</h2>
      <p>Atualize o cardápio, consulte os lembretes e decida sobre pedidos que chegam.</p>
      <a class="principal" href="/conversa">Abrir gerente</a>
    </section>
    <section class="cartao">
      <h2>Estoque e campanhas</h2>
      <div class="links">
        <a href="/lotes">Recebimento, reposição e compras</a>
        <a href="/lotes#campanhas">Campanha por validade</a>
        <a href="/campanha-recompra">Campanha de recompra · Amostra</a>
        <a href="/resultado-campanha">Resultado da recompra · Amostra</a>
      </div>
    </section>
    <section class="cartao">
      <h2>Resumo da loja</h2>
      <div class="links">
        <a href="/contas-pagar">Contas a pagar</a>
        <a href="/semana-do-ensaio">Pedidos desta semana no ensaio</a>
        <a href="/resumo-semanal">Resumo de vendas conciliadas · Amostra</a>
      </div>
    </section>
  </div>
  <p>Use dados fictícios. A fila e o cardápio ficam em memória durante a execução.</p>
""")


def _semana(resumo: SemanaFila) -> str:
    inicio = date.fromisoformat(resumo["inicio"]).strftime("%d/%m")
    fim = date.fromisoformat(resumo["fim"]).strftime("%d/%m/%Y")
    itens = "".join(
        f"<li>{escape(item['nome'])} · {item['qtd']} un.</li>" for item in resumo["itens_aceitos"]
    )
    lista = f"<ul>{itens}</ul>" if itens else "<p>Nenhum item aceito na semana do ensaio.</p>"
    return _pagina("Pedidos desta semana", f"""
  <nav><a href="/ensaio">Início do ensaio</a> · <a href="/pedidos">Acompanhar pedidos</a></nav>
  <p>{inicio} a {fim} · Semana da loja no ensaio</p>
  <section class="cartao" aria-label="Situação dos pedidos">
    <dl>
      <div><dt>Solicitados</dt><dd>{resumo["solicitados"]}</dd></div>
      <div><dt>Aguardando</dt><dd>{resumo["aguardando"]}</dd></div>
      <div><dt>Aceitos</dt><dd>{resumo["aceitos"]}</dd></div>
      <div><dt>Recusados</dt><dd>{resumo["recusados"]}</dd></div>
      <div><dt>Expirados</dt><dd>{resumo["expirados"]}</dd></div>
      <div><dt>Valor dos aceitos</dt><dd>{dinheiro(resumo["aceitos_centavos"])}</dd></div>
    </dl>
    <p>O valor soma revisões aceitas pela loja no ensaio. Pagamentos conciliados usam
      <a href="/resumo-semanal">a amostra do resumo de vendas</a>.</p>
  </section>
  <section class="cartao" aria-labelledby="itens">
    <h2 id="itens">Itens aceitos</h2>
    {lista}
  </section>
""")


def paginas(cliente: str, semana: Callable[[], SemanaFila], *, voz: bool) -> dict[str, PaginaLocal]:
    escolhas = exemplo()
    resumo = montar(LOJA, VENDAS, ESTORNOS, inicio=INICIO, agora=AGORA, mostrar_valores=True)
    contas = Path(__file__).parent.parent / "contas_pagar"
    return {
        "/ensaio": ("text/html", _roteiro(cliente, voz=voz)),
        "/roteiro.css": ("text/css", ESTILO),
        "/semana-do-ensaio": ("text/html", lambda: _semana(semana())),
        "/resumo-semanal": ("text/html", relatorio.renderizar(resumo, servida=True)),
        "/resumo-semanal.css": ("text/css", relatorio.ESTILO),
        "/campanha-recompra": ("text/html", campanhas.pagina(*escolhas, servida=True)),
        "/campanha-recompra.css": ("text/css", campanhas.ESTILO),
        "/resultado-campanha": (
            "text/html", campanhas.pagina_resultado(*exemplo_resultado(escolhas[0]), servida=True),
        ),
        "/resultado-campanha.css": ("text/css", campanhas.ESTILO_RESULTADO),
        "/contas-pagar": ("text/html", (contas / "index.html").read_text(encoding="utf-8")),
        "/contas.css": ("text/css", (contas / "contas.css").read_text(encoding="utf-8")),
        "/contas.js": ("text/javascript", (contas / "contas.js").read_text(encoding="utf-8")),
        "/contas-tela.js": ("text/javascript", (contas / "tela.js").read_text(encoding="utf-8")),
    }
