"""HTML portátil de uma prévia já recortada para o destinatário fictício."""

from html import escape

from .resumo import Financeiro, Item, Resumo

ESTILO = """
:root { color-scheme: light; font-family: system-ui, sans-serif; color: #1c2c27;
  background: #f7f7f2; line-height: 1.55; }
body { margin: 0; }
main { width: min(840px, calc(100% - 32px)); margin: 56px auto 35px; }
header { padding-bottom: 20px; border-bottom: 1px solid #d6ded5; }
header p { margin: 0; }
.marca { font-weight: 750; color: #245c49; }
h1 { font-size: clamp(2rem, 7vw, 3.4rem); line-height: 1.1; margin: .4rem 0;
  letter-spacing: -.05em; }
h2 { font-size: 1.2rem; margin: 0 0 .7rem; line-height: 1.35; }
section { margin-top: 22px; }
.leitura { background: #e8efe7; border-radius: 14px; padding: 18px 22px; }
.leitura p, .leitura ul { margin: 0; }
.leitura ul { padding-left: 1.2rem; }
.leitura li + li { margin-top: .45rem; }
.caixa { padding: 18px 22px; background: #fff; border: 1px solid #d6ded5; border-radius: 14px; }
dl { display: grid; grid-template-columns: repeat(3, 1fr); gap: 10px; margin: 0; }
dd { margin: 0; font-size: clamp(1.05rem, 4vw, 1.65rem); font-weight: 700; }
dt, .referencia, footer { color: #465c51; font-size: .9rem; }
.referencia { margin: 12px 0 0; }
table { width: 100%; border-collapse: collapse; font-size: .95rem; }
th, td { text-align: left; padding: 10px 8px; border-bottom: 1px solid #d6ded5; }
td:nth-child(2), td:nth-child(3) { font-variant-numeric: tabular-nums; }
thead th:nth-child(2) { white-space: nowrap; }
tbody th { font-weight: 650; }
td small { display: block; color: #465c51; }
.alerta { color: #70430b; background: #f9eccc; padding: 12px 16px; border-radius: 10px; }
footer { margin-top: 22px; }
@media (max-width: 470px) {
  main { margin-top: 26px; }
  .leitura, .caixa { padding: 14px; }
  th, td { padding: 8px 4px; font-size: .82rem; overflow-wrap: anywhere; }
  dl { grid-template-columns: 1fr; }
  dl div { display: flex; align-items: baseline; justify-content: space-between; gap: 4px; }
}
"""


def _brl(centavos: int) -> str:
    inteiros, fracao = divmod(abs(centavos), 100)
    sinal = "−" if centavos < 0 else ""
    return f"{sinal}R$ {inteiros:,}".replace(",", ".") + f",{fracao:02d}"


def _valores(financeiro: Financeiro) -> str:
    anterior = financeiro.liquido_anterior
    referencia = "Comparação indisponível. A semana anterior tem dias sem conciliação."
    if anterior is not None:
        diferenca = financeiro.liquido - anterior
        sinal = "+" if diferenca > 0 else ""
        referencia = f"Semana anterior {_brl(anterior)}. Variação de {sinal}{_brl(diferenca)}."
    return f"""<section class="caixa" aria-labelledby="valores">
<h2 id="valores">Recebimentos de vendas</h2>
<dl>
  <div><dt>Recebido</dt><dd>{_brl(financeiro.recebido)}</dd></div>
  <div><dt>Estornado</dt><dd>{_brl(financeiro.estornado)}</dd></div>
  <div><dt>Líquido após estornos</dt><dd>{_brl(financeiro.liquido)}</dd></div>
</dl>
<p class="referencia">{referencia} Valores pela data de cada movimentação.</p>
</section>"""


