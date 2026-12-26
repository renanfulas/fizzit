"""Entrada por leitura: a mensagem lida do canal vira envelope (C0.20; ADR-110).

O aviso do canal só acorda a leitura; o que vale é o que se lê pela porta
`contracts.leitura.LeitorDeConversas`. O ponto de entrada (`bootstrap/`) alterna transação curta e
rede, nunca as duas juntas (ADR-89):

    varredura, uma por minuto e por canal     aviso de uma conversa
    1. iniciar(tx, canal)                     1. planejar_aviso(tx, conversa)
    2. listar(leitor, varredura)   rede       2. ler(leitor, plano)          rede
    3. planejar(tx, listagem)                 3. gravar(tx, feita)
    4. ler(leitor, plano)          rede
    5. gravar(tx, feita)

E, em tarefa própria que não depende da varredura, `vigiar(tx, canal)`.

O que cada parte garante:

- Uma mensagem dá um envelope, venha do aviso, da varredura ou dos dois: `gravar` usa a mesma
  deduplicação durável da `Entrada` (`core.entrada_evento`).
- `gravar` avança a marca na transação que grava as mensagens. Se ela cai, a próxima rodada lê tudo
  de novo.
- Conversa que falha não segura as outras: fica devida e, depois de `falhas_da_conversa`, alerta.
- A leitura volta até a última mensagem já tratada, página inteira, e só então a última vista
  avança. `ultima_vista` é o que o envio confere (`Envio.ultima_vista`).
- Mensagem que um humano já respondeu não vai a turno; a que estava na fila sai dela.
- Humano que escreve assume a conversa, e a que ele encerra volta ao bot (ADR-115), na transação que
  grava as mensagens: a do cliente nunca entra na fila antes de a tomada valer. Cada mensagem dele e
  cada encerramento valem uma vez: o que o provedor deixa de mostrar não faz um antigo valer de
  novo.
- Quem espera há mais que o prazo gera alerta pela lista do provedor, mesmo sem envelope.

Nada aqui abre, confirma ou desfaz transação, nem loga (ADR-82). O texto do erro do leitor é
descartado: pode carregar o corpo.
"""

from __future__ import annotations

import time
import uuid
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Protocol

from sqlalchemy import Connection, RowMapping

from contracts.canal import CODIGO_CONVERSA_INEXISTENTE, CanalRef, ConversaNoCanal
from contracts.leitura import (
    AutorDaMensagem,
    ConversaLida,
    Encerramento,
    FalhaDeLeitura,
    LeitorDeConversas,
    MensagemLida,
    PaginaDeConversas,
)
from core.base.api import (
    ChaveDaConta,
    conta_da_transacao,
    exigir_chave_da_transacao,
    novo_id,
    ponto_de_salvamento,
)
from core.efeitos.api import registrar_alerta
from core.entrada.dominio.leitura import (
    Alvo,
    Desfecho,
    LeituraDaConversa,
    LeituraFeita,
    LimitesDaLeitura,
    Listagem,
    MensagemDoCliente,
    PlanoDeLeitura,
    ResultadoDaLeitura,
    Varredura,
    alcancou,
    corpo_canonico,
    do_cliente,
    espera_que_conta,
    id_do_registro,
    mostra_quem_atende,
    namespace_da_leitura,
    namespace_do_atendente,
    nao_vista_desde,
    registros_do_atendente,
    sinal_do_atendente,
    troca_do_atendente,
    versao_do_registro,
)
from core.entrada.dominio.mensagem import RefConversa
from core.entrada.dominio.modelos import (
    MODULO_DO_ALERTA,
    MotivoDoAlertaDuravel,
    VersoesDoIndice,
)
from core.entrada.infra import envelopes as fila
from core.entrada.infra import leitura as repositorio
from core.entrada.infra import repositorio as eventos
from core.entrada.infra.id_evento import IdDoEvento, cifrar_id, indices
from core.entrada.infra.resumo import resumo_do_corpo
from core.entrada.servicos.envelopes import exigir_ids, gravar_envelope
from core.entrada.servicos.quarentena import exigir_conta

__all__ = [
    "ControleDaConversa",
    "LeituraDoCanal",
    "conversas_a_reler",
    "devolver_para_releitura",
    "espera_releitura",
    "fixar_vista",
    "ultima_vista",
]

_TABELA_DO_EVENTO = b"core.entrada_evento"
_SEMPRE = datetime.max.replace(tzinfo=UTC)


class _FilaEmUso(Exception):
    """Um envelope a tirar da fila está sendo mudado por outra transação."""


class _LeituraVelha(Exception):
    """Outra leitura aplicou um sinal do atendente depois do plano desta."""


