"""O que a página escreve (C2.11, ADR-136).

Tudo vem da linha pronta no banco. Texto só entra no HTML por `_tag`, que escapa. Estilo e código
são estes daqui, presos na política de segurança pelo resumo deles: nada de terceiros carrega.
"""

from __future__ import annotations

import hashlib
import html
from base64 import b64encode
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime, timedelta

from contracts.dinheiro import Moeda, Money
from contracts.pedido import EstadoDoPedido, ModalidadeDoPedido, MotivoDaNegativa
from core.kernel.api import (
    EstadoDoPagamentoNaPagina,
    PagamentoNaPagina,
    PaginaAberta,
    PaginaDoPedido,
    RespostaDaConfirmacao,
    Retorno,
)

_E, _P, _R, _M = (
    EstadoDoPedido,
    EstadoDoPagamentoNaPagina,
    RespostaDaConfirmacao,
    MotivoDaNegativa,
)

_ESTILO = """
body{font:1.05rem/1.5 system-ui,sans-serif;max-width:32rem;margin:0 auto;padding:1rem;
color:#1a1a1a;background:#fff}
h1{font-size:1.4rem}
h2{font-size:1.2rem;margin:0 0 .3rem}
ul{list-style:none;padding:0}
li,.total{display:flex;justify-content:space-between;gap:1rem;padding:.4rem 0;
border-bottom:1px solid #ddd}
.total{font-weight:700}
.situacao,.aviso{padding:1rem;border-radius:.5rem;background:#eef3f8}
.aviso{background:#fff3d6;margin:1rem 0}
label{display:block;margin:1rem 0}
input,textarea,button{font:inherit;width:100%;box-sizing:border-box;padding:.8rem;margin-top:.5rem;
border:1px solid #767676;border-radius:.5rem}
button{background:#0b5a2b;color:#fff;border:0;font-weight:700}
textarea{height:8rem;word-break:break-all}
.miudo{font-size:.9rem;color:#444}
"""
_CODIGO = """
const b=document.getElementById("copiar"),p=document.getElementById("pix");
if(b&&p){b.hidden=false;b.addEventListener("click",async()=>{p.select();
try{await navigator.clipboard.writeText(p.value);b.textContent="Código copiado"}
catch{b.textContent="Copie o código selecionado"}})}
"""


def _resumo(conteudo: str) -> str:
    return "'sha256-" + b64encode(hashlib.sha256(conteudo.encode()).digest()).decode() + "'"


POLITICA_DE_SEGURANCA = (
    f"default-src 'none'; script-src {_resumo(_CODIGO)}; style-src {_resumo(_ESTILO)}; "
    "form-action 'self'; frame-ancestors 'none'; base-uri 'none'"
)


class _Html(str):
    """Pedaço já pronto. Só `_tag` e `_juntar` fazem um."""

    __slots__ = ()


def _tag(nome: str, *filhos: str, **atributos: str) -> _Html:
    """`_` vale `-`, e no fim só evita palavra reservada. Todo texto e atributo sai escapado."""
    partes = "".join(
        f' {k.rstrip("_").replace("_", "-")}="{html.escape(v)}"' for k, v in atributos.items()
    )
    fim = "" if nome in ("meta", "input") else f"{_juntar(filhos)}</{nome}>"
    return _Html(f"<{nome}{partes}>{fim}")


def _juntar(filhos: Iterable[str]) -> _Html:
    return _Html("".join(f if isinstance(f, _Html) else html.escape(f) for f in filhos))


# --- Textos --------------------------------------------------------------------------------------

_NA_CONVERSA = "Escreva para a loja na conversa."
_SEM_COBRANCA = "Nada foi cobrado."