def _destaques(itens: tuple[Item, ...], dias_conciliados: int) -> str:
    notas = []
    vendidos = tuple(item for item in itens if item.unidades > 0)
    if vendidos:
        lideres = [escape(item.nome) for item in vendidos if item.unidades == vendidos[0].unidades]
        nomes = ", ".join(lideres)
        unidades = vendidos[0].unidades
        if len(lideres) > 1:
            notas.append(f"Mais vendidos entre os registros da semana · {nomes}, {unidades} cada.")
        else:
            medida = "unidade" if unidades == 1 else "unidades"
            notas.append(
                f"Mais vendido nas vendas registradas · {nomes}, {unidades} {medida}."
            )
    elif dias_conciliados == 7:
        notas.append("A semana fechou sem vendas pagas.")
    else:
        notas.append("Nenhuma venda registrada nos dados recebidos.")

    for situacao, explicacao in (
        ("Sem venda", "Disponível em pelo menos um dia e sem venda"),
        ("Indisponível", "Indisponível durante toda a semana"),
        ("Dados incompletos", "Dias sem registro de oferta ou conciliação"),
    ):
        nomes = ", ".join(escape(item.nome) for item in itens if item.situacao == situacao)
        if nomes:
            notas.append(f"{explicacao} · {nomes}.")
    return "".join(f"<li>{nota}</li>" for nota in notas)


def renderizar(resumo: Resumo, *, servida: bool = False) -> str:
    inicio = resumo.inicio.strftime("%d/%m")
    fim = resumo.fim.strftime("%d/%m/%Y")
    unidades = sum(item.unidades for item in resumo.itens)
    rotulo = "unidade registrada" if unidades == 1 else "unidades registradas"
    alerta = ""
    if resumo.dias_conciliados < 7:
        alerta = (
            '<p class="alerta"><strong>Semana incompleta.</strong> '
            f"{resumo.dias_conciliados} de 7 dias conciliados. "
            "Os produtos refletem os registros recebidos. "
            "A totalização financeira requer os sete dias.</p>"
        )
    elif resumo.financeiro is None:
        alerta = '<p class="referencia">Prévia da equipe com indicadores de produto.</p>'
    valores = "" if resumo.financeiro is None else _valores(resumo.financeiro)
    estilo = '<link rel="stylesheet" href="/resumo-semanal.css">' if servida else (
        f"<style>{ESTILO}</style>"
    )
    linhas = []
    for item in resumo.itens:
        cobertura = ""
        if item.dias_observados < 7:
            cobertura = f"<small>{item.dias_observados} de 7 observados</small>"
        linhas.append(
            f"<tr><th scope='row'>{escape(item.nome)}</th><td>{item.unidades}</td>"
            f"<td>{item.dias_disponivel}{cobertura}</td><td>{item.situacao}</td></tr>"
        )
    return f"""<!doctype html>
<html lang="pt-BR">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>Resumo semanal · Fizzit</title>
  {estilo}
</head>
<body>
<main>
  <header>
    <p class="marca">Fizzit · {escape(resumo.loja)}</p>
    <h1>Resumo semanal</h1>
    <p>{inicio} a {fim} · {unidades} {rotulo}</p>
    {alerta}
  </header>
  <section class="leitura" aria-labelledby="destaques">
    <h2 id="destaques">O que aconteceu</h2>
    <ul>{_destaques(resumo.itens, resumo.dias_conciliados)}</ul>
  </section>
  {valores}
  <section aria-labelledby="produtos">
    <h2 id="produtos">Produtos da semana</h2>
    <table aria-labelledby="produtos">
      <thead><tr><th scope="col">Produto</th>
        <th scope="col" aria-label="Unidades vendidas">Unid.</th>
        <th scope="col">Dias com oferta</th><th scope="col">Situação</th></tr></thead>
      <tbody>{"".join(linhas)}</tbody>
    </table>
  </section>
  <footer>Prévia local com dados fictícios · Semana no fuso {escape(resumo.fuso)}</footer>
</main>
</body>
</html>
"""
