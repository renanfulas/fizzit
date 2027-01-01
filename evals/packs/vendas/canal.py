"""Ensaio síncrono com o canal fictício. Recebe somente eventos de teste já normalizados."""

import re
from collections.abc import Callable
from dataclasses import dataclass
from hashlib import sha256
from secrets import token_hex
from typing import Literal

from pydantic import BaseModel

from contracts.canal import (
    CODIGO_CONVERSA_MUDOU,
    CanalDivergente,
    ChaveDeIdempotenciaReutilizada,
    ConteudoNaoSuportado,
    ConversaNoCanal,
    Envio,
    Escolha,
    ForaDaJanela,
    IdentidadeNoCanal,
    Opcao,
    Recibo,
    RecusadoPeloProvedor,
    Texto,
)
from contracts.fakes.canal import CONTATO_FICTICIO, CONVERSA_FICTICIA, TransporteFalso
from contracts.interpretacao import MensagemRecebida
from contracts.privacidade import redigir_cartoes

from .atendimento import Conversa, Entrada


class Linha(BaseModel):
    qtd: int
    nome: str
    valor: str


class Alternativa(BaseModel):
    chave: str
    rotulo: str
    pergunta: str


class RevisaoExibida(BaseModel):
    mensagem: str
    itens: list[Linha]
    total: str
    confirmar: str
    escolha: Alternativa | None
    fim: str

    def conteudo(self) -> Texto | Escolha:
        corpo = self.mensagem
        if self.escolha:
            e = self.escolha
            if e.pergunta and e.pergunta not in corpo:
                corpo += f"\n\n{e.pergunta}"
            return Escolha(
                corpo=corpo,
                opcoes=(
                    Opcao(id=f"escolher:{e.chave}", rotulo=e.rotulo),
                    Opcao(id=f"voltar:{e.chave}", rotulo="Manter como está"),
                ),
            )
        if self.itens:
            linhas = "\n".join(f"{i.qtd} × {i.nome} · {i.valor}" for i in self.itens)
            corpo += f"\n\n{linhas}\nTotal para retirada: {self.total}"
        if self.confirmar:
            return Escolha(
                corpo=corpo,
                opcoes=(
                    Opcao(id=f"confirmar:pedido-teste:{self.confirmar}", rotulo="Confirmar pedido"),
                ),
            )
        return Texto(corpo=corpo)


@dataclass(frozen=True, repr=False)
class _Resposta:
    id_mensagem: str
    versao: int
    envio: Envio