@dataclass(frozen=True, repr=False)
class _Registro:
    """Mensagem de humano ou encerramento que o core ainda não tinha visto, a gravar na
    deduplicação. `resumo` cobre a hora de escrita (`versao_do_registro`)."""

    id_evento: str
    resumo: bytes
    escrita_em: datetime | None
    ids: IdDoEvento


class ControleDaConversa(Protocol):
    """Quem atende a conversa. A entrada só avisa; quem guarda o controle é `core.envio`, ligado por
    `core.conversas.api.ControlePeloCanal`. Roda na transação da gravação e nunca a confirma."""

    def assumir(self, tx: Connection, conversa: RefConversa) -> None:
        """Um humano escreveu na conversa: o bot se cala nela."""
        ...

    def devolver_ao_bot(self, tx: Connection, conversa: RefConversa) -> None:
        """Um humano encerrou o atendimento: a conversa é do bot, e a resposta escrita antes disso
        que ainda não saiu não sai mais, mesmo que a conversa já fosse dele."""
        ...


def _alertar(tx: Connection, motivo: MotivoDoAlertaDuravel, referencia: uuid.UUID) -> None:
    registrar_alerta(tx, modulo=MODULO_DO_ALERTA, motivo=motivo.value, referencia=referencia)


class LeituraDoCanal:
    """As etapas da leitura; ver o docstring do módulo. Sem estado: serve a todos os canais.

    `chaves(conta)` devolve a chave da conta sem I/O (roda com a transação aberta). `controle`
    recebe a tomada e a devolução da conversa. `versoes_do_indice` é a mesma da `Entrada`.
    `cronometro` é relógio monotônico em segundos, só para `duracao_da_rodada`."""

    def __init__(
        self,
        *,
        chaves: Callable[[str], ChaveDaConta],
        controle: ControleDaConversa,
        relogio: Callable[[], datetime],
        limites: LimitesDaLeitura | None = None,
        versoes_do_indice: VersoesDoIndice | None = None,
        cronometro: Callable[[], float] = time.monotonic,
    ) -> None:
        self._chaves = chaves
        self._controle = controle
        self._relogio = relogio
        self._limites = LimitesDaLeitura() if limites is None else limites
        self._versoes = VersoesDoIndice() if versoes_do_indice is None else versoes_do_indice
        self._cronometro = cronometro
        if type(self._limites) is not LimitesDaLeitura:
            raise TypeError("limites precisa ser LimitesDaLeitura")
        if type(self._versoes) is not VersoesDoIndice:
            raise TypeError("versoes_do_indice precisa ser VersoesDoIndice")

    def __repr__(self) -> str:
        return "LeituraDoCanal()"

    def _agora(self) -> datetime:
        agora = self._relogio()
        if not isinstance(agora, datetime) or agora.utcoffset() is None:
            raise ValueError("o relógio precisa devolver data com fuso (UTC)")
        return agora.astimezone(UTC)

    def _chave(self, tx: Connection, conta: str) -> ChaveDaConta:
        chave = self._chaves(conta)
        exigir_chave_da_transacao(tx, chave)
        return chave

    # -- planejar: transação curta, sem rede ------------------------------------------------

    def iniciar(self, tx: Connection, canal: CanalRef) -> Varredura:
        """Começa uma varredura do canal. A primeira vez grava o ponto de partida: mensagem escrita
        antes dele é histórico e nunca é respondida."""
        conta = exigir_conta(tx, canal.tenant_id)
        linha = repositorio.garantir_varredura(tx, conta, canal.id, self._agora())
        return Varredura(
            canal=canal,
            partida=linha["partida"],
            desde=linha["marca"] - self._limites.folga,
            rodada=int(linha["rodada"]),
        )

    def planejar(self, tx: Connection, listagem: Listagem) -> PlanoDeLeitura:
        """Escolhe o que ler: as devidas, as alteradas, as que vêm falhando e as que esperam.

        A conversa gravada com um id que o contrato recusa (ADR-117) não se lê nem para as outras:
        vai em `recusadas`, e `gravar` a conta como falha de leitura, com o mesmo alerta."""
        varredura = listagem.varredura
        canal, limites = varredura.canal, self._limites
        conta = exigir_conta(tx, canal.tenant_id)
        chave = self._chave(tx, conta)
        planejado_em = repositorio.hora_do_banco(tx)
        listadas = {c.conversa.id for c in (*listagem.alteradas, *listagem.em_espera)}
        estados = repositorio.estados(tx, conta, canal.id, sorted(listadas))
        alvos: dict[str, Alvo] = {}
        recusadas: set[str] = set()

        def incluir(conversa: ConversaNoCanal) -> None:
            if conversa.id not in alvos:
                alvos[conversa.id] = _alvo(chave, conversa, estados.get(conversa.id))

        def listada(conversa: ConversaLida) -> None:
            # A que falha sempre entra só pelo rodízio: não gasta o tempo das outras. Uma falha
            # passageira não a tira do caminho normal.
            estado = estados.get(conversa.conversa.id)
            if estado is None or estado["falhas"] < limites.falhas_da_conversa:
                incluir(conversa.conversa)

        def devidas(*, em_rodizio: bool, limite: int) -> None:
            achou, boas = True, 0
            # De novo sem as recusadas, até encher as vagas: elas não tomam a vaga das outras. A
            # página cresce com elas, para que muitas não virem muitas consultas.
            while achou and boas < limite:
                achou, boas = False, 0
                for linha in repositorio.devidas(
                    tx,
                    conta,
                    canal.id,
                    falhas=limites.falhas_da_conversa,
                    em_rodizio=em_rodizio,
                    limite=limite + len(recusadas),
                    fora=sorted(recusadas),
                ):
                    if boas == limite:
                        break
                    gravada = _gravada(canal, linha)
                    if gravada is None:
                        achou = True
                        recusadas.add(str(linha["conversa"]))
                        continue
                    estados[gravada.id] = linha
                    incluir(gravada)
                    boas += 1

        devidas(em_rodizio=False, limite=limites.conversas_por_rodada)
        for conversa in reversed(listagem.alteradas):
            listada(conversa)
        devidas(em_rodizio=True, limite=limites.repescagem_por_rodada)
        for conversa in listagem.em_espera:
            # A espera já alertada tem quem olhe por ela; relê-la a cada minuto não acha nada novo.
            desde = espera_que_conta(conversa, varredura.partida)
            estado = estados.get(conversa.conversa.id)
            if desde is not None and (estado is None or estado["espera_alertada"] != desde):
                listada(conversa)
        ordem = tuple(alvos.values())
        return PlanoDeLeitura(
            canal=canal,
            partida=varredura.partida,
            planejado_em=planejado_em,
            alvos=ordem[: limites.conversas_por_rodada],
            sobras=ordem[limites.conversas_por_rodada :],
            listagem=listagem,
            recusadas=tuple(sorted(recusadas)),
        )

    def planejar_aviso(self, tx: Connection, conversa: ConversaNoCanal) -> PlanoDeLeitura:
        """Lê só a conversa avisada. Nada do aviso vale além de qual conversa ler."""
        canal = conversa.canal
        conta = exigir_conta(tx, canal.tenant_id)
        chave = self._chave(tx, conta)
        linha = repositorio.garantir_varredura(tx, conta, canal.id, self._agora())
        estado = repositorio.estados(tx, conta, canal.id, (conversa.id,)).get(conversa.id)
        return PlanoDeLeitura(
            canal=canal,
            partida=linha["partida"],
            planejado_em=repositorio.hora_do_banco(tx),
            alvos=(_alvo(chave, conversa, estado),),
        )

    # -- ler: rede, sem transação -------------------------------------------------------------

    def listar(self, leitor: LeitorDeConversas, varredura: Varredura) -> Listagem:
        """Lista as conversas alteradas e as que esperam resposta. Falha não levanta: a listagem
        volta incompleta, e a marca não avança."""
        alteradas, topo, alteradas_completas = self._listar(
            varredura.canal, lambda cursor: leitor.listar_alteradas(varredura.desde, cursor)
        )
        em_espera, _, espera_completa = self._listar(varredura.canal, leitor.listar_em_espera)
        return Listagem(
            varredura=varredura,
            alteradas=alteradas,
            em_espera=em_espera,
            topo=topo,
            alteradas_completas=alteradas_completas,
            espera_completa=espera_completa,
        )

    def _listar(
        self, canal: CanalRef, pagina_de: Callable[[str | None], PaginaDeConversas]
    ) -> tuple[tuple[ConversaLida, ...], datetime | None, bool]:
        conversas: list[ConversaLida] = []
        topo: datetime | None = None
        cursor: str | None = None
        for numero in range(self._limites.paginas_por_listagem):
            try:
                pagina = pagina_de(cursor)
            except Exception:  # noqa: BLE001 - o leitor não derruba a rodada; o erro pode ter corpo
                return tuple(conversas), topo, False
            if any(c.conversa.canal != canal for c in pagina.itens):
                return tuple(conversas), topo, False  # leitor de outro canal: nada dele vale
            if numero == 0:
                topo = max((c.alterada_em for c in pagina.itens), default=None)
            conversas.extend(pagina.itens)
            cursor = pagina.proxima
            if cursor is None:
                return tuple(conversas), topo, True
        return tuple(conversas), topo, False

    def ler(self, leitor: LeitorDeConversas, plano: PlanoDeLeitura) -> LeituraFeita:
        """Lê as conversas do plano até acabar ou passar de `duracao_da_rodada`; ao menos uma é
        lida. Falha de uma conversa não levanta nem impede as outras."""
        fim = self._cronometro() + self._limites.duracao_da_rodada.total_seconds()
        conversas: list[LeituraDaConversa] = []
        for alvo in plano.alvos:
            if conversas and self._cronometro() >= fim:
                break
            conversas.append(self._ler_conversa(leitor, alvo, plano.partida))
        return LeituraFeita(
            plano=plano,
            conversas=tuple(conversas),
            sobras=plano.alvos[len(conversas) :] + plano.sobras,
        )

    def _ler_conversa(
        self, leitor: LeitorDeConversas, alvo: Alvo, partida: datetime
    ) -> LeituraDaConversa:
        conversa = alvo.conversa
        mensagens: list[MensagemLida] = []
        encerramentos: list[Encerramento] = []
        cursor: str | None = None
        chegou = False
        sabe_quem_atende = alvo.ate is not None  # a leitura anterior já olhou o que veio antes

        def lida(desfecho: Desfecho) -> LeituraDaConversa:
            return LeituraDaConversa(conversa, desfecho, tuple(mensagens), tuple(encerramentos))

        for _ in range(self._limites.paginas_por_conversa):
            try:
                pagina = leitor.ler_mensagens(conversa, cursor)
            except FalhaDeLeitura as erro:
                if erro.codigo == CODIGO_CONVERSA_INEXISTENTE:
                    return LeituraDaConversa(conversa, Desfecho.INEXISTENTE)
                return LeituraDaConversa(conversa, Desfecho.FALHOU)
            except Exception:  # noqa: BLE001 - conector com defeito conta como falha, sem eco
                return LeituraDaConversa(conversa, Desfecho.FALHOU)
            if any(
                m.recebida is not None and m.recebida.conversa != conversa.id for m in pagina.itens
            ):
                return LeituraDaConversa(conversa, Desfecho.FALHOU)  # mensagem de outra conversa
            encerramentos.extend(
                e.model_copy(update={"mais_novas": e.mais_novas + len(mensagens)})
                for e in pagina.encerramentos
            )
            mensagens.extend(pagina.itens)
            cursor = pagina.proxima
            chegou = chegou or alcancou(pagina.itens, alvo, partida)
            sabe_quem_atende = sabe_quem_atende or mostra_quem_atende(
                pagina.itens, pagina.encerramentos
            )
            if cursor is None or (chegou and sabe_quem_atende):
                return lida(Desfecho.LIDA)
        return lida(Desfecho.TRUNCADA)

    # -- gravar: transação curta, sem rede ----------------------------------------------------

    def gravar(self, tx: Connection, feita: LeituraFeita) -> ResultadoDaLeitura:
        """Grava as mensagens novas, o que ficou devido, os alertas e a marca, tudo junto.

        Quem chama confirma (ADR-82). Se a transação é desfeita, nada mudou."""
        plano = feita.plano
        listagem = plano.listagem
        canal_id = plano.canal.id
        conta = exigir_conta(tx, plano.canal.tenant_id)
        chave = self._chave(tx, conta)
        agora = self._agora()
        if listagem is not None and not self._fechar(tx, conta, listagem, agora):
            return ResultadoDaLeitura(superada=True)
        # Antes das conversas: ele trava a linha do canal, na mesma ordem do `_fechar`.
        self._alertar_relogio(tx, feita, agora)
        novas = 0
        completa = not (feita.sobras or plano.recusadas) and (listagem is None or listagem.completa)
        for leitura in feita.conversas:
            desfecho = leitura.desfecho
            if desfecho in (Desfecho.LIDA, Desfecho.TRUNCADA):
                try:
                    with ponto_de_salvamento(tx):
                        novas += self._gravar_conversa(tx, chave, plano, leitura, agora)
                except Exception:  # noqa: BLE001 - uma conversa não impede a gravação das outras
                    desfecho = Desfecho.FALHOU
            if desfecho is Desfecho.FALHOU:
                completa = False
                if listagem is not None:
                    self._anotar_falha(tx, conta, canal_id, leitura.conversa.id, agora)
                continue
            if desfecho is Desfecho.INEXISTENTE:
                self._cumprir_releitura(tx, plano, leitura.conversa.id)
            if listagem is not None:
                repositorio.deixar_em_dia(tx, conta, canal_id, leitura.conversa.id)
        if listagem is not None:
            sobras = [alvo.conversa.id for alvo in feita.sobras]
            repositorio.deixar_devidas(tx, conta, canal_id, sobras, agora)
            self._alertar_esperas(tx, conta, listagem, agora)
        # Depois das conversas: a linha da leitura vem sempre atrás do controle da conversa.
        for recusada in plano.recusadas:
            self._anotar_falha(tx, conta, canal_id, recusada, agora)
        return ResultadoDaLeitura(mensagens=novas, completa=completa)

    def _fechar(self, tx: Connection, conta: str, listagem: Listagem, agora: datetime) -> bool:
        varredura = listagem.varredura
        marca = listagem.topo if listagem.alteradas_completas else None
        return repositorio.fechar_rodada(
            tx,
            conta,
            varredura.canal.id,
            varredura.rodada,
            # A marca é a hora do provedor. Uma hora no futuro faria a varredura pular tudo até lá.
            marca=None if marca is None else min(marca, agora),
            completa_em=agora if listagem.completa else None,
        )

    def _gravar_conversa(
        self,
        tx: Connection,
        chave: ChaveDaConta,
        plano: PlanoDeLeitura,
        leitura: LeituraDaConversa,
        agora: datetime,
    ) -> int:
        conta, canal_id, conversa = chave.conta, plano.canal.id, leitura.conversa.id
        namespace = namespace_da_leitura(canal_id)
        lidas = do_cliente(leitura.mensagens, plano.partida, leitura.encerramentos)
        # As travas têm uma ordem só: conversa do core e controle, linha da leitura, eventos. Assim
        # duas gravações da mesma conversa esperam uma pela outra em vez de se travarem, e nenhuma
        # espera por linha que o turno segure enquanto ele espera a linha da leitura.
        registros, reemitido = self._seguir_atendente(tx, chave, plano, leitura, lidas)
        ident = repositorio.travar_conversa(tx, conta, canal_id, conversa)
        self._gravar_registros(tx, chave, canal_id, registros, agora)
        mensagens = [(m, indices(chave, namespace, m.lida.id, self._versoes)) for m in lidas]
        gravados = eventos.resumos_por_indice(
            tx, conta, namespace, [indice for _, ids in mensagens for indice in ids.vivos]
        )
        novas = 0
        colidiu = reemitido
        for mensagem, ids in mensagens:
            lida = mensagem.lida
            resumo = resumo_do_corpo(chave, corpo_canonico(conversa, lida))
            anterior = next((gravados[i] for i in ids.vivos if i in gravados), None)
            if anterior is None and agora - lida.escrita_em > self._limites.idade_maxima:
                continue  # o registro pode ter saído na retenção: admitir seria responder de novo
            if anterior is None:
                evento = novo_id()
                # Confere de novo sob trava: o aviso e a varredura podem gravar ao mesmo tempo.
                anterior = eventos.registrar_evento(
                    tx,
                    conta,
                    evento,
                    namespace,
                    canal_id,
                    cifrar_id(chave, lida.id, tabela=_TABELA_DO_EVENTO, linha=evento),
                    ids,
                    resumo,
                    lida.escrita_em,
                )
            if anterior is not None:
                colidiu = colidiu or anterior != resumo
            elif lida.recebida is not None:
                gravar_envelope(
                    tx,
                    chave,
                    namespace=namespace,
                    id_evento=lida.id,
                    indice=ids.escrita,
                    canal_id=canal_id,
                    mensagem=lida.recebida,
                    recebido_em=lida.escrita_em,
                    atrasado=agora - lida.escrita_em > self._limites.frescor,
                    dispensado=mensagem.respondida,
                )
                novas += 1
        humanas = [m.escrita_em for m in leitura.mensagens if m.autor is AutorDaMensagem.HUMANO]
        if (
            leitura.desfecho is Desfecho.TRUNCADA
            and _releitura_do_plano(plano, conversa) is not None
        ):
            # O humano que respondeu pode estar no trecho que não foi lido. O que ficou para trás
            # sai da fila, com o alerta da leitura truncada: melhor que falar por cima dele.
            humanas.append(_SEMPRE)
        if leitura.encerramentos:
            humanas.append(_SEMPRE)  # fecha também o que ficou atrás do trecho lido
        if humanas and not fila.dispensar(
            tx,
            conta,
            namespace,
            canal_id,
            conversa,
            respondidas=[i for m, ids in mensagens if m.respondida for i in ids.vivos],
            abertas=[i for m, ids in mensagens if not m.respondida for i in ids.vivos],
            admitidas_antes_de=plano.planejado_em,
            escritas_ate=max(humanas),
        ):
            # A última vista não pode avançar com uma respondida ainda na fila: o bot falaria por
            # cima do humano. Desfaz só esta conversa, que é lida de novo.
            raise _FilaEmUso("outra transação está com um envelope já respondido")
        self._cumprir_releitura(tx, plano, conversa)
        if leitura.mensagens:
            vista = repositorio.cifrar_vista(chave, ident, leitura.mensagens[0].id)
            repositorio.anotar_vista(tx, conta, ident, vista)
        if leitura.desfecho is Desfecho.TRUNCADA:
            _alertar(tx, MotivoDoAlertaDuravel.LEITURA_FALHOU, ident)
        if colidiu and repositorio.anotar_colisao(
            tx, conta, ident, agora=agora, alertada_ate=agora - self._limites.repetir_alerta
        ):
            _alertar(tx, MotivoDoAlertaDuravel.COLISAO, ident)
        return novas

    def _seguir_atendente(
        self,
        tx: Connection,
        chave: ChaveDaConta,
        plano: PlanoDeLeitura,
        leitura: LeituraDaConversa,
        lidas: Sequence[MensagemDoCliente],
    ) -> tuple[list[_Registro], bool]:
        """Troca quem atende a conversa pelo que a leitura mostra de novo: cada mensagem de humano e
        cada encerramento valem uma vez, então o registro antigo que volta a ser o último não desfaz
        uma troca feita depois dele. Junto, anota a mensagem de cliente que o atendente não viu: ela
        sai da fila sem resposta do bot, e o provedor já não a mostra como espera. Devolve os
        registros ainda não vistos, que quem chama grava com a linha da conversa travada, e se algum
        id já visto voltou com outra hora (alerta `colisao`)."""
        canal, conversa = plano.canal, leitura.conversa.id
        alvo = next((a for a in plano.alvos if a.conversa.id == conversa), None)
        sinal = sinal_do_atendente(leitura)
        if alvo is None or sinal is None:
            return [], False
        novos, vistas, reemitidas = self._conferir_registros(tx, chave, canal.id, leitura)
        # O sinal aplicado conta como visto mesmo sem registro, salvo se o id dele é agora de outra
        # mensagem.
        if alvo.sinal is not None and alvo.sinal not in reemitidas:
            vistas.add(alvo.sinal)
        troca = troca_do_atendente(leitura, vistas)
        if troca is None:
            if sinal.marca != alvo.sinal and repositorio.sinal_mudou(
                tx, chave.conta, canal.id, conversa, alvo.sinal_cifrado
            ):
                raise _LeituraVelha("outra leitura já trocou quem atende a conversa")
            return novos, bool(reemitidas)
        ref = RefConversa(canal=canal, conversa=conversa)
        if troca.encerrou:
            self._controle.devolver_ao_bot(tx, ref)
        else:
            self._controle.assumir(tx, ref)
        ident = repositorio.garantir_conversa(tx, chave.conta, canal.id, conversa)
        humanas = [m.escrita_em for m in leitura.mensagens if m.autor is AutorDaMensagem.HUMANO]
        if not repositorio.anotar_sinal(
            tx,
            chave.conta,
            ident,
            repositorio.cifrar_sinal(chave, ident, sinal.marca),
            anterior=alvo.sinal_cifrado,
            nao_vista_desde=None if troca.encerrou else nao_vista_desde(leitura, lidas),
            humano_ate=None if troca.encerrou else max(humanas, default=None),
        ):
            # Não dá para saber qual das duas leituras é a mais nova. Desfaz só esta conversa, que é
            # lida de novo.
            raise _LeituraVelha("outra leitura já trocou quem atende a conversa")
        return novos, bool(reemitidas)

    def _conferir_registros(
        self,
        tx: Connection,
        chave: ChaveDaConta,
        canal_id: str,
        leitura: LeituraDaConversa,
    ) -> tuple[list[_Registro], set[str], set[str]]:
        """Separa os registros do atendente lidos em: a gravar, marcas já vistas e marcas cujo id
        voltou com outra hora. O primeiro registro fica sob o id; como a trilha é só de acréscimo,
        cada hora nova do mesmo id entra como outro, sob a versão com a hora, e vale uma vez."""
        conversa = leitura.conversa.id
        namespace = namespace_do_atendente(canal_id)
        lidos: dict[str, tuple[_Registro, _Registro]] = {}
        for marca, escrita_em in registros_do_atendente(leitura).items():
            versao = versao_do_registro(conversa, marca, escrita_em)
            resumo = resumo_do_corpo(chave, versao.encode())
            do_id, da_hora = (
                _Registro(i, resumo, escrita_em, indices(chave, namespace, i, self._versoes))
                for i in (id_do_registro(conversa, marca), versao)
            )
            lidos[marca] = (do_id, da_hora)
        gravados = eventos.resumos_por_indice(
            tx,
            chave.conta,
            namespace,
            [i for par in lidos.values() for r in par for i in r.ids.vivos],
        )
        novos: list[_Registro] = []
        vistas: set[str] = set()
        reemitidas: set[str] = set()
        for marca, (do_id, da_hora) in lidos.items():
            anterior = next((gravados[i] for i in do_id.ids.vivos if i in gravados), None)
            if anterior is None:
                novos.append(do_id)
            elif anterior == do_id.resumo or any(i in gravados for i in da_hora.ids.vivos):
                vistas.add(marca)
            else:
                novos.append(da_hora)
                reemitidas.add(marca)
        return novos, vistas, reemitidas

    @staticmethod
    def _gravar_registros(
        tx: Connection,
        chave: ChaveDaConta,
        canal_id: str,
        registros: Sequence[_Registro],
        agora: datetime,
    ) -> None:
        namespace = namespace_do_atendente(canal_id)
        for registro in registros:
            evento = novo_id()
            eventos.registrar_evento(
                tx,
                chave.conta,
                evento,
                namespace,
                canal_id,
                cifrar_id(chave, registro.id_evento, tabela=_TABELA_DO_EVENTO, linha=evento),
                registro.ids,
                registro.resumo,
                registro.escrita_em or agora,
            )

    @staticmethod
    def _cumprir_releitura(tx: Connection, plano: PlanoDeLeitura, conversa: str) -> None:
        """Só vale a exigência que já estava confirmada no plano: a leitura voltou até onde ela
        pede, ou até o limite de páginas, e as mensagens devolvidas já estavam na fila quando as
        respondidas saíram."""
        exigida = _releitura_do_plano(plano, conversa)
        if exigida is not None:
            canal = plano.canal
            repositorio.cumprir_releitura(tx, canal.tenant_id, canal.id, conversa, exigida)

    def _anotar_falha(
        self, tx: Connection, conta: str, canal_id: str, conversa: str, agora: datetime
    ) -> None:
        ident = repositorio.garantir_conversa(tx, conta, canal_id, conversa)
        falhas = repositorio.anotar_falha(tx, conta, ident, agora)
        if falhas == self._limites.falhas_da_conversa:
            _alertar(tx, MotivoDoAlertaDuravel.LEITURA_FALHOU, ident)

    def _alertar_esperas(
        self, tx: Connection, conta: str, listagem: Listagem, agora: datetime
    ) -> None:
        varredura = listagem.varredura
        limite = agora - self._limites.prazo_de_espera
        vencidas = {
            c.conversa.id: desde
            for c in listagem.em_espera
            if (desde := espera_que_conta(c, varredura.partida)) is not None and desde < limite
        }
        estados = repositorio.estados(tx, conta, varredura.canal.id, sorted(vencidas))
        for conversa, desde in vencidas.items():
            estado = estados.get(conversa)
            if estado is not None and estado["espera_alertada"] == desde:
                continue
            ident = repositorio.garantir_conversa(tx, conta, varredura.canal.id, conversa)
            if repositorio.anotar_espera(tx, conta, ident, desde):
                _alertar(tx, MotivoDoAlertaDuravel.ESPERA_VENCIDA, ident)
        for ident in repositorio.vencer_nao_vistas(tx, conta, varredura.canal.id, limite):
            _alertar(tx, MotivoDoAlertaDuravel.ESPERA_VENCIDA, ident)

    def _alertar_relogio(self, tx: Connection, feita: LeituraFeita, agora: datetime) -> None:
        """Mensagem de cliente à frente do nosso relógio: os dois servidores discordam da hora.
        `agora` é posterior à leitura, então atraso de rede não produz isso. Um por canal."""
        canal = feita.plano.canal
        limite = agora + self._limites.adiantamento_tolerado
        if any(
            m.autor is AutorDaMensagem.CLIENTE and m.escrita_em > limite
            for leitura in feita.conversas
            for m in leitura.mensagens
        ):
            ident = repositorio.marcar_relogio_adiantado(
                tx,
                canal.tenant_id,
                canal.id,
                agora=agora,
                alertada_ate=agora - self._limites.repetir_alerta,
            )
            if ident is not None:
                _alertar(tx, MotivoDoAlertaDuravel.RELOGIO_ADIANTADO, ident)

    # -- vigiar: tarefa própria ---------------------------------------------------------------

    def vigiar(self, tx: Connection, canal: CanalRef) -> bool:
        """Alerta `varredura_parada` se nenhuma rodada se completou dentro do prazo; `True` se
        alertou agora. Rode fora da tarefa da varredura: é ela que pode ter parado, e o canal que
        nunca foi varrido também alerta."""
        conta = exigir_conta(tx, canal.tenant_id)
        agora = self._agora()
        repositorio.garantir_varredura(tx, conta, canal.id, agora)
        parada = repositorio.marcar_parada(
            tx,
            conta,
            canal.id,
            agora=agora,
            completa_antes_de=agora - self._limites.prazo_da_varredura,
            alertada_ate=agora - self._limites.repetir_alerta,
        )
        if parada is None:
            return False
        _alertar(tx, MotivoDoAlertaDuravel.VARREDURA_PARADA, parada)
        return True


