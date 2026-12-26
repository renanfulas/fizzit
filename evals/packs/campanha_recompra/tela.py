"""Prévia de campanha com três cenários navegáveis no mesmo arquivo."""

from fractions import Fraction
from html import escape
from zoneinfo import ZoneInfo

from .publico import Revisao, conferir
from .resultado import Apuracao, Comparacao, Experimento

ESTILO = """
:root { color-scheme: light; font: 100%/1.5 system-ui, sans-serif; color: #202e27;
  background: #f5f6f1; }
body { margin: 0; }
main { width: min(920px, calc(100% - 32px)); margin: 42px auto; }
.marca { color: #26604b; font-weight: 750; margin: 0; }
h1 { font-size: clamp(2.1rem, 7vw, 3.5rem); line-height: 1.05; margin: .45rem 0; }
h2 { font-size: 1.2rem; margin: 0 0 9px; }
h3 { font-size: 1rem; margin: 0; }
p { margin: .5rem 0; }
.oferta { margin: 22px 0; background: #e6efe4; border-radius: 16px; padding: 16px 20px; }
.oferta p { margin: .3rem 0 0; }
fieldset { padding: 0; margin: 0; border: 0; min-width: 0; }
legend { font-weight: 750; padding: 0; margin-bottom: 6px; }
input { margin-left: 0; accent-color: #215e48; }
label { display: inline-block; padding: .35rem .65rem .35rem .15rem; cursor: pointer; }
:focus-visible { outline: 2px solid #23624b; outline-offset: 4px; }
.paineis { margin-top: 12px; }
.cenario { display: none; border: 1px solid #d7ded4; border-radius: 16px; background: #fff;
  padding: 18px; }
#base:checked ~ .paineis #inicial, #revoga:checked ~ .paineis #descadastro,
#esgota:checked ~ .paineis #esgotado { display: block; }
.status { background: #e9f0e7; color: #224d3c; padding: 10px 12px; border-radius: 8px; }
.bloqueado { background: #faecd6; color: #623a0b; }
dl { margin: 16px 0; display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 12px; }
dd { font-size: 1.3rem; margin: 0; font-weight: 700; }
dt, footer { color: #495d51; font-size: .9rem; }
ul { padding-left: 1.2rem; }
blockquote { border-left: 3px solid #8cab99; margin: 10px 0 0; padding: 5px 12px; }
footer { margin-top: 16px; }
@media (max-width: 520px) {
  main { margin-top: 24px; }
  dl { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  label { padding-right: .25rem; }
}
"""

ESTILO_RESULTADO = (
    ESTILO
    + """
#final:checked ~ .paineis #apurada, #pendente:checked ~ .paineis #cobertura { display: block; }
.variacao { grid-template-columns: repeat(2, minmax(0, 1fr)); }
table { border-collapse: collapse; width: 100%; }
.referencia { color: #495d51; font-size: .9rem; }
th, td { padding: 8px 4px; border-bottom: 1px solid #d7ded4; text-align: left; }
td { white-space: nowrap; }
@media (max-width: 390px) { th, td { font-size: .9rem; } }
"""
)


def _brl(centavos: int) -> str:
    inteiro, valor = divmod(abs(centavos), 100)
    sinal = "−" if centavos < 0 else ""
    return f"{sinal}R$ {inteiro:,}".replace(",", ".") + f",{valor:02d}"


def _painel(id_html: str, titulo: str, revisao: Revisao, *, aviso: str, alerta: bool) -> str:
    lista = "".join(f"<li>{motivo} · {quantidade}</li>" for motivo, quantidade in revisao.exclusoes)
    bloqueios = "".join(f"<li>{escape(erro)}</li>" for erro in revisao.bloqueios)
    classe = "status bloqueado" if alerta else "status"
    impedimentos = f"<ul>{bloqueios}</ul>" if bloqueios else ""
    return f"""<section class="cenario" id="{id_html}" aria-label="{titulo}">
<h2>{titulo}</h2>
<p class="{classe}">{aviso}</p>
{impedimentos}
<dl>
  <div><dt>Público da oferta</dt><dd>{len(revisao.oferta)}</dd></div>
  <div><dt>Grupo de controle</dt><dd>{len(revisao.controle)}</dd></div>
  <div><dt>Fora do público</dt><dd>{sum(qtd for _, qtd in revisao.exclusoes)}</dd></div>
  <div><dt>Estoque livre</dt><dd>{revisao.estoque_livre}</dd></div>
  <div><dt>Gasto máximo estimado</dt><dd>{_brl(revisao.maximo_gasto)}</dd></div>
  <div><dt>Teto da campanha</dt><dd>{_brl(revisao.campanha.teto_gasto)}</dd></div>
</dl>
<h3>Por que ficaram de fora</h3>
<ul>{lista}</ul>
</section>"""