NEGADAS: dict[MotivoDaNegativa, str] = dict.fromkeys(_M, _NA_CONVERSA) | {
    _M.REVISAO_OBSOLETA: "O pedido mudou. Confira de novo antes de confirmar.",
    _M.VERSAO_OBSOLETA: "O pedido mudou. Confira de novo antes de confirmar.",
    _M.COMANDO_VENCIDO: "O prazo deste pedido acabou. Peça outro na conversa.",
    _M.PRAZO_VENCIDO: "O prazo deste pedido acabou. Peça outro na conversa.",
    _M.DESTINO_NAO_ATENDIDO: "A loja não entrega nesse endereço. Combine outro na conversa.",
    _M.DESTINO_NAO_MOSTRADO: (
        "Falta você conferir o endereço de entrega, que a loja manda na conversa. Confira lá e "
        "toque de novo."
    ),
    _M.EMAIL_AUSENTE: "Falta o e-mail. Digite e toque de novo.",
    _M.LIMITE_DO_CLIENTE: (
        "Você já tem outros pedidos abertos nesta loja. Pague ou cancele um deles na conversa e "
        "toque de novo."
    ),
    _M.LIMITE_DA_LOJA: "A loja está com muitos pedidos. Espere alguns minutos e toque de novo.",
    _M.LIMITE_DE_CORRECOES: "O e-mail já foi trocado vezes demais. Fale com a loja na conversa.",
    _M.INDISPONIVEL: (
        "Algum item acabou ou a loja está fechada. Mude o pedido ou veja o horário na conversa."
    ),
}


@dataclass(frozen=True, slots=True)
class _Situacao:
    """`muda_sozinha`: a página se recarrega até o servidor ter outra resposta."""

    titulo: str
    texto: str
    muda_sozinha: bool = False


_CONFERENCIA = _Situacao(
    "Pagamento em conferência",
    "Estamos conferindo o pagamento com o provedor. Não pague de novo. A resposta chega na "
    "conversa com a loja.",
    muda_sozinha=True,
)
_DO_PAGAMENTO = {
    _P.PREPARANDO: _Situacao(
        "A loja aceitou. Preparando o Pix",
        "O código aparece aqui em instantes. Esta página se atualiza sozinha.",
        muda_sozinha=True,
    ),
    _P.ABERTO: _Situacao(
        "A loja aceitou. Pague com Pix",
        "Copie o código abaixo e cole no app do seu banco, em Pix copia e cola. Depois de pagar, "
        "volte aqui: a confirmação aparece sozinha.",
        muda_sozinha=True,
    ),
    _P.EM_CONFERENCIA: _CONFERENCIA,
    _P.PAGO: _Situacao(
        "Pagamento recebido", "A loja já foi avisada. O resto do pedido segue na conversa."
    ),
    _P.ENCERRADO: _Situacao(
        "Não há Pix para pagar agora",
        "Não use um código antigo. Se você já pagou, espere: o pagamento está sendo conferido, e a "
        "resposta chega na conversa. Se não pagou, escreva para a loja na conversa.",
        muda_sozinha=True,
    ),
}
_ENCERRADOS = {
    _E.RECUSADO: "A loja não pôde aceitar o pedido",
    _E.EXPIRADO: "O prazo deste pedido acabou",
    _E.CANCELADO: "Pedido cancelado",
}


def _situacao(aberta: PaginaAberta) -> _Situacao:
    pagina = aberta.pagina
    pagamento = None if pagina.pagamento is None else pagina.pagamento.estado
    if pagina.estado in _ENCERRADOS:
        return _encerrado(_ENCERRADOS[pagina.estado], pagamento)
    if pagina.estado is _E.RASCUNHO:
        return _rascunho(aberta)
    if pagina.estado is _E.AGUARDANDO_ACEITE:
        return _Situacao(
            "Pedido confirmado. Esperando a loja aceitar",
            "Ainda não há nada a pagar. Quando a loja aceitar, o Pix aparece aqui, e você recebe "
            "um aviso na conversa.",
            muda_sozinha=True,
        )
    if pagina.pede_outro_email:
        return _outro_email(aberta)
    if pagina.estado is _E.ACEITO:
        return _DO_PAGAMENTO[pagamento or _P.PREPARANDO]
    # Pago ou em preparo: só a cobrança conferida no provedor diz "recebido".
    if pagamento is not _P.PAGO:
        return _CONFERENCIA
    if pagina.estado is _E.EM_PREPARO:
        return _Situacao("A loja está preparando seu pedido", "Pagamento recebido.")
    return _DO_PAGAMENTO[_P.PAGO]