def _releitura_do_plano(plano: PlanoDeLeitura, conversa: str) -> datetime | None:
    return next((a.releitura for a in plano.alvos if a.conversa.id == conversa), None)


def _alvo(chave: ChaveDaConta, conversa: ConversaNoCanal, estado: RowMapping | None) -> Alvo:
    return Alvo(
        conversa=conversa,
        ate=repositorio.abrir_vista(chave, estado),
        releitura=None if estado is None else estado["reler_desde"],
        sinal=repositorio.abrir_sinal(chave, estado),
        sinal_cifrado=_bytes(estado),
    )


def _gravada(canal: CanalRef, linha: RowMapping) -> ConversaNoCanal | None:
    """A conversa de uma linha do banco; `None` se o contrato recusa o id. A regra do id (ADR-117)
    pode ser mais nova que a linha. O erro tem o valor, então não sobe."""
    try:
        return ConversaNoCanal(canal=canal, id=str(linha["conversa"]))
    except ValueError:
        return None


def _bytes(estado: RowMapping | None) -> bytes | None:
    cifrado = None if estado is None else estado["sinal_do_atendente_cifrado"]
    return None if cifrado is None else bytes(cifrado)


def devolver_para_releitura(
    tx: Connection, conversa: RefConversa, envelope_ids: Sequence[uuid.UUID]
) -> int:
    """Devolve à fila as mensagens de uma resposta encerrada sem envio, porque a conversa mudou, e
    exige uma leitura nova antes do próximo turno: é ela que tira da fila o que um humano respondeu.
    Devolve quantas voltaram. Conversa de outra conta não muda nada."""
    ids = exigir_ids(envelope_ids)
    conta = conta_da_transacao(tx)
    if conversa.canal.tenant_id != conta or not ids:
        return 0
    canal_id = conversa.canal.id
    # A fila antes da linha da leitura. `gravar` faz o contrário, mas nunca espera pela fila
    # (`dispensar` pula o que está travado): as duas transações não se travam.
    voltaram = fila.devolver_consumidos(tx, conta, canal_id, conversa.conversa, ids)
    ident = repositorio.garantir_conversa(tx, conta, canal_id, conversa.conversa)
    repositorio.exigir_releitura(tx, conta, ident)
    return voltaram


