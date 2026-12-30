"""O laço do agente: modelo, tools, conferência da proposta e pack. Só lê e nunca levanta por
falha do modelo, da consulta ou do pack: toda saída diz para onde o turno vai (ADR-04, ADR-86).
"""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass, field

from pydantic import TypeAdapter, ValidationError

from contracts.catalogo import ConsultaDeCatalogo, EscopoDoCatalogo, ItensConsultados
from contracts.ferramentas import FERRAMENTAS
from contracts.informacoes import ConsultaDeInformacoes, InformacoesAprovadas
from contracts.pack import (
    Encaminhamento,
    EntradaDoPack,
    Pack,
    PropostaForaDoManifesto,
    RespostaDoPack,
    conferir_proposta,
    conferir_resposta,
)
from contracts.proposta import Proposta, esquema_da_proposta
from contracts.provedor_de_modelo import (
    ChamadasDoModelo,
    CodigoDaFalhaDoModelo,
    FalhaDoModelo,
    Mensagem,
    PedidoAoModelo,
    ProvedorDeModelo,
    RespostaDoModelo,
    UsoDeTokens,
)
from core.agente.dominio.turno import (
    LimitesDoAgente,
    MotivoSemSugestao,
    RegrasDoTurno,
    ResultadoDoAgente,
    Saida,
)
from core.agente.servicos.ferramentas import Ferramentas
from core.agente.servicos.limites import Disjuntor, com_prazo
from core.observabilidade.api import iniciar_span

_RESPOSTA: TypeAdapter[RespostaDoPack] = TypeAdapter(RespostaDoPack)

# O modelo respondeu e não serviu: esperar ou trocar por botões não responde a este cliente.
_PARA_PESSOA = frozenset({CodigoDaFalhaDoModelo.RECUSA, CodigoDaFalhaDoModelo.SAIDA_INVALIDA})
# Falhas que se repetem no próximo cliente; as outras são deste pedido.
_DO_PROVEDOR = frozenset(
    {
        CodigoDaFalhaDoModelo.TEMPO_ESGOTADO,
        CodigoDaFalhaDoModelo.INDISPONIVEL,
        CodigoDaFalhaDoModelo.LIMITE_DE_USO,
        CodigoDaFalhaDoModelo.CREDENCIAL_RECUSADA,
    }
)


class _Parou(Exception):
    """O turno terminou sem sugestão; o porquê está no andamento."""


@dataclass
class _Andamento:
    mensagens: list[Mensagem]
    modelo: str | None = None
    uso: UsoDeTokens | None = None
    proposta: Proposta | None = field(default=None, repr=False)
    motivo: MotivoSemSugestao | None = None
    falha: CodigoDaFalhaDoModelo | None = None

    def somar(self, uso: UsoDeTokens) -> None:
        antes = self.uso or UsoDeTokens(entrada=0, saida=0)
        self.uso = UsoDeTokens(entrada=antes.entrada + uso.entrada, saida=antes.saida + uso.saida)

    def parar(
        self, motivo: MotivoSemSugestao, falha: CodigoDaFalhaDoModelo | None = None
    ) -> _Parou:
        self.motivo, self.falha = motivo, falha
        return _Parou()

    def falhar(self, codigo: CodigoDaFalhaDoModelo) -> _Parou:
        return self.parar(MotivoSemSugestao.FALHA_DO_MODELO, codigo)