def pagina(base: Revisao, descadastro: Revisao, falta: Revisao, *, servida: bool = False) -> str:
    oferta = base.campanha
    produto = escape(oferta.nome_produto)
    primeira = _painel(
        "inicial",
        "Público revisado",
        base,
        aviso="Pronto para revisar." if not base.bloqueios else "Revisão bloqueada.",
        alerta=bool(base.bloqueios),
    )
    publico_mudou = not conferir(base, descadastro)
    revogada = _painel(
        "descadastro",
        "Descadastro recebido",
        descadastro,
        aviso=(
            "A revisão anterior perdeu a validade. Confira o público atualizado."
            if publico_mudou
            else "A revisão segue vigente."
        ),
        alerta=publico_mudou,
    )
    esgotada = _painel(
        "esgotado",
        "Estoque depois da revisão",
        falta,
        aviso="Campanha bloqueada." if falta.bloqueios else "Estoque revalidado.",
        alerta=bool(falta.bloqueios),
    )
    estilo = (
        '<link rel="stylesheet" href="/campanha-recompra.css">'
        if servida
        else (f"<style>{ESTILO}</style>")
    )
    return f"""<!doctype html>
<html lang="pt-BR">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>Campanha de recompra · Fizzit</title>
  {estilo}
</head>
<body>
<main>
  <header>
    <p class="marca">Fizzit · Cafeteria Norte</p>
    <h1>Campanha de recompra</h1>
    <p>Oferta de WhatsApp para quem costuma pedir {produto.lower()} toda semana.</p>
  </header>
  <section class="oferta" aria-labelledby="oferta">
    <h2 id="oferta">{produto} por {_brl(oferta.preco_oferta)}</h2>
    <p>Preço normal {_brl(oferta.preco_cheio)} · Um resgate por pessoa</p>
    <p>Margem por resgate com uma mensagem {_brl(oferta.margem_por_resgate)}</p>
  </section>
  <fieldset>
    <legend>Experimente um cenário</legend>
    <input type="radio" name="cenario" id="base" checked>
    <label for="base">Antes da aprovação</label>
    <input type="radio" name="cenario" id="revoga">
    <label for="revoga">Cliente se descadastra</label>
    <input type="radio" name="cenario" id="esgota"><label for="esgota">Produto esgota</label>
    <div class="paineis">{primeira}{revogada}{esgotada}</div>
  </fieldset>
  <section class="oferta" aria-labelledby="comparacao">
    <h2 id="comparacao">Como avaliar a campanha</h2>
    <p>O grupo de controle fica sem a oferta. Compare a recompra e a margem por pessoa
       nos dois grupos durante a mesma janela, incluindo descontos e custos de mensagem.</p>
  </section>
  <footer>Ensaio local com dados fictícios. A página não envia mensagens.</footer>
</main>
</body>
</html>
"""


def _percentual(taxa: Fraction) -> str:
    inteiro, fracao = divmod(round(abs(taxa) * 10000), 100)
    sinal = "−" if taxa < 0 else ""
    return f"{sinal}{inteiro},{fracao:02d}"


