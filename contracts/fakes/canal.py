"""Fake do ``ChannelTransport`` v1 e casos de contrato compartilhados. Contrato: canal v1.

``TransporteFalso`` cumpre o contrato em memória, inclusive os erros: confere canal, chave de
idempotência, capacidades, política de envio, conversa e última vista, nesta ordem, e só então
"envia". Falhas do provedor são programadas com ``programar_falha``; avisos de status, com
``simular_status``; mensagens que chegam à conversa, com ``chega_mensagem``.

Como o contrato pede, o fake guarda as chaves só em memória, numa instância (um processo): uma
instância nova não lembra chave nenhuma. A associação durável entre chave e envio é da outbox do
core; o fake não a imita.

``casos_de_contrato`` devolve as verificações que valem para qualquer implementação. Cada caso tem
``nome``, ``executar`` e ``verificar``, no formato do kit ``connectors/_testing`` (X0.3); os testes
de conector rodam a mesma lista contra o fake e contra o conector real.
"""

from __future__ import annotations

import hashlib
import hmac
import secrets
import uuid
import warnings
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

from contracts.canal import (
    CODIGO_CONVERSA_DE_OUTRO_CONTATO,
    CODIGO_CONVERSA_INEXISTENTE,
    CODIGO_CONVERSA_MUDOU,
    CanalDivergente,
    CanalRef,
    CapacidadesDoCanal,
    ChannelTransport,
    ChaveDeIdempotenciaReutilizada,
    ConteudoNaoSuportado,
    ConversaNoCanal,
    DeliveryStatus,
    DescricaoDoCanal,
    Envio,
    ErroDeCanal,
    Escolha,
    ForaDaJanela,
    IdentidadeNoCanal,
    MidiaAnexa,
    ModoDeEnvio,
    Opcao,
    PoliticaDeEnvio,
    Recibo,
    RecusadoPeloProvedor,
    ResultadoDesconhecido,
    Template,
    Texto,
    TipoDeIdentidade,
)
from contracts.conta import MarcaRef
from contracts.leitura import AutorDaMensagem
from contracts.midia import MidiaRef, TipoDeMidia

_ESPACO_DOS_IDS = uuid.UUID("5d2c8f0a-7b1e-4c3d-9a6f-2e4b6c8d0f1a")
INSTANTE_PADRAO = datetime(2027, 1, 4, 12, 0, tzinfo=UTC)

CONTATO_FICTICIO = "contato-ficticio-0001"
CONVERSA_FICTICIA = "conversa-0001"
"""Conversa do contato fictício que o fake conhece de saída (ADR-108)."""
OUTRA_CONVERSA_FICTICIA = "conversa-0002"
"""Segunda conversa do mesmo contato fictício, para os casos de impressão com conversa."""
CONVERSA_DE_OUTRO_CONTATO = "conversa-0003"
"""Conversa da mesma inbox, de outro contato: o envio para o contato fictício nela é recusado."""
CONVERSA_DE_OUTRA_INBOX = "conversa-alheia-0001"
"""Conversa invisível à credencial da conta do fake (inexistente, ou de outra conta): recusada
como ``conversa-inexistente``, sem revelar que existe noutro lugar (ADR-45)."""
CONVERSAS_ALHEIAS = (CONVERSA_DE_OUTRO_CONTATO, CONVERSA_DE_OUTRA_INBOX)

_AUTORES_QUE_MUDAM = frozenset({AutorDaMensagem.CLIENTE, AutorDaMensagem.HUMANO})


def conversas_ficticias() -> dict[str, str]:
    """Conversas que o "provedor" do fake conhece, com o contato de cada uma."""
    return {
        CONVERSA_FICTICIA: CONTATO_FICTICIO,
        OUTRA_CONVERSA_FICTICIA: CONTATO_FICTICIO,
        CONVERSA_DE_OUTRO_CONTATO: "contato-ficticio-0002",
    }


def capacidades_completas() -> CapacidadesDoCanal:
    """Canal fictício com 3 botões, lista de 10, janela de 24 h, só template fora dela e no envio
    proativo, as quatro mídias e todos os status. Não declara a conferência antes do envio: quem a
    testa acrescenta ``confere_antes_de_enviar=True``."""
    return CapacidadesDoCanal(
        identidade=TipoDeIdentidade.TELEFONE,
        politica=PoliticaDeEnvio(
            janela_segundos=24 * 3600,
            fora_da_janela=ModoDeEnvio.SO_TEMPLATE,
            envio_proativo=ModoDeEnvio.SO_TEMPLATE,
        ),
        max_botoes=3,
        max_opcoes_lista=10,
        tipos_de_midia=frozenset(TipoDeMidia),
        templates=True,
        status_informados=frozenset(
            {DeliveryStatus.ENTREGUE, DeliveryStatus.LIDA, DeliveryStatus.FALHOU}
        ),
    )