class Agente:
    """O agente de uma conta e um pack. Guarda só os disjuntores: use um por processo.

    Recebe portas de consulta (ADR-88) e é chamado sem transação aberta (ADR-89). `modelo_ligado`
    diz se a conta pode gastar com o modelo agora: flag ou teto de gasto. Se ela falhar, o modelo
    não é chamado. `relogio` é monotônico, em segundos.
    """

    def __init__(
        self,
        *,
        provedor: ProvedorDeModelo,
        catalogo: ConsultaDeCatalogo,
        informacoes: ConsultaDeInformacoes,
        pack: Pack,
        limites: LimitesDoAgente | None = None,
        modelo_ligado: Callable[[], bool] = lambda: True,
        relogio: Callable[[], float] = time.monotonic,
    ) -> None:
        self._limites = LimitesDoAgente() if limites is None else limites
        self._provedor = provedor
        self._catalogo = catalogo
        self._informacoes = informacoes
        self._pack = pack
        self._modelo_ligado = modelo_ligado
        self._relogio = relogio
        self._disjuntor = self._novo_disjuntor()
        self._disjuntor_do_pack = self._novo_disjuntor()
        self._ferramentas = Ferramentas(catalogo, informacoes, self._novo_disjuntor)

    def _novo_disjuntor(self) -> Disjuntor:
        return Disjuntor(self._limites.falhas, self._limites.pausa_em_segundos, self._relogio)

    def propor(
        self,
        regras: RegrasDoTurno,
        falas: tuple[Mensagem, ...],
        *,
        limite_em_segundos: float | None = None,
    ) -> ResultadoDoAgente:
        """Um turno. `limite_em_segundos` encurta o prazo da configuração, nunca o aumenta."""
        prazo = regras.prazo_em_segundos
        if limite_em_segundos is not None:
            prazo = min(prazo, limite_em_segundos)
        andamento = _Andamento(mensagens=list(falas))
        with iniciar_span(
            "agente.turno",
            {
                "fizzit.modulo": "agente",
                "fizzit.etapa": "proposta",
                "fizzit.tenant": regras.escopo.tenant_id,
                "fizzit.loja_id": regras.escopo.loja.id,
            },
        ) as span:
            try:
                proposta = self._conversar(regras, andamento, self._relogio() + prazo)
                resultado = self._responder(regras.escopo, andamento, proposta)
            except _Parou:
                resultado = _sem_sugestao(andamento)
            span.definir_atributo(
                "fizzit.resultado",
                {Saida.SUGESTAO: "ok", Saida.SEM_LLM: "sem_llm", Saida.PESSOA: "handoff"}[
                    resultado.saida
                ],
            )
            return resultado

    # -- modelo e tools -----------------------------------------------------------------------

    def _conversar(self, regras: RegrasDoTurno, andamento: _Andamento, ate: float) -> Proposta:
        if not self.pode_gastar():
            raise andamento.parar(MotivoSemSugestao.MODELO_DESLIGADO)
        esquema = esquema_da_proposta(i.nome for i in self._pack.manifesto.intencoes)
        chamadas = 0
        while True:
            resposta = self._completar(regras, andamento, esquema, ate - self._relogio())
            andamento.modelo = resposta.modelo
            andamento.somar(resposta.uso)
            if resposta.proposta is not None:
                return resposta.proposta
            chamadas += len(resposta.chamadas)
            if chamadas > regras.maximo_de_chamadas:
                raise andamento.parar(MotivoSemSugestao.TETO_DE_CHAMADAS)
            andamento.mensagens.append(ChamadasDoModelo(chamadas=resposta.chamadas))
            for chamada in resposta.chamadas:
                if ate - self._relogio() <= 0:  # a resposta dela já não voltaria ao modelo
                    raise andamento.falhar(CodigoDaFalhaDoModelo.TEMPO_ESGOTADO)
                andamento.mensagens.append(self._ferramentas.executar(regras.escopo, chamada))

    def pode_gastar(self) -> bool:
        """A conta pode gastar com o modelo agora? Na dúvida, não."""
        try:
            return self._modelo_ligado() is True
        except Exception:  # noqa: BLE001 - sem saber se há verba, não gasta
            return False

    def modelo_em_pausa(self) -> bool:
        """O disjuntor do provedor está aberto: preparar o turno seria trabalho perdido."""
        return self._disjuntor.em_pausa()

    def _completar(
        self, regras: RegrasDoTurno, andamento: _Andamento, esquema: str, restante: float
    ) -> RespostaDoModelo:
        if restante <= 0:
            raise andamento.falhar(CodigoDaFalhaDoModelo.TEMPO_ESGOTADO)
        try:
            pedido = PedidoAoModelo(
                modelo=regras.modelo,
                instrucoes=regras.instrucoes,
                mensagens=tuple(andamento.mensagens),
                ferramentas=FERRAMENTAS,
                esquema_da_proposta=esquema,
                maximo_de_tokens=regras.maximo_de_tokens,
                prazo_em_segundos=restante,
            )
        except ValidationError:  # o modelo repetiu o id de uma chamada
            raise andamento.falhar(CodigoDaFalhaDoModelo.SAIDA_INVALIDA) from None
        if not self._disjuntor.permite():
            raise andamento.parar(MotivoSemSugestao.DISJUNTOR_ABERTO)
        with iniciar_span(
            "agente.modelo",
            {
                "fizzit.modulo": "agente",
                "fizzit.etapa": "modelo",
                "fizzit.tenant": regras.escopo.tenant_id,
                "gen_ai.operation.name": "chat",
                "gen_ai.request.model": regras.modelo,
            },
        ) as span:
            try:
                resposta = com_prazo(
                    lambda: self._provedor.completar(pedido),
                    restante + self._limites.folga_do_provedor,
                )
                if not isinstance(resposta, RespostaDoModelo):
                    raise TypeError
            except FalhaDoModelo as erro:
                codigo = erro.codigo
            except TimeoutError:
                codigo = CodigoDaFalhaDoModelo.TEMPO_ESGOTADO
            except Exception:  # noqa: BLE001 - o provedor só pode levantar `FalhaDoModelo`
                codigo = CodigoDaFalhaDoModelo.INDISPONIVEL
            else:
                self._disjuntor.registrar(ok=True)
                span.definir_atributos(
                    {
                        "fizzit.resultado": "ok",
                        "gen_ai.usage.input_tokens": resposta.uso.entrada,
                        "gen_ai.usage.output_tokens": resposta.uso.saida,
                    }
                )
                return resposta
            esgotou = codigo is CodigoDaFalhaDoModelo.TEMPO_ESGOTADO
            span.definir_atributo("fizzit.resultado", "tempo_esgotado" if esgotou else "erro")
        # Falha deste pedido prova que o provedor responde.
        self._disjuntor.registrar(ok=codigo not in _DO_PROVEDOR)
        raise andamento.falhar(codigo)

    # -- proposta e pack ----------------------------------------------------------------------

    def _responder(
        self, escopo: EscopoDoCatalogo, andamento: _Andamento, proposta: Proposta
    ) -> ResultadoDoAgente:
        # Só o que foi conferido no escopo vai para o registro de decisão.
        if proposta.pessoa is not None:  # prevalece, mesmo com as consultas fora do ar
            andamento.proposta = Proposta(pessoa=proposta.pessoa)
            return _com_resposta(andamento, Encaminhamento(motivo=proposta.pessoa))
        try:
            conferir_proposta(proposta, self._pack.manifesto)
        except PropostaForaDoManifesto:
            raise andamento.parar(MotivoSemSugestao.PROPOSTA_INVALIDA) from None
        itens, informacoes = self._consultar(escopo, andamento, proposta)
        andamento.proposta = proposta
        entrada = EntradaDoPack(proposta=proposta, itens=itens, informacoes=informacoes)
        return _com_resposta(andamento, self._avaliar(andamento, entrada), itens, informacoes)

    def _consultar(
        self, escopo: EscopoDoCatalogo, andamento: _Andamento, proposta: Proposta
    ) -> tuple[ItensConsultados | None, InformacoesAprovadas | None]:
        """Lê pelo servidor o que a proposta cita. Um id que a loja não tem recusa a proposta."""
        ids, assuntos = proposta.ids_de_itens, proposta.ids_de_informacoes
        try:
            itens = self._catalogo.obter(escopo, ids) if ids else None
            informacoes = self._informacoes.listar(escopo) if assuntos else None
        except Exception:  # noqa: BLE001 - sem consulta não há o que responder
            raise andamento.parar(MotivoSemSugestao.CONSULTA_FALHOU) from None
        if itens is not None and (
            not isinstance(itens, ItensConsultados)
            or itens.escopo != escopo
            or set(ids) != {item.id for item in itens.itens}
        ):
            raise andamento.parar(MotivoSemSugestao.FORA_DO_ESCOPO)
        if informacoes is not None and (
            informacoes.escopo != escopo or not set(assuntos) <= {i.id for i in informacoes.itens}
        ):
            raise andamento.parar(MotivoSemSugestao.FORA_DO_ESCOPO)
        return itens, informacoes

    def _avaliar(self, andamento: _Andamento, entrada: EntradaDoPack) -> RespostaDoPack:
        if self._disjuntor_do_pack.permite():
            try:
                resposta = _RESPOSTA.validate_python(
                    com_prazo(lambda: self._pack.avaliar(entrada), self._limites.tempo_do_pack)
                )
                conferir_resposta(entrada, resposta)
            except Exception:  # noqa: BLE001 - defeito do pack vira pessoa (ADR-06)
                self._disjuntor_do_pack.registrar(ok=False)
            else:
                self._disjuntor_do_pack.registrar(ok=True)
                return resposta
        raise andamento.parar(MotivoSemSugestao.PACK_FALHOU)