def _comparacao(comparacao: Comparacao) -> str:
    oferta, controle = comparacao.oferta, comparacao.controle
    linhas = (
        ("Pessoas atribuídas", str(oferta.pessoas), str(controle.pessoas)),
        ("Mensagens entregues", str(oferta.entregues), str(controle.entregues)),
        ("Falhas de entrega", str(oferta.falharam), str(controle.falharam)),
        ("Quem voltou a comprar", str(oferta.recompraram), str(controle.recompraram)),
        ("Taxa de recompra", _percentual(oferta.taxa) + "%", _percentual(controle.taxa) + "%"),
        ("Recebido após desconto", _brl(oferta.recebido), _brl(controle.recebido)),
        ("Estornos", _brl(oferta.estornado), _brl(controle.estornado)),
        ("Custo do produto", _brl(oferta.custo_produto), _brl(controle.custo_produto)),
        ("Custo das mensagens", _brl(oferta.custo_mensagens), _brl(controle.custo_mensagens)),
        (
            "Margem por pessoa",
            _brl(round(oferta.margem_por_pessoa)),
            _brl(round(controle.margem_por_pessoa)),
        ),
    )
    ganho = comparacao.ganho_recompra
    margem = comparacao.ganho_margem
    texto = (
        "Nesta amostra, o grupo da oferta recomprou mais e teve margem menor por pessoa."
        if ganho > 0 and margem < 0
        else "Diferenças observadas entre os grupos nesta amostra."
    )
    taxa_delta = ("+" if ganho > 0 else "") + _percentual(ganho) + " p.p."
    margem_delta = ("+" if margem > 0 else "") + _brl(round(margem))
    corpo = "".join(
        f"<tr><th scope='row'>{label}</th><td>{a}</td><td>{b}</td></tr>" for label, a, b in linhas
    )
    return f"""<p>{texto}</p>
<dl class="variacao">
  <div><dt>Diferença na recompra</dt><dd>{taxa_delta}</dd></div>
  <div><dt>Diferença na margem por pessoa</dt><dd>{margem_delta}</dd></div>
</dl>
<table>
  <thead><tr><th scope="col">Indicador</th><th scope="col">Oferta</th>
  <th scope="col">Controle</th></tr></thead>
  <tbody>{corpo}</tbody>
</table>"""


def pagina_resultado(
    experimento: Experimento,
    completa: Apuracao,
    incompleta: Apuracao,
    *,
    servida: bool = False,
) -> str:
    fuso = ZoneInfo("America/Sao_Paulo")
    formato = "%d/%m às %Hh%M"
    inicio = experimento.janela.inicio.astimezone(fuso).strftime(formato)
    fim = experimento.janela.fim.astimezone(fuso).strftime(formato)
    bloqueios = "".join(f"<li>{escape(p)}</li>" for p in incompleta.pendencias)
    medicao = _comparacao(completa.comparacao) if completa.comparacao else ""
    estilo = (
        '<link rel="stylesheet" href="/resultado-campanha.css">'
        if servida
        else (f"<style>{ESTILO_RESULTADO}</style>")
    )
    return f"""<!doctype html>
<html lang="pt-BR">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>Resultado da recompra · Fizzit</title>
  {estilo}
</head>
<body>
<main>
  <header>
    <p class="marca">Fizzit · Cafeteria Norte</p>
    <h1>Resultado da campanha</h1>
    <p>Suco de laranja · Compras de {inicio} até {fim}, horário da loja</p>
  </header>
  <fieldset>
    <legend>Experimente um cenário</legend>
    <input type="radio" name="apuracao" id="final" checked>
    <label for="final">Apuração fechada</label>
    <input type="radio" name="apuracao" id="pendente">
    <label for="pendente">Estornos pendentes</label>
    <div class="paineis">
      <section class="cenario" id="apurada" aria-labelledby="apurado-titulo">
        <h2 id="apurado-titulo">Oferta e controle</h2>
        {medicao}
        <p>O grupo da oferta inclui quem não recebeu a mensagem. Compras estornadas por
           inteiro saem da contagem de recompra. O custo do produto continua na margem.</p>
        <p class="referencia">As diferenças são calculadas antes de arredondar.</p>
      </section>
      <section class="cenario" id="cobertura" aria-labelledby="pendente-titulo">
        <h2 id="pendente-titulo">Resultado ainda indisponível</h2>
        <ul class="status bloqueado">{bloqueios}</ul>
        <p>A comparação fica disponível após o fechamento da janela declarada.</p>
      </section>
    </div>
  </fieldset>
  <footer>Prévia com dados fictícios · Diferenças descritivas, sem inferência estatística</footer>
</main>
</body>
</html>
"""