def descricao_ficticia(
    tenant_id: str = "empresa-aaaa",
    canal_id: str = "canal-0001",
    capacidades: CapacidadesDoCanal | None = None,
) -> DescricaoDoCanal:
    """Canal fictício de uma marca fictícia; capacidades completas se nada for passado."""
    return DescricaoDoCanal(
        canal=CanalRef(tenant_id=tenant_id, id=canal_id),
        dono=MarcaRef(tenant_id=tenant_id, id="marca-0001"),
        capacidades=capacidades or capacidades_completas(),
    )


@dataclass(frozen=True, slots=True)
class MensagemEnviada:
    """O que o fake entregou ao "provedor". ``confirmada`` é falso quando saiu sem recibo."""

    envio: Envio
    id_externo: str
    confirmada: bool


@dataclass(slots=True)
class _FalhaProgramada:
    erro: ErroDeCanal
    saiu_mesmo_assim: bool


@dataclass
class TransporteFalso:
    """``ChannelTransport`` v1 em memória.

    Uma instância é um processo do transporte: recibo e recusa de chave valem só dentro dela, e
    nada sobrevive a uma instância nova. Nenhum retry interno. A chave só é memorizada depois
    do sucesso, junto de uma impressão do envio (HMAC com segredo da instância), nunca do
    ``Envio`` com dado pessoal; depois de falha, a mesma chave com o mesmo envio é tentada de novo.

    - ``relogio`` dá o instante atual com fuso (padrão: um instante fixo, para testes estáveis).
    - ``enviadas`` lista o que chegou ao "provedor", inclusive duplicatas depois de
      ``ResultadoDesconhecido`` com ``saiu_mesmo_assim=True``.
    - ``conversas`` são as conversas visíveis à credencial da conta deste canal no "provedor",
      com o contato de cada uma (padrão: ``conversas_ficticias()``); fora delas, a conversa é
      ``conversa-inexistente``. Envio com ``conversa`` fora delas, ou de outro
      contato, é ``RecusadoPeloProvedor(definitivo=True)`` sem sair (item 7 do contrato).
      ``nova_conversa`` abre outra, mais recente, para um contato.
    - ``mensagens`` são as mensagens de cada conversa, da mais antiga para a mais nova, como
      ``(id, autor)``. Envio feito numa conversa entra nela como mensagem do bot. É o que a
      conferência do item 8 olha quando as capacidades declaram ``confere_antes_de_enviar``.
    """

    descricao: DescricaoDoCanal = field(default_factory=descricao_ficticia)
    conversas: dict[str, str] = field(default_factory=conversas_ficticias)
    relogio: Callable[[], datetime] = lambda: INSTANTE_PADRAO
    enviadas: list[MensagemEnviada] = field(default_factory=list)
    mensagens: dict[str, list[tuple[str, AutorDaMensagem]]] = field(default_factory=dict)
    _recibos: dict[str, tuple[str, Recibo]] = field(default_factory=dict)
    _segredo: bytes = field(default_factory=lambda: secrets.token_bytes(32), repr=False)
    _por_id_externo: dict[str, str] = field(default_factory=dict)
    _falhas: list[_FalhaProgramada] = field(default_factory=list)

    def descrever(self) -> DescricaoDoCanal:
        return self.descricao

    def enviar(self, envio: Envio) -> Recibo:
        if envio.destinatario.canal != self.descricao.canal:
            raise CanalDivergente("destinatário de outro canal ou conta")
        if envio.conversa is not None and envio.conversa.canal != self.descricao.canal:
            raise CanalDivergente("conversa de outro canal ou conta")
        anterior = self._recibos.get(envio.chave_idempotencia)
        if anterior is not None:
            impressao_anterior, recibo = anterior
            if not hmac.compare_digest(impressao_anterior, self._impressao(envio)):
                raise ChaveDeIdempotenciaReutilizada("chave já usada com outro envio")
            return recibo
        agora = self.relogio()
        self.descricao.capacidades.conferir_envio(envio, agora)
        self._conferir_conversa(envio)
        self._conferir_ultima_vista(envio)
        id_externo = self._novo_id_externo()
        if self._falhas:
            falha = self._falhas.pop(0)
            if falha.saiu_mesmo_assim:
                self._entregar(MensagemEnviada(envio, id_externo, confirmada=False))
            raise falha.erro
        recibo = Recibo(
            chave_idempotencia=envio.chave_idempotencia,
            canal=self.descricao.canal,
            id_externo=id_externo,
            status=DeliveryStatus.ENVIADA,
            atualizado_em=agora.astimezone(UTC),
        )
        self._entregar(MensagemEnviada(envio, id_externo, confirmada=True))
        self._recibos[envio.chave_idempotencia] = (self._impressao(envio), recibo)
        self._por_id_externo[id_externo] = envio.chave_idempotencia
        return recibo

    def nova_conversa(self, id_no_canal: str = CONTATO_FICTICIO) -> str:
        """Abre no "provedor" uma conversa nova, a mais recente, do contato. Devolve o id."""
        id_conversa = f"conversa-nova-{len(self.conversas) + 1:04d}"
        self.conversas[id_conversa] = id_no_canal
        return id_conversa

    def conversa_atual(self, id_no_canal: str) -> str | None:
        """A conversa mais recente do contato, ou ``None`` (só para imitar conector errado)."""
        do_contato = [c for c, contato in self.conversas.items() if contato == id_no_canal]
        return do_contato[-1] if do_contato else None

    def chega_mensagem(self, conversa: str, autor: AutorDaMensagem) -> str:
        """Acrescenta à conversa a mensagem mais nova, de ``autor``. Devolve o id dela."""
        ordem = sum(len(mensagens) for mensagens in self.mensagens.values()) + 1
        id_mensagem = f"mensagem-{ordem:04d}"
        self.mensagens.setdefault(conversa, []).append((id_mensagem, autor))
        return id_mensagem

    def _entregar(self, mensagem: MensagemEnviada) -> None:
        self.enviadas.append(mensagem)
        conversa = mensagem.envio.conversa
        if conversa is not None:
            self.mensagens.setdefault(conversa.id, []).append(
                (mensagem.id_externo, AutorDaMensagem.BOT)
            )

    def _conferir_ultima_vista(self, envio: Envio) -> None:
        """Item 8: recusa se a conversa mudou depois de ``envio.ultima_vista``."""
        if envio.ultima_vista is None or envio.conversa is None:
            return
        mensagens = self.mensagens.get(envio.conversa.id, [])
        ids = [id_mensagem for id_mensagem, _ in mensagens]
        if envio.ultima_vista in ids:
            posteriores = mensagens[ids.index(envio.ultima_vista) + 1 :]
            if not any(autor in _AUTORES_QUE_MUDAM for _, autor in posteriores):
                return
        raise RecusadoPeloProvedor(CODIGO_CONVERSA_MUDOU, definitivo=True)

    def _conferir_conversa(self, envio: Envio) -> None:
        conversa = envio.conversa
        if conversa is None:
            return
        contato = self.conversas.get(conversa.id)
        if contato is None:
            raise RecusadoPeloProvedor(CODIGO_CONVERSA_INEXISTENTE, definitivo=True)
        if contato != envio.destinatario.id_no_canal:
            raise RecusadoPeloProvedor(CODIGO_CONVERSA_DE_OUTRO_CONTATO, definitivo=True)

    def programar_falha(self, erro: ErroDeCanal, *, saiu_mesmo_assim: bool = False) -> None:
        """O próximo envio que passar das conferências falha com ``erro``.

        ``saiu_mesmo_assim`` só faz sentido com ``ResultadoDesconhecido``: a mensagem chega ao
        contato, mas sem recibo. Levanta ``ValueError`` se usado com outro erro.
        """
        if saiu_mesmo_assim and not isinstance(erro, ResultadoDesconhecido):
            raise ValueError("só ResultadoDesconhecido pode ter saído mesmo assim")
        self._falhas.append(_FalhaProgramada(erro, saiu_mesmo_assim))

    def simular_status(
        self,
        id_externo: str,
        status: DeliveryStatus,
        em: datetime,
        codigo_erro: str | None = None,
    ) -> Recibo:
        """Aplica um aviso de status já conferido ao recibo guardado (``Recibo.avancar``).

        Levanta ``KeyError`` se o id externo não é de um recibo deste transporte.
        """
        chave = self._por_id_externo[id_externo]
        impressao, recibo = self._recibos[chave]
        novo = recibo.avancar(status, em, codigo_erro)
        self._recibos[chave] = (impressao, novo)
        return novo

    def _impressao(self, envio: Envio) -> str:
        """HMAC-SHA256 do envio inteiro, com o instante em UTC: envios iguais dão a mesma."""
        ultima = envio.ultima_entrada_em
        normal = envio.model_copy(
            update={"ultima_entrada_em": None if ultima is None else ultima.astimezone(UTC)}
        )
        corpo = normal.model_dump_json().encode("utf-8")
        return hmac.new(self._segredo, corpo, hashlib.sha256).hexdigest()

    def _novo_id_externo(self) -> str:
        ordem = len(self.enviadas) + 1
        return f"ext-{uuid.uuid5(_ESPACO_DOS_IDS, f'{self.descricao.canal.id}/{ordem}')}"