def _sem_sugestao(andamento: _Andamento) -> ResultadoDoAgente:
    sem_modelo = andamento.motivo in (
        MotivoSemSugestao.MODELO_DESLIGADO,
        MotivoSemSugestao.DISJUNTOR_ABERTO,
    ) or (andamento.falha is not None and andamento.falha not in _PARA_PESSOA)
    return ResultadoDoAgente(
        saida=Saida.SEM_LLM if sem_modelo else Saida.PESSOA,
        motivo=andamento.motivo,
        mensagens=tuple(andamento.mensagens),
        modelo=andamento.modelo,
        uso=andamento.uso,
        falha=andamento.falha,
        proposta=andamento.proposta,
    )


def _com_resposta(
    andamento: _Andamento,
    resposta: RespostaDoPack,
    itens: ItensConsultados | None = None,
    informacoes: InformacoesAprovadas | None = None,
) -> ResultadoDoAgente:
    pessoa = isinstance(resposta, Encaminhamento)
    return ResultadoDoAgente(
        saida=Saida.PESSOA if pessoa else Saida.SUGESTAO,
        motivo=MotivoSemSugestao.ENCAMINHADO if pessoa else None,
        mensagens=tuple(andamento.mensagens),
        modelo=andamento.modelo,
        uso=andamento.uso,
        proposta=andamento.proposta,
        itens=itens,
        informacoes=informacoes,
        resposta=resposta,
    )
