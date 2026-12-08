"""Gravação sanitizada e replay offline de chamadas HTTP de conectores.

Este módulo é para testes, nunca para o caminho de produção. O gravador remove campos pessoais e
credenciais antes de manter uma resposta em memória ou no arquivo da fixture. O replay não faz
conexões de rede e consome cada chamada gravada uma única vez.
"""

from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any
from urllib.parse import parse_qsl, quote, unquote, urlencode, urlsplit, urlunsplit

_CAMPOS_RESTRITOS = re.compile(
    r"(?:authorization|cookie|token|secret|password|senha|email|e-mail|phone|telefone|"
    r"api.?key|signature|credential|address|endereco|endereço|cpf|cnpj|name|nome|"
    r"customer|cliente|recipient|recebedor)",
    re.IGNORECASE,
)
_EMAIL = re.compile(r"\b[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}\b")
_TELEFONE = re.compile(r"(?<!\w)(?:\+?\d[\d ().-]{7,}\d)(?!\w)")
_PORTADOR = re.compile(
    r"\b(?P<tipo>Bearer|Basic)(?P<espaco>\s+)[A-Za-z0-9._~+/=-]+",
    re.IGNORECASE,
)
_TOKENS_SECRET = re.compile(
    r"\b(?:sk_(?:live|test)_|rk_(?:live|test)_|sk-proj-|sk-ant-api\d+-|whsec_|"
    r"xox[baprs]-|gh[pousr]_|glpat-)[A-Za-z0-9_-]{8,}\b",
    re.IGNORECASE,
)
_CAMPOS_URL_RESTRITOS = re.compile(
    r"(?:token|secret|password|senha|key|auth|signature|credential|email|phone|telefone|"
    r"cpf|cnpj|address|name|contact|customer|cliente|recipient|recebedor|user|tenant|inbox)",
    re.IGNORECASE,
)
_PARAMETRO_SENSIVEL_EM_CAMINHO = re.compile(r"^(?P<chave>[^=:]+)(?P<separador>=|:)(?P<valor>.*)$")
_SEGMENTO_OPACO = re.compile(
    r"^(?:[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}|[A-Za-z0-9._~-]{32,})$",
    re.IGNORECASE,
)
_URL_EM_TEXTO = re.compile(
    r"https?://[^\s<>\"']+|(?<![\w:/])(?:\.\.?/|/)[^\s<>\"'?#]+"
    r"(?:\?[^\s<>\"'#]*)?",
    re.IGNORECASE,
)
_PONTUACAO_FINAL_URL = ".,;:!?)]}"
_MARCADOR_URL = quote("<redigido>", safe="")


def sanitizar(valor: Any, *, chave: str = "") -> Any:
    """Redige dados sensíveis de uma estrutura JSON sem alterar tipos não textuais.

    Campos com nomes sensíveis são substituídos por marcadores estáveis. Strings restantes passam
    por filtros de e-mail e telefone; para conteúdo livre, use um marcador explícito no teste.
    """
    if chave and _CAMPOS_RESTRITOS.search(chave):
        return "<redigido>"
    if isinstance(valor, dict):
        return {str(k): sanitizar(v, chave=str(k)) for k, v in valor.items()}
    if isinstance(valor, list):
        return [sanitizar(item) for item in valor]
    if isinstance(valor, tuple):
        return [sanitizar(item) for item in valor]
    if isinstance(valor, str):
        texto = _URL_EM_TEXTO.sub(_sanitizar_url_embutida, valor)
        texto = _PORTADOR.sub(lambda match: f"{match.group('tipo')} <redigido>", texto)
        texto = _TOKENS_SECRET.sub("<redigido>", texto)
        return _TELEFONE.sub("<redigido>", _EMAIL.sub("<redigido>", texto))
    return valor


def _sanitizar_url_embutida(encontro: re.Match[str]) -> str:
    """Redige URL dentro de texto sem consumir a pontuação que a segue."""
    url_com_pontuacao = encontro.group(0)
    url = url_com_pontuacao.rstrip(_PONTUACAO_FINAL_URL)
    pontuacao = url_com_pontuacao[len(url) :]
    return sanitizar_url(url) + pontuacao


def sanitizar_url(url: str) -> str:
    """Preserva dados públicos; redige PII e segredos em query e segmentos de caminho."""
    partes = urlsplit(url)
    hostname = partes.hostname or ""
    if ":" in hostname and not hostname.startswith("["):
        hostname = f"[{hostname}]"
    if partes.port is not None:
        hostname = f"{hostname}:{partes.port}"
    query = [
        (
            chave,
            "<redigido>" if _CAMPOS_URL_RESTRITOS.search(chave) else sanitizar(valor),
        )
        for chave, valor in parse_qsl(partes.query, keep_blank_values=True)
    ]
    segmentos = partes.path.split("/")
    caminho_seguro: list[str] = []
    redigir_proximo = False
    for segmento in segmentos:
        decodificado = unquote(segmento)
        parametro = _PARAMETRO_SENSIVEL_EM_CAMINHO.fullmatch(decodificado)
        tem_pii = _EMAIL.search(decodificado) or _TELEFONE.search(decodificado)
        e_opaco = bool(_SEGMENTO_OPACO.fullmatch(decodificado))
        chave_sensivel = bool(_CAMPOS_URL_RESTRITOS.search(decodificado))
        if redigir_proximo or tem_pii or e_opaco:
            caminho_seguro.append(_MARCADOR_URL)
            redigir_proximo = chave_sensivel
        elif parametro is not None and _CAMPOS_URL_RESTRITOS.search(parametro.group("chave")):
            chave = quote(parametro.group("chave"), safe="")
            separador = quote(parametro.group("separador"), safe="")
            caminho_seguro.append(f"{chave}{separador}{_MARCADOR_URL}")
        elif chave_sensivel:
            caminho_seguro.append(segmento)
            redigir_proximo = True
        else:
            caminho_seguro.append(segmento)
    caminho = "/".join(caminho_seguro)
    return urlunsplit((partes.scheme, hostname, caminho, urlencode(query), ""))