def _encerrado(titulo: str, pagamento: EstadoDoPagamentoNaPagina | None) -> _Situacao:
    if pagamento in (_P.PAGO, _P.EM_CONFERENCIA):
        return _Situacao(
            titulo,
            "O pedido não vai ser preparado, e o pagamento está em conferência. Não pague de novo. "
            "A resposta chega na conversa com a loja.",
        )
    return _Situacao(
        titulo,
        "Não há nada a pagar. Se você pagou um Pix deste pedido, avise a loja na conversa. Para "
        "pedir de novo, também é na conversa.",
    )


def _rascunho(aberta: PaginaAberta) -> _Situacao:
    if aberta.esperando:
        return _Situacao(
            "Estamos confirmando seu pedido",
            "Não precisa tocar de novo. Esta página se atualiza sozinha.",
            muda_sozinha=True,
        )
    return _do_retorno(aberta.pagina.confirmacao, "Não deu para confirmar") or _Situacao(
        "Confira seu pedido",
        "Nada é cobrado agora: depois que você confirmar, a loja ainda precisa aceitar, e só então "
        "o Pix aparece aqui.",
    )


def _outro_email(aberta: PaginaAberta) -> _Situacao:
    if aberta.esperando:
        return _Situacao(
            "Estamos corrigindo o e-mail",
            "Não precisa tocar de novo. Esta página se atualiza sozinha.",
            muda_sozinha=True,
        )
    return _do_retorno(aberta.pagina.correcao, "Não deu para trocar o e-mail") or _Situacao(
        "A cobrança foi recusada",
        f"O provedor de pagamento não aceitou o e-mail. {_SEM_COBRANCA} Digite outro para o Pix "
        "ser criado.",
    )


def _do_retorno(retorno: Retorno | None, negado: str) -> _Situacao | None:
    if retorno is None or retorno.resposta not in (_R.NEGADO, _R.VENCIDO):
        return None
    if retorno.resposta is _R.VENCIDO:
        return _Situacao(
            "A confirmação não foi concluída a tempo",
            f"{_SEM_COBRANCA} Confira o pedido e toque de novo. Se acontecer outra vez, escreva "
            "para a loja na conversa.",
        )
    motivo = _NA_CONVERSA if retorno.motivo is None else NEGADAS[retorno.motivo]
    return _Situacao(negado, f"{_SEM_COBRANCA} {motivo}")


# --- Pedaços -------------------------------------------------------------------------------------

_SIMBOLO = {Moeda.BRL: "R$"}


def dinheiro(valor: Money) -> str:
    inteiro, centavos = divmod(abs(valor.centavos), 100)
    sinal = "-" if valor.centavos < 0 else ""
    return f"{sinal}{_SIMBOLO[valor.moeda]} {inteiro:,}".replace(",", ".") + f",{centavos:02d}"