# ---------------------------------------------------------------------------------------------
# Casos de contrato (mesmo formato do kit X0.3)
# ---------------------------------------------------------------------------------------------

CASO_DEPOIS_DA_RECUSA = "repete o envio depois de recusa transitória"
CASO_CHAVE_EM_OUTRA_CONVERSA = "mesma chave em outra conversa é reutilização"
CASO_CONVERSA_ALHEIA = "recusa conversa que não é do contato"
CASO_CONFERE_ANTES_DE_ENVIAR = "confere a conversa antes de enviar"
CASO_SEM_CONFERENCIA_DECLARADA = "recusa última vista em canal que não a confere"


class CasosDeNovaTentativaNaoExercitados(UserWarning):
    """``casos_de_contrato`` sem ``provocar_recusa_transitoria``: o caso de nova tentativa não
    rodou."""


@dataclass(frozen=True, slots=True)
class CasoDeContrato:
    """Uma operação e sua asserção. Mesmos atributos de ``VerificacaoContrato`` do kit X0.3."""

    nome: str
    executar: Callable[[Any], Any]
    verificar: Callable[[Any], None]


def _exigir(condicao: bool, mensagem: str) -> None:
    if not condicao:
        raise AssertionError(mensagem)


def _tentar(acao: Callable[[], Any]) -> Any:
    try:
        return acao()
    except ErroDeCanal as erro:
        return erro