def _canonico(valor: Any) -> str:
    return json.dumps(valor, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


@dataclass(frozen=True, slots=True)
class RespostaGravada:
    """Uma resposta gravada em sandbox, com request suficiente para casar no replay."""

    metodo: str
    url: str
    corpo_requisicao: Any
    status: int
    cabecalhos: dict[str, str]
    corpo_resposta: Any
    contexto: str = "default"


class CasseteHTTP:
    """Cassete JSON para registrar sandbox e reproduzir respostas sem rede."""

    VERSAO = 2

    def __init__(self, respostas: list[RespostaGravada] | None = None) -> None:
        self._respostas = list(respostas or [])
        self._consumidas: set[int] = set()

    @classmethod
    def abrir(cls, caminho: Path) -> CasseteHTTP:
        """Abre uma fixture JSON previamente sanitizada."""
        documento = json.loads(caminho.read_text(encoding="utf-8"))
        if documento.get("versao") not in {1, cls.VERSAO}:
            raise ValueError("versão de cassete não suportada")
        return cls([RespostaGravada(**item) for item in documento["respostas"]])

    def registrar(
        self,
        *,
        contexto: str,
        metodo: str,
        url: str,
        corpo_requisicao: Any,
        status: int,
        cabecalhos: dict[str, str],
        corpo_resposta: Any,
    ) -> None:
        """Acrescenta uma resposta capturada do sandbox após sanitizar todo o conteúdo."""
        _validar_contexto(contexto)
        cabecalhos_seguros = {
            nome: "<redigido>" if _CAMPOS_RESTRITOS.search(nome) else str(valor)
            for nome, valor in cabecalhos.items()
        }
        self._respostas.append(
            RespostaGravada(
                metodo=metodo.upper(),
                url=sanitizar_url(url),
                corpo_requisicao=sanitizar(corpo_requisicao),
                status=status,
                cabecalhos=sanitizar(cabecalhos_seguros),
                corpo_resposta=sanitizar(corpo_resposta),
                contexto=contexto,
            )
        )

    def salvar(self, caminho: Path) -> None:
        """Grava o cassete em JSON UTF-8. O conteúdo salvo já foi sanitizado no registro."""
        caminho.parent.mkdir(parents=True, exist_ok=True)
        documento = {"versao": self.VERSAO, "respostas": [asdict(item) for item in self._respostas]}
        texto = json.dumps(documento, ensure_ascii=False, indent=2) + "\n"
        caminho.write_text(texto, encoding="utf-8")

    def reproduzir(
        self, *, contexto: str, metodo: str, url: str, corpo_requisicao: Any = None
    ) -> RespostaGravada:
        """Retorna a próxima resposta correspondente ou falha sem tentar acessar a rede."""
        _validar_contexto(contexto)
        alvo = (
            contexto,
            metodo.upper(),
            sanitizar_url(url),
            _canonico(sanitizar(corpo_requisicao)),
        )
        for indice, resposta in enumerate(self._respostas):
            assinatura = (
                resposta.contexto,
                resposta.metodo,
                resposta.url,
                _canonico(resposta.corpo_requisicao),
            )
            if indice not in self._consumidas and assinatura == alvo:
                self._consumidas.add(indice)
                return resposta
        rota = sanitizar_url(url)
        raise LookupError(f"nenhuma resposta gravada disponível para {metodo.upper()} {rota}")

    def verificar_consumidas(self) -> None:
        """Falha se o teste deixou respostas gravadas sem uso."""
        restantes = len(self._respostas) - len(self._consumidas)
        if restantes:
            raise AssertionError(f"{restantes} resposta(s) gravada(s) não foram consumidas")


def _validar_contexto(contexto: str) -> None:
    """Exige rótulo público estável, sem PII nem termos que indiquem credenciais."""
    if not isinstance(contexto, str) or not re.fullmatch(
        r"[A-Za-z0-9][A-Za-z0-9._:-]{0,63}", contexto
    ):
        raise ValueError("contexto deve ser um rótulo público simples de até 64 caracteres")
    if (
        _CAMPOS_RESTRITOS.search(contexto)
        or _EMAIL.search(contexto)
        or _TELEFONE.search(contexto)
        or _SEGMENTO_OPACO.fullmatch(contexto)
    ):
        raise ValueError("contexto não pode conter PII nem termos de credencial")