class CanalFicticio:
    """Uma conversa de teste; no máximo 64 eventos, sem expirar a deduplicação."""

    def __init__(
        self,
        conversa: Conversa,
        transcrever: Callable[[str], str],
        *,
        transporte: TransporteFalso | None = None,
        conversa_externa: str = CONVERSA_FICTICIA,
        contato: str = CONTATO_FICTICIO,
    ) -> None:
        self.conversa = conversa
        self.transcrever = transcrever
        self.transporte = transporte if transporte is not None else TransporteFalso()
        canal = self.transporte.descrever().canal
        if self.transporte.conversas.get(conversa_externa) != contato:
            raise ValueError("Conversa fictícia não pertence ao contato configurado.")
        self.referencia = ConversaNoCanal(canal=canal, id=conversa_externa)
        self.destinatario = IdentidadeNoCanal(canal=canal, id_no_canal=contato)
        self.vistos: dict[str, tuple[bytes, Recibo | None]] = {}
        self.revisao_interrompida = ""
        self._pendente: _Resposta | None = None
        self._envio_incerto = False

    def receber(self, mensagem: MensagemRecebida, *, opcao: str | None = None) -> Recibo | None:
        """A opção é a resposta opaca do botão representada pela fixture de entrada."""
        if (
            mensagem.conversa != self.referencia.id
            or mensagem.remetente != self.destinatario.id_no_canal
            or (opcao is not None and (mensagem.texto is not None or mensagem.midias))
        ):
            raise ValueError("Evento fora da conversa ou do formato de teste.")
        resumo = sha256(repr((mensagem.model_dump_json(), opcao)).encode()).digest()
        anterior = self.vistos.get(mensagem.id_mensagem)
        if anterior is not None:
            if anterior[0] != resumo:
                raise ValueError("Evento de teste divergente.")
            return anterior[1]
        if self._envio_incerto:
            raise ValueError("Envio sem resultado conhecido. Interrompa o ensaio.")
        if self._pendente is not None:
            raise ValueError("Despache a resposta pendente antes do próximo evento.")
        if len(self.vistos) >= 64:
            raise ValueError("Reabra o ensaio para continuar.")

        if self.conversa.fim:
            self.vistos[mensagem.id_mensagem] = (resumo, None)
            return None

        evento = token_hex(16)
        conteudo = self._gerar(mensagem, opcao, evento)
        # A mudança já foi aplicada. Uma reentrega só consulta o recibo, mesmo após falha.
        self.vistos[mensagem.id_mensagem] = (resumo, None)
        envio = Envio(
            destinatario=self.destinatario,
            conversa=self.referencia,
            conteudo=conteudo,
            chave_idempotencia=evento,
            ultima_entrada_em=self.transporte.relogio(),
        )
        return self._enviar(_Resposta(mensagem.id_mensagem, self.conversa.versao, envio))

    def despachar_pendente(self) -> Recibo | None:
        """Um passo da outbox em memória, separado da entrada e sem repetir o turno."""
        resposta = self._pendente
        if resposta is None:
            return None
        vigente = self.conversa.resposta_vigente(resposta.versao)
        self._pendente = None
        if not vigente:
            raise ValueError("A resposta pendente não está mais vigente.")
        return self._enviar(resposta)

    def _enviar(self, resposta: _Resposta) -> Recibo:
        try:
            recibo = self.transporte.enviar(resposta.envio)
        except RecusadoPeloProvedor as erro:
            if not erro.definitivo and erro.codigo != CODIGO_CONVERSA_MUDOU:
                self._pendente = resposta
            raise
        except (
            CanalDivergente,
            ChaveDeIdempotenciaReutilizada,
            ConteudoNaoSuportado,
            ForaDaJanela,
        ):
            raise
        except Exception:
            # O ensaio não tem reconciliador. Outra resposta não pode passar à frente.
            self._envio_incerto = True
            raise
        resumo, _ = self.vistos[resposta.id_mensagem]
        self.vistos[resposta.id_mensagem] = (resumo, recibo)
        return recibo

    def _gerar(self, mensagem: MensagemRecebida, opcao: str | None, evento: str) -> Texto | Escolha:
        versao = self.conversa.versao
        if opcao is None:
            texto = self._ler(mensagem)
            if texto is None:
                revisao = self.conversa.revisao
                self.revisao_interrompida = revisao.chave if revisao else ""
                corpo = "Não consegui ler essa mensagem. Pode repetir ou escrever?"
                if revisao:
                    return Escolha(corpo=corpo, opcoes=(Opcao(id="revisar", rotulo="Ver pedido"),))
                return Texto(corpo=corpo)
            entrada = Entrada(evento=evento, versao=versao, acao="falar", texto=texto)
        else:
            retorno = self._botao(evento, versao, opcao)
            if retorno is None:
                return Texto(
                    corpo="Essa opção não vale mais. Veja o pedido atual ou envie a mudança."
                )
            entrada = retorno
        estado = RevisaoExibida.model_validate(self.conversa.responder(entrada))
        if estado.confirmar and estado.confirmar == self.revisao_interrompida:
            corpo = f"{estado.mensagem}\n\nConfira o pedido antes de confirmar."
            return Escolha(corpo=corpo, opcoes=(Opcao(id="revisar", rotulo="Ver pedido"),))
        return estado.conteudo()

    def _ler(self, mensagem: MensagemRecebida) -> str | None:
        if mensagem.midias:
            if len(mensagem.midias) != 1 or mensagem.texto is not None:
                return None
            try:
                texto = self.transcrever(mensagem.midias[0])
            except (KeyError, OSError, ValueError, RuntimeError):
                return None
        else:
            texto = mensagem.texto or ""
        limpo = redigir_cartoes(texto.strip())
        return limpo if 0 < len(limpo) <= 360 else None

    def _botao(self, evento: str, versao: int, opcao: str) -> Entrada | None:
        acao: Literal["confirmar", "escolher", "voltar", "revisar"]
        alvo = ""
        if opcao == "revisar":
            acao = "revisar"
        elif confirmacao := re.fullmatch(r"confirmar:pedido-teste:([0-9a-f]{32})", opcao):
            acao, alvo = "confirmar", confirmacao[1]
            if alvo == self.revisao_interrompida:
                return None
        elif escolha := re.fullmatch(r"(escolher|voltar):([0-9a-f]{32})", opcao):
            atual = self.conversa.escolha
            if not atual or atual.chave != escolha[2]:
                return None
            if escolha[1] == "escolher":
                acao, alvo = "escolher", escolha[2]
            else:
                acao = "voltar"
        else:
            return None
        return Entrada(evento=evento, versao=versao, acao=acao, alvo=alvo)