def tempo_restante(falta: timedelta) -> str:
    """Quanto falta, e não a hora: a página não sabe o fuso da loja nem o de quem paga."""
    horas, minutos = divmod(int(falta.total_seconds()) // 60, 60)
    partes = [
        f"{n} {nome}" + ("s" if n > 1 else "")
        for n, nome in ((horas, "hora"), (minutos, "minuto"))
        if n
    ]
    return " e ".join(partes) or "menos de 1 minuto"


def _pedido(pagina: PaginaDoPedido) -> _Html:
    linhas = [
        (f"{x.quantidade} x {x.nome}" + (f" ({x.variacao})" if x.variacao else ""), x.total)
        for x in pagina.linhas
    ] + [(x.nome, x.valor) for x in (*pagina.ajustes, *pagina.taxas)]
    retirada = pagina.modalidade is ModalidadeDoPedido.RETIRADA
    mudou = (
        "O endereço ou o jeito de receber mudou desde a primeira versão deste pedido. Confira na "
        "conversa."
    )
    return _juntar(
        [
            _tag(
                "p", "Retirada na loja" if retirada else "Entrega no endereço combinado na conversa"
            ),
            _tag("p", mudou, class_="aviso") if pagina.destino_mudou else "",
            _tag(
                "ul",
                *(_tag("li", _tag("span", n), _tag("span", dinheiro(v))) for n, v in linhas),
            ),
            _tag("p", _tag("span", "Total"), _tag("span", dinheiro(pagina.total)), class_="total"),
        ]
    )


def _formulario(pagina: PaginaDoPedido) -> _Html:
    """Sem `action`: o navegador manda para o próprio endereço, e o link não se repete aqui."""
    email = _tag(
        "label",
        "Seu e-mail. Vai só para o provedor de pagamento, que o exige para criar o Pix.",
        _tag(
            "input",
            type="email",
            name="email",
            required="",
            maxlength="254",
            autocomplete="email",
        ),
    )
    return _tag(
        "form",
        email if pede_email(pagina) else "",
        _tag("input", type="hidden", name="revisao", value=str(pagina.revisao)),
        _tag("input", type="hidden", name="versao", value=str(pagina.versao)),
        _tag("button", "Trocar o e-mail" if pagina.pede_outro_email else "Confirmar e pagar"),
        method="post",
    )


def pede_email(pagina: PaginaDoPedido) -> bool:
    return pagina.exige_email or pagina.pede_outro_email


def _pix(pagamento: PagamentoNaPagina, agora: datetime) -> _Html:
    assert pagamento.pix is not None and pagamento.expira_em is not None
    return _juntar(
        [
            _tag("p", f"Pague em até {tempo_restante(pagamento.expira_em - agora)}."),
            _tag(
                "label",
                "Código Pix",
                _tag("textarea", pagamento.pix, id="pix", readonly=""),
            ),
            _tag("button", "Copiar código", type="button", id="copiar", hidden=""),
        ]
    )


# --- Páginas -------------------------------------------------------------------------------------


def do_pedido(
    aberta: PaginaAberta, *, agora: datetime, aviso: str | None = None, atualizar: int | None
) -> str:
    """`aviso`: o que houve com o toque que acabou de chegar. `atualizar`: segundos entre recargas,
    ou `None` na resposta de um toque, que não se recarrega."""
    pagina, situacao = aberta.pagina, _situacao(aberta)
    pagamento = pagina.pagamento
    com_pix = pagamento is not None and pagamento.pix is not None and not pagina.pede_outro_email
    corpo = [
        _tag("h1", pagina.loja),
        "" if aviso is None else _tag("p", aviso, class_="aviso", role="alert"),
        _tag("div", _tag("h2", situacao.titulo), situacao.texto, class_="situacao", role="status"),
        _pix(pagamento, agora) if com_pix and pagamento is not None else "",
        _pedido(pagina),
        _formulario(pagina) if pagina.aceita_toque and not aberta.esperando else "",
        _tag(
            "p",
            "Quem recebe o Pix é ",
            _tag("strong", pagina.recebedor),
            ". Antes de pagar, confira se é o mesmo nome que aparece no app do seu banco.",
        ),
        _tag(
            "p",
            "Esta página nunca pede cartão nem senha. Para mudar ou cancelar o pedido, escreva "
            "para a loja na conversa.",
            class_="miudo",
        ),
    ]
    recarrega = atualizar if situacao.muda_sozinha else None
    return _documento(pagina.loja, corpo, recarrega)


def simples(titulo: str, texto: str, *, recarrega: int | None = None) -> str:
    """Sem nada de pedido nenhum."""
    return _documento(titulo, [_tag("h1", titulo), _tag("p", texto)], recarrega)


def _documento(titulo: str, corpo: Iterable[str], recarrega: int | None) -> str:
    """O aplicativo de mensagem monta a prévia com a cabeça: nela só vai o título."""
    cabeca = [
        _tag("meta", charset="utf-8"),
        _tag("meta", name="viewport", content="width=device-width, initial-scale=1"),
        _tag("title", titulo),
        _tag("meta", property="og:title", content=titulo),
        "" if recarrega is None else _tag("meta", http_equiv="refresh", content=str(recarrega)),
        _tag("style", _Html(_ESTILO)),
    ]
    fim = _tag("script", _Html(_CODIGO))
    raiz = _tag("html", _tag("head", *cabeca), _tag("body", *corpo, fim), lang="pt-BR")
    return f"<!doctype html>{raiz}"