def casos_de_contrato(
    id_no_canal: str = "contato-ficticio-0001",
    relogio: Callable[[], datetime] = lambda: datetime.now(UTC),
    provocar_recusa_transitoria: Callable[[Any], None] | None = None,
    *,
    conversa: str | None = None,
    outra_conversa: str | None = None,
    conversas_alheias: tuple[str, ...] = (),
    chegar_mensagem: Callable[[Any, str, AutorDaMensagem], str] | None = None,
) -> list[CasoDeContrato]:
    """Verificações do ``ChannelTransport`` v1 que valem para qualquer implementação.

    Conversa do provedor (ADR-108, item 7 de ``enviar``), para o transporte que envia numa
    conversa (Chatwoot). Sem ``conversa`` a lista é a de antes e nenhum envio leva conversa; com
    ela, todo envio dos casos comuns vai nessa conversa, no canal do destinatário (no caso do
    destinatário de outro canal, no canal alheio, como ``Envio`` exige), e os outros dois
    argumentos são obrigatórios: a falta levanta ``ValueError`` (sem eles os casos que reprovam
    impressão sem conversa e envio na conversa de outro contato não rodariam). Os dois casos de
    conversa usam a conversa própria de cada envio, inclusive nenhuma:

    - ``conversa`` e ``outra_conversa``: duas conversas do contato ``id_no_canal`` na inbox do
      canal. Entra "mesma chave em outra conversa é reutilização": a conversa entra na impressão.
    - ``conversas_alheias``: ao menos uma conversa invisível à credencial da conta (inexistente
      ou de outra conta) e uma visível a ela, mas de outro contato ou de outra inbox. Entra
      "recusa conversa que não é do contato":
      ``RecusadoPeloProvedor`` definitivo antes do POST, com ``CODIGO_CONVERSA_INEXISTENTE`` e
      ``CODIGO_CONVERSA_DE_OUTRO_CONTATO`` (os dois precisam aparecer).

    Conferência antes do envio (ADR-110, item 8 de ``enviar``), também só com ``conversa``:

    - ``CASO_CONFERE_ANTES_DE_ENVIAR`` vale para quem declara ``confere_antes_de_enviar``; para os
      outros não se aplica e passa. ``chegar_mensagem(impl, conversa, autor)`` põe no provedor a
      mensagem mais nova da conversa, do autor dado, e devolve o id que a leitura mostra
      (``MensagemLida.id``). Quem declara a capacidade sem passar o gancho reprova. O caso
      chama o gancho com os quatro autores em ``conversa`` e com ``cliente`` em
      ``outra_conversa``. Falha ao conferir (item 8c) não é exercitada aqui: é teste do conector.
    - ``CASO_SEM_CONFERENCIA_DECLARADA`` vale para quem não a declara: envio com ``ultima_vista``
      é ``ConteudoNaoSuportado``, nunca enviado sem conferir.

    ``id_no_canal`` é o contato fictício que a implementação aceita (no conector real, o do
    cassete). ``relogio`` precisa andar junto com o da implementação; o padrão é o relógio real,
    e o fake usado com ele deve receber o mesmo relógio. Os casos se adaptam às capacidades que
    a implementação declara: o que ela não declara precisa ser recusado.

    Os casos de chave (repetição, reutilização e nova tentativa depois de recusa) valem dentro
    de uma instância, ou seja, de um processo: rodam as chamadas na mesma ``impl``. Nenhum caso
    exige lembrar a chave depois de reiniciar, porque o contrato não pede estado durável de chaves
    no transporte.
    Eles enviam texto; se o canal recusar com ``ForaDaJanela`` no modo ``so_template`` e declarar
    templates, enviam template com outra chave. Canal que não admite nem um nem outro reprova
    com "caso de chave não exercitado", em vez de passar sem testar.

    ``provocar_recusa_transitoria`` arma a implementação para que a próxima tentativa que passar
    das conferências termine em ``RecusadoPeloProvedor(definitivo=False)`` sem a mensagem sair
    (no conector, o cassete com 429 ou 503 que o provedor documenta como não admitido) e
    acrescenta o caso ``CASO_DEPOIS_DA_RECUSA``. O caso reprova quem reserva a chave antes do
    POST ou devolve a recusa guardada sem tentar: a mesma chave com o mesmo envio é tentada de
    novo e devolve recibo, e só então a chave fica memorizada. O gancho é obrigatório para
    conector real; sem ele, a função emite o aviso ``CasosDeNovaTentativaNaoExercitados``. Numa
    versão seguinte, depois que o kit ``connectors/_testing`` o passar, vira parâmetro
    obrigatório.

    Não há aqui caso de nova tentativa depois de ``ResultadoDesconhecido``: quem chama só repete
    depois de provar ``nao_efetivado`` por leitura (``ChannelTransport.enviar``, item c), e isso
    precisa da segunda porta. O caso fica nos de reconciliação
    (``CASO_REENVIO_DEPOIS_DE_NAO_EFETIVADO`` em ``contracts/fakes/reconciliacao.py``), que lê
    antes de repetir. Chamar ``enviar`` de novo logo depois do desconhecido ensinaria uma
    duplicata num provedor que não deduplica.
    """

    if conversa is not None:
        faltam = [
            nome
            for nome, valor in (
                ("outra_conversa", outra_conversa),
                ("conversas_alheias", conversas_alheias),
            )
            if not valor
        ]
        if faltam:
            raise ValueError(
                f"com conversa, faltam {', '.join(faltam)}: sem eles não rodam os casos que "
                "reprovam a impressão sem a conversa e o envio na conversa de outro contato"
            )

    def para(impl: ChannelTransport) -> IdentidadeNoCanal:
        return IdentidadeNoCanal(canal=impl.descrever().canal, id_no_canal=id_no_canal)

    def recente() -> datetime:
        return relogio() - timedelta(minutes=1)

    def conversa_padrao(canal: CanalRef) -> ConversaNoCanal | None:
        """A conversa ``conversa`` no canal do destinatário, ou ``None`` sem o argumento."""
        if conversa is None:
            return None
        return ConversaNoCanal(canal=canal, id=conversa)

    def envio(
        impl: ChannelTransport, conteudo: Any, chave: str, ultima: datetime | None = None
    ) -> Envio:
        """Envio ao contato, na conversa padrão; sem ``ultima``, o contato escreveu há um
        minuto."""
        return Envio(
            destinatario=para(impl),
            conteudo=conteudo,
            chave_idempotencia=chave,
            ultima_entrada_em=ultima or recente(),
            conversa=conversa_padrao(impl.descrever().canal),
        )

    def texto_na_janela(impl: ChannelTransport) -> tuple[ModoDeEnvio, Any]:
        e = envio(impl, Texto(corpo="Mensagem de teste."), "caso-texto-1")
        modo = impl.descrever().capacidades.politica.modo(e.ultima_entrada_em, relogio())
        return modo, _tentar(lambda: impl.enviar(e))

    def verificar_texto(resultado: tuple[ModoDeEnvio, Any]) -> None:
        modo, saida = resultado
        if modo is ModoDeEnvio.LIVRE:
            _exigir(isinstance(saida, Recibo), f"esperava recibo, veio {saida!r}")
            _exigir(saida.status is DeliveryStatus.ENVIADA, "recibo novo não está enviada")
            _exigir(saida.chave_idempotencia == "caso-texto-1", "recibo com outra chave")
        else:
            _exigir(isinstance(saida, ForaDaJanela), f"esperava ForaDaJanela, veio {saida!r}")

    def conteudo_de_chave(tipo: str, indice: int) -> Texto | Template:
        if tipo == "texto":
            return Texto(corpo=f"Mensagem {indice} do caso de chave.")
        return Template(nome="aviso_ficticio", idioma="pt_BR", parametros=(f"valor {indice}",))

    def com_alternativa(
        impl: ChannelTransport,
        chave: str,
        executar: Callable[[Callable[[int], Envio]], tuple[Any, ...]],
    ) -> tuple[Any, ...]:
        """Roda ``executar`` com texto; se o canal recusar por ``ForaDaJanela`` e só admitir
        template agora, roda de novo com template e chave própria (nada saiu na primeira)."""

        def fabrica(tipo: str, k: str) -> Callable[[int], Envio]:
            return lambda indice: envio(impl, conteudo_de_chave(tipo, indice), k)

        resultado = executar(fabrica("texto", chave))
        primeiro = resultado[0]
        if (
            isinstance(primeiro, ForaDaJanela)
            and primeiro.modo is ModoDeEnvio.SO_TEMPLATE
            and impl.descrever().capacidades.templates
        ):
            resultado = executar(fabrica("template", f"{chave}-t"))
        return resultado

    def exigir_exercitado(primeiro: Any) -> None:
        _exigir(
            not isinstance(primeiro, ForaDaJanela),
            "caso de chave não exercitado: o canal não admite texto nem template agora",
        )

    def repeticao(impl: ChannelTransport) -> tuple[Any, ...]:
        def executar(fazer: Callable[[int], Envio]) -> tuple[Any, ...]:
            e = fazer(1)
            return _tentar(lambda: impl.enviar(e)), _tentar(lambda: impl.enviar(e))

        return com_alternativa(impl, "caso-repeticao-1", executar)

    def verificar_repeticao(resultado: tuple[Any, ...]) -> None:
        primeiro, segundo = resultado
        exigir_exercitado(primeiro)
        _exigir(isinstance(primeiro, Recibo), f"esperava recibo, veio {primeiro!r}")
        _exigir(segundo == primeiro, "repetição com a mesma chave devolveu outro recibo")

    def chave_reutilizada(impl: ChannelTransport) -> tuple[Any, ...]:
        def executar(fazer: Callable[[int], Envio]) -> tuple[Any, ...]:
            um, dois = fazer(1), fazer(2)
            return _tentar(lambda: impl.enviar(um)), _tentar(lambda: impl.enviar(dois))

        return com_alternativa(impl, "caso-chave-1", executar)

    def verificar_chave(resultado: tuple[Any, ...]) -> None:
        primeiro, outro = resultado
        exigir_exercitado(primeiro)
        _exigir(isinstance(primeiro, Recibo), f"esperava recibo, veio {primeiro!r}")
        _exigir(
            isinstance(outro, ChaveDeIdempotenciaReutilizada),
            f"esperava ChaveDeIdempotenciaReutilizada, veio {outro!r}",
        )

    def depois_da_recusa(
        armar: Callable[[Any], None],
    ) -> Callable[[ChannelTransport], tuple[Any, ...]]:
        def executar_caso(impl: ChannelTransport) -> tuple[Any, ...]:
            armar(impl)  # uma vez só: a recusa armada espera a primeira tentativa que sair

            def executar(fazer: Callable[[int], Envio]) -> tuple[Any, ...]:
                e = fazer(1)
                return (
                    _tentar(lambda: impl.enviar(e)),
                    _tentar(lambda: impl.enviar(e)),
                    _tentar(lambda: impl.enviar(e)),
                )

            return com_alternativa(impl, "caso-recusa-1", executar)

        return executar_caso

    def verificar_depois_da_recusa(resultado: tuple[Any, ...]) -> None:
        primeiro, segundo, terceiro = resultado
        exigir_exercitado(primeiro)
        _exigir(
            isinstance(primeiro, RecusadoPeloProvedor),
            f"esperava RecusadoPeloProvedor, veio {primeiro!r}",
        )
        _exigir(not primeiro.definitivo, "recusa armada como transitória veio definitiva")
        _exigir(
            isinstance(segundo, Recibo),
            f"mesma chave e mesmo envio depois da recusa não foi tentado: {segundo!r}",
        )
        _exigir(terceiro == segundo, "depois do sucesso a chave não ficou memorizada")

    def escolha_acima(impl: ChannelTransport) -> Any:
        limite = impl.descrever().capacidades.max_opcoes
        opcoes = tuple(Opcao(id=f"opcao-{n}", rotulo=f"Opção {n}") for n in range(limite + 1))
        escolha = Escolha(corpo="Escolha uma opção.", opcoes=opcoes)
        return _tentar(lambda: impl.enviar(envio(impl, escolha, "caso-escolha-1")))

    def verificar_escolha(saida: Any) -> None:
        _exigir(isinstance(saida, ConteudoNaoSuportado), f"esperava recusa, veio {saida!r}")

    def midia_nao_declarada(impl: ChannelTransport) -> Any:
        declarados = impl.descrever().capacidades.tipos_de_midia or frozenset()
        faltando = [t for t in TipoDeMidia if t not in declarados]
        if not faltando:
            return None
        canal = impl.descrever().canal
        midia = MidiaRef(tenant_id=canal.tenant_id, id="midia-0001", tipo_de_midia=faltando[0])
        return _tentar(lambda: impl.enviar(envio(impl, MidiaAnexa(midia=midia), "caso-midia-1")))

    def verificar_midia(saida: Any) -> None:
        if saida is not None:
            _exigir(isinstance(saida, ConteudoNaoSuportado), f"esperava recusa, veio {saida!r}")

    def template_sem_suporte(impl: ChannelTransport) -> Any:
        if impl.descrever().capacidades.templates:
            return None
        modelo = Template(nome="aviso_ficticio", idioma="pt_BR")
        return _tentar(lambda: impl.enviar(envio(impl, modelo, "caso-template-1")))

    def texto_fora_da_janela(impl: ChannelTransport) -> tuple[ModoDeEnvio, Any]:
        politica = impl.descrever().capacidades.politica
        ultima = relogio() - timedelta(seconds=(politica.janela_segundos or 0) + 3600)
        e = envio(impl, Texto(corpo="Fora da janela."), "caso-fora-1", ultima)
        return politica.modo(ultima, relogio()), _tentar(lambda: impl.enviar(e))

    def proativo(impl: ChannelTransport) -> tuple[ModoDeEnvio, Any]:
        e = Envio(
            destinatario=para(impl),
            conteudo=Texto(corpo="Primeiro contato."),
            chave_idempotencia="caso-proativo-1",
            conversa=conversa_padrao(impl.descrever().canal),
        )
        return impl.descrever().capacidades.politica.modo(None, relogio()), _tentar(
            lambda: impl.enviar(e)
        )

    def outro_canal(impl: ChannelTransport) -> Any:
        # ``Envio`` exige a conversa no canal do destinatário: a conversa padrão vai no canal
        # alheio, e o transporte recusa pelo destinatário antes de olhar a conversa.
        canal = impl.descrever().canal
        alheio = CanalRef(tenant_id=canal.tenant_id, id=f"{canal.id}-outro")
        e = Envio(
            destinatario=IdentidadeNoCanal(canal=alheio, id_no_canal=id_no_canal),
            conteudo=Texto(corpo="Canal errado."),
            chave_idempotencia="caso-canal-1",
            ultima_entrada_em=recente(),
            conversa=conversa_padrao(alheio),
        )
        return _tentar(lambda: impl.enviar(e))

    def verificar_canal(saida: Any) -> None:
        _exigir(isinstance(saida, CanalDivergente), f"esperava CanalDivergente, veio {saida!r}")

    def na_conversa(impl: ChannelTransport, e: Envio, id_conversa: str | None) -> Envio:
        canal = impl.descrever().canal
        alvo = None if id_conversa is None else ConversaNoCanal(canal=canal, id=id_conversa)
        return e.model_copy(update={"conversa": alvo})

    def chave_em_outra_conversa(
        primeira: str, segunda: str
    ) -> Callable[[ChannelTransport], tuple[Any, ...]]:
        def executar_caso(impl: ChannelTransport) -> tuple[Any, ...]:
            def executar(fazer: Callable[[int], Envio]) -> tuple[Any, ...]:
                e = fazer(1)
                um = na_conversa(impl, e, primeira)
                dois = na_conversa(impl, e, segunda)
                sem = na_conversa(impl, e, None)
                return (
                    _tentar(lambda: impl.enviar(um)),
                    _tentar(lambda: impl.enviar(dois)),
                    _tentar(lambda: impl.enviar(sem)),
                    _tentar(lambda: impl.enviar(um)),
                )

            return com_alternativa(impl, "caso-conversa-1", executar)

        return executar_caso

    def verificar_chave_em_outra_conversa(resultado: tuple[Any, ...]) -> None:
        primeiro, outra, sem, repetido = resultado
        exigir_exercitado(primeiro)
        _exigir(isinstance(primeiro, Recibo), f"esperava recibo, veio {primeiro!r}")
        for saida in (outra, sem):
            _exigir(
                isinstance(saida, ChaveDeIdempotenciaReutilizada),
                f"mesma chave em outra conversa: esperava ChaveDeIdempotenciaReutilizada, "
                f"veio {saida!r}",
            )
        _exigir(repetido == primeiro, "repetição na mesma conversa devolveu outro recibo")

    def conversa_alheia(alheias: tuple[str, ...]) -> Callable[[ChannelTransport], list[Any]]:
        def executar_caso(impl: ChannelTransport) -> list[Any]:
            saidas: list[Any] = []
            for indice, alheia in enumerate(alheias, start=1):

                def executar(fazer: Callable[[int], Envio], alvo: str = alheia) -> tuple[Any, ...]:
                    e = na_conversa(impl, fazer(1), alvo)
                    return (_tentar(lambda: impl.enviar(e)),)

                saidas.append(com_alternativa(impl, f"caso-alheia-{indice}", executar)[0])
            return saidas

        return executar_caso

    def verificar_conversa_alheia(saidas: list[Any]) -> None:
        codigos = {CODIGO_CONVERSA_INEXISTENTE, CODIGO_CONVERSA_DE_OUTRO_CONTATO}
        for saida in saidas:
            exigir_exercitado(saida)
            _exigir(
                isinstance(saida, RecusadoPeloProvedor) and saida.definitivo,
                f"conversa que não é do contato: esperava recusa definitiva, veio {saida!r}",
            )
            _exigir(saida.codigo in codigos, f"código fora do item 7b: {saida.codigo!r}")
        vistos = {saida.codigo for saida in saidas}
        _exigir(
            vistos == codigos,
            "conversas_alheias precisa ter uma inexistente e uma de outro contato ou inbox, "
            f"com códigos distintos; vieram {sorted(vistos)}",
        )

    def confere_antes_de_enviar(alvo: str, outra: str) -> Callable[[ChannelTransport], Any]:
        def executar_caso(impl: ChannelTransport) -> Any:
            if not impl.descrever().capacidades.confere_antes_de_enviar:
                return None
            if chegar_mensagem is None:
                return ()
            chegar = chegar_mensagem

            def executar(fazer: Callable[[int], Envio]) -> tuple[Any, ...]:
                def enviar(n: int, vista: str) -> Any:
                    e = fazer(1)
                    chave = f"{e.chave_idempotencia}-{n}"
                    novo = {"chave_idempotencia": chave, "ultima_vista": vista}
                    return _tentar(lambda: impl.enviar(e.model_copy(update=novo)))

                vista = chegar(impl, alvo, AutorDaMensagem.CLIENTE)
                nada_mudou = enviar(1, vista)
                chegar(impl, alvo, AutorDaMensagem.AUTOMATICA)
                so_automatica = enviar(2, vista)
                chegar(impl, alvo, AutorDaMensagem.BOT)
                so_bot = enviar(3, vista)
                nova = chegar(impl, alvo, AutorDaMensagem.CLIENTE)
                chegar(impl, alvo, AutorDaMensagem.AUTOMATICA)
                repetido = enviar(1, vista)
                cliente = enviar(4, vista)
                chegar(impl, alvo, AutorDaMensagem.HUMANO)
                chegar(impl, alvo, AutorDaMensagem.AUTOMATICA)
                humano = enviar(5, nova)
                sumiu = enviar(6, chegar(impl, outra, AutorDaMensagem.CLIENTE))
                return nada_mudou, so_automatica, so_bot, repetido, cliente, humano, sumiu

            return com_alternativa(impl, "caso-confere-1", executar)

        return executar_caso

    def verificar_conferencia(resultado: Any) -> None:
        if resultado is None:
            return
        _exigir(
            resultado != (),
            "o canal declara confere_antes_de_enviar e falta o gancho chegar_mensagem: a "
            "conferência não foi exercitada",
        )
        nada_mudou, so_automatica, so_bot, repetido, cliente, humano, sumiu = resultado
        exigir_exercitado(nada_mudou)
        for situacao, saida in (
            ("nada mudou", nada_mudou),
            ("só chegou mensagem automática", so_automatica),
            ("só chegou mensagem do próprio bot", so_bot),
        ):
            _exigir(isinstance(saida, Recibo), f"{situacao}: esperava recibo, veio {saida!r}")
        _exigir(
            repetido == nada_mudou,
            f"chave já concluída não devolveu o mesmo recibo depois da mudança: {repetido!r}",
        )
        for situacao, saida in (
            ("mensagem nova de cliente", cliente),
            ("mensagem nova de humano", humano),
            ("última vista que não está na conversa", sumiu),
        ):
            _exigir(
                isinstance(saida, RecusadoPeloProvedor)
                and saida.definitivo
                and saida.codigo == CODIGO_CONVERSA_MUDOU,
                f"{situacao}: esperava recusa definitiva {CODIGO_CONVERSA_MUDOU}, veio {saida!r}",
            )

    def sem_conferencia(impl: ChannelTransport) -> Any:
        if impl.descrever().capacidades.confere_antes_de_enviar:
            return None
        e = envio(impl, Texto(corpo="Mensagem de teste."), "caso-sem-conferencia-1")
        com_vista = e.model_copy(update={"ultima_vista": "mensagem-0001"})
        return _tentar(lambda: impl.enviar(com_vista))

    def descricao(impl: ChannelTransport) -> tuple[DescricaoDoCanal, DescricaoDoCanal]:
        return impl.descrever(), impl.descrever()

    def verificar_descricao(resultado: tuple[Any, Any]) -> None:
        primeira, segunda = resultado
        _exigir(isinstance(primeira, DescricaoDoCanal), "descrever não devolveu DescricaoDoCanal")
        _exigir(primeira == segunda, "descrever mudou entre chamadas")

    casos = [
        CasoDeContrato("descreve o canal sem efeito", descricao, verificar_descricao),
        CasoDeContrato("envia texto conforme a janela", texto_na_janela, verificar_texto),
        CasoDeContrato("repetição devolve o mesmo recibo", repeticao, verificar_repeticao),
        CasoDeContrato(
            "recusa chave reutilizada com outro envio", chave_reutilizada, verificar_chave
        ),
        CasoDeContrato("recusa escolha acima do limite", escolha_acima, verificar_escolha),
        CasoDeContrato("recusa mídia não declarada", midia_nao_declarada, verificar_midia),
        CasoDeContrato("recusa template não declarado", template_sem_suporte, verificar_midia),
        CasoDeContrato(
            "texto fora da janela segue a política", texto_fora_da_janela, _verificar_fora_da_janela
        ),
        CasoDeContrato("texto proativo segue a política", proativo, _verificar_fora_da_janela),
        CasoDeContrato("recusa destinatário de outro canal", outro_canal, verificar_canal),
    ]

    if conversa is not None and outra_conversa is not None:
        casos.append(
            CasoDeContrato(
                CASO_CHAVE_EM_OUTRA_CONVERSA,
                chave_em_outra_conversa(conversa, outra_conversa),
                verificar_chave_em_outra_conversa,
            )
        )
        casos.append(
            CasoDeContrato(
                CASO_CONFERE_ANTES_DE_ENVIAR,
                confere_antes_de_enviar(conversa, outra_conversa),
                verificar_conferencia,
            )
        )
        casos.append(
            CasoDeContrato(CASO_SEM_CONFERENCIA_DECLARADA, sem_conferencia, verificar_midia)
        )
    if conversas_alheias:
        casos.append(
            CasoDeContrato(
                CASO_CONVERSA_ALHEIA,
                conversa_alheia(conversas_alheias),
                verificar_conversa_alheia,
            )
        )

    if provocar_recusa_transitoria is not None:
        casos.append(
            CasoDeContrato(
                CASO_DEPOIS_DA_RECUSA,
                depois_da_recusa(provocar_recusa_transitoria),
                verificar_depois_da_recusa,
            )
        )
    else:
        warnings.warn(
            "caso de nova tentativa não exercitado: falta provocar_recusa_transitoria; "
            "um conector real precisa passar o gancho",
            CasosDeNovaTentativaNaoExercitados,
            stacklevel=2,
        )
    return casos


def _verificar_fora_da_janela(resultado: tuple[ModoDeEnvio, Any]) -> None:
    modo, saida = resultado
    if modo is ModoDeEnvio.LIVRE:
        _exigir(isinstance(saida, Recibo), f"modo livre e veio {saida!r}")
    else:
        _exigir(isinstance(saida, ForaDaJanela), f"esperava ForaDaJanela, veio {saida!r}")
        _exigir(saida.modo is modo, "ForaDaJanela com modo diferente do declarado")