def conversas_a_reler(tx: Connection, *, limite: int) -> list[ConversaNoCanal]:
    """Conversas da conta que esperam a leitura exigida por `devolver_para_releitura`, para o worker
    lê-las já, com `planejar_aviso`. Sem isso o cliente espera a varredura, que as lê do mesmo jeito
    e cuida das que falham, inclusive a de id recusado pelo contrato, que fica fora daqui."""
    conta = conta_da_transacao(tx)
    conversas = (
        _gravada(CanalRef(tenant_id=conta, id=str(linha["canal_id"])), linha)
        for linha in repositorio.a_reler(tx, conta, limite)
    )
    return [conversa for conversa in conversas if conversa is not None]


def espera_releitura(tx: Connection, conversa: RefConversa) -> bool:
    """A conversa espera a leitura que `devolver_para_releitura` exigiu: ainda não vai a turno."""
    conta = conta_da_transacao(tx)
    return (
        conversa.canal.tenant_id == conta
        and repositorio.releitura_exigida(tx, conta, conversa.canal.id, conversa.conversa)
        is not None
    )


def fixar_vista(
    tx: Connection, chave: ChaveDaConta, conversa: RefConversa, id_mensagem: str
) -> None:
    """Guarda a última mensagem que o turno viu (a de `ultima_vista`, lida antes da fila). Se a
    resposta dele cair, a releitura volta até ela e acha o humano que respondeu no meio, mesmo que
    outra leitura já tenha passado dele. Chame depois de mexer na fila."""
    conta = exigir_conta(tx, conversa.canal.tenant_id)
    ident = repositorio.garantir_conversa(tx, conta, conversa.canal.id, conversa.conversa)
    repositorio.fixar_vista(tx, conta, ident, repositorio.cifrar_vista(chave, ident, id_mensagem))


def ultima_vista(tx: Connection, chave: ChaveDaConta, conversa: RefConversa) -> str | None:
    """Id da última mensagem vista da conversa, de qualquer autor (`Envio.ultima_vista`), ou `None`
    se ela nunca foi lida.

    No turno, chame **antes** de `ler_pendentes`, na mesma transação. Ao contrário, a resposta de um
    humano gravada entre as duas consultas contaria como vista, e o bot falaria por cima dela."""
    exigir_chave_da_transacao(tx, chave)
    conta = conta_da_transacao(tx)
    if conversa.canal.tenant_id != conta:
        return None
    estado = repositorio.estados(tx, conta, conversa.canal.id, (conversa.conversa,))
    return repositorio.abrir_vista(chave, estado.get(conversa.conversa))
