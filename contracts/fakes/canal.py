"""Fake do ``ChannelTransport`` v1 e casos de contrato compartilhados. Contrato: canal v1.

``TransporteFalso`` cumpre o contrato em memória, inclusive os erros: confere canal, chave de
idempotência, capacidades e política de envio, nesta ordem, e só então "envia". Falhas do provedor
são programadas com ``programar_falha``; avisos de status, com ``simular_status``.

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
    CanalDivergente,
    CanalRef,
    CapacidadesDoCanal,
    ChannelTransport,
    ChaveDeIdempotenciaReutilizada,
    ConteudoNaoSuportado,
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
from contracts.midia import MidiaRef, TipoDeMidia

_ESPACO_DOS_IDS = uuid.UUID("5d2c8f0a-7b1e-4c3d-9a6f-2e4b6c8d0f1a")
INSTANTE_PADRAO = datetime(2027, 1, 4, 12, 0, tzinfo=UTC)


def capacidades_completas() -> CapacidadesDoCanal:
    """Canal fictício com tudo verificado: 3 botões, lista de 10, janela de 24 h, só template
    fora dela e no envio proativo, as quatro mídias e todos os status."""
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
    """

    descricao: DescricaoDoCanal = field(default_factory=descricao_ficticia)
    relogio: Callable[[], datetime] = lambda: INSTANTE_PADRAO
    enviadas: list[MensagemEnviada] = field(default_factory=list)
    _recibos: dict[str, tuple[str, Recibo]] = field(default_factory=dict)
    _segredo: bytes = field(default_factory=lambda: secrets.token_bytes(32), repr=False)
    _por_id_externo: dict[str, str] = field(default_factory=dict)
    _falhas: list[_FalhaProgramada] = field(default_factory=list)

    def descrever(self) -> DescricaoDoCanal:
        return self.descricao

    def enviar(self, envio: Envio) -> Recibo:
        if envio.destinatario.canal != self.descricao.canal:
            raise CanalDivergente("destinatário de outro canal ou conta")
        anterior = self._recibos.get(envio.chave_idempotencia)
        if anterior is not None:
            impressao_anterior, recibo = anterior
            if not hmac.compare_digest(impressao_anterior, self._impressao(envio)):
                raise ChaveDeIdempotenciaReutilizada("chave já usada com outro envio")
            return recibo
        agora = self.relogio()
        self.descricao.capacidades.conferir_envio(envio, agora)
        id_externo = self._novo_id_externo()
        if self._falhas:
            falha = self._falhas.pop(0)
            if falha.saiu_mesmo_assim:
                self.enviadas.append(MensagemEnviada(envio, id_externo, confirmada=False))
            raise falha.erro
        recibo = Recibo(
            chave_idempotencia=envio.chave_idempotencia,
            canal=self.descricao.canal,
            id_externo=id_externo,
            status=DeliveryStatus.ENVIADA,
            atualizado_em=agora.astimezone(UTC),
        )
        self.enviadas.append(MensagemEnviada(envio, id_externo, confirmada=True))
        self._recibos[envio.chave_idempotencia] = (self._impressao(envio), recibo)
        self._por_id_externo[id_externo] = envio.chave_idempotencia
        return recibo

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

CASO_DEPOIS_DO_DESCONHECIDO = "repete o envio depois de resultado desconhecido"
CASO_DEPOIS_DA_RECUSA = "repete o envio depois de recusa transitória"


class CasosDeNovaTentativaNaoExercitados(UserWarning):
    """``casos_de_contrato`` sem os ganchos de nova tentativa: os dois casos não rodaram."""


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
    provocar_resultado_desconhecido: Callable[[Any], None] | None = None,
    provocar_recusa_transitoria: Callable[[Any], None] | None = None,
) -> list[CasoDeContrato]:
    """Verificações do ``ChannelTransport`` v1 que valem para qualquer implementação.

    ``id_no_canal`` é o contato fictício que a implementação aceita (no conector real, o do
    cassete). ``relogio`` precisa andar junto com o da implementação; o padrão é o relógio real,
    e o fake usado com ele deve receber o mesmo relógio. Os casos se adaptam às capacidades que
    a implementação declara: o que ela não declara precisa ser recusado.

    Os casos de chave (repetição, reutilização e nova tentativa) valem dentro de uma instância,
    ou seja, de um processo: rodam as chamadas na mesma ``impl``. Nenhum caso exige lembrar a
    chave depois de reiniciar, porque o contrato não pede estado durável de chaves no transporte.
    Eles enviam texto; se o canal recusar com ``ForaDaJanela`` no modo ``so_template`` e declarar
    templates, enviam template com outra chave. Canal que não admite nem um nem outro reprova
    com "caso de chave não exercitado", em vez de passar sem testar.

    Ganchos de nova tentativa, que armam a implementação para que a próxima tentativa que passar
    das conferências falhe sem a mensagem sair (no conector, o cassete correspondente):

    - ``provocar_resultado_desconhecido``: falha com ``ResultadoDesconhecido`` (tempo esgotado) e
      acrescenta o caso "repete o envio depois de resultado desconhecido".
    - ``provocar_recusa_transitoria``: falha com ``RecusadoPeloProvedor(definitivo=False)`` (429
      ou 503 de admissão) e acrescenta o caso "repete o envio depois de recusa transitória".

    Os dois casos reprovam quem reserva a chave antes do POST ou devolve a falha sem tentar: a
    mesma chave com o mesmo envio é tentada de novo e devolve recibo, e só então a chave fica
    memorizada. Os ganchos são obrigatórios para conector real; sem eles, a função emite o aviso
    ``CasosDeNovaTentativaNaoExercitados``. Numa versão seguinte, depois que o kit
    ``connectors/_testing`` os passar, viram parâmetros obrigatórios.
    """

    def para(impl: ChannelTransport) -> IdentidadeNoCanal:
        return IdentidadeNoCanal(canal=impl.descrever().canal, id_no_canal=id_no_canal)

    def recente() -> datetime:
        return relogio() - timedelta(minutes=1)

    def envio(
        impl: ChannelTransport, conteudo: Any, chave: str, ultima: datetime | None = None
    ) -> Envio:
        """Envio ao contato; sem ``ultima``, o contato escreveu há um minuto."""
        return Envio(
            destinatario=para(impl),
            conteudo=conteudo,
            chave_idempotencia=chave,
            ultima_entrada_em=ultima or recente(),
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

    def nova_tentativa(
        armar: Callable[[Any], None], chave: str
    ) -> Callable[[ChannelTransport], tuple[Any, ...]]:
        def executar_caso(impl: ChannelTransport) -> tuple[Any, ...]:
            armar(impl)  # uma vez só: a falha armada espera a primeira tentativa que sair

            def executar(fazer: Callable[[int], Envio]) -> tuple[Any, ...]:
                e = fazer(1)
                return (
                    _tentar(lambda: impl.enviar(e)),
                    _tentar(lambda: impl.enviar(e)),
                    _tentar(lambda: impl.enviar(e)),
                )

            return com_alternativa(impl, chave, executar)

        return executar_caso

    def verificar_nova_tentativa(
        falha_esperada: type[ErroDeCanal],
    ) -> Callable[[tuple[Any, ...]], None]:
        def verificar(resultado: tuple[Any, ...]) -> None:
            primeiro, segundo, terceiro = resultado
            exigir_exercitado(primeiro)
            _exigir(
                isinstance(primeiro, falha_esperada),
                f"esperava {falha_esperada.__name__}, veio {primeiro!r}",
            )
            if isinstance(primeiro, RecusadoPeloProvedor):
                _exigir(not primeiro.definitivo, "recusa armada como transitória veio definitiva")
            _exigir(
                isinstance(segundo, Recibo),
                f"mesma chave e mesmo envio depois da falha não foi tentado: {segundo!r}",
            )
            _exigir(terceiro == segundo, "depois do sucesso a chave não ficou memorizada")

        return verificar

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
        )
        return impl.descrever().capacidades.politica.modo(None, relogio()), _tentar(
            lambda: impl.enviar(e)
        )

    def outro_canal(impl: ChannelTransport) -> Any:
        canal = impl.descrever().canal
        alheio = CanalRef(tenant_id=canal.tenant_id, id=f"{canal.id}-outro")
        e = Envio(
            destinatario=IdentidadeNoCanal(canal=alheio, id_no_canal=id_no_canal),
            conteudo=Texto(corpo="Canal errado."),
            chave_idempotencia="caso-canal-1",
            ultima_entrada_em=recente(),
        )
        return _tentar(lambda: impl.enviar(e))

    def verificar_canal(saida: Any) -> None:
        _exigir(isinstance(saida, CanalDivergente), f"esperava CanalDivergente, veio {saida!r}")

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

    if provocar_resultado_desconhecido is not None:
        casos.append(
            CasoDeContrato(
                CASO_DEPOIS_DO_DESCONHECIDO,
                nova_tentativa(provocar_resultado_desconhecido, "caso-desconhecido-1"),
                verificar_nova_tentativa(ResultadoDesconhecido),
            )
        )
    if provocar_recusa_transitoria is not None:
        casos.append(
            CasoDeContrato(
                CASO_DEPOIS_DA_RECUSA,
                nova_tentativa(provocar_recusa_transitoria, "caso-recusa-1"),
                verificar_nova_tentativa(RecusadoPeloProvedor),
            )
        )
    faltando = [
        nome
        for nome, gancho in (
            ("provocar_resultado_desconhecido", provocar_resultado_desconhecido),
            ("provocar_recusa_transitoria", provocar_recusa_transitoria),
        )
        if gancho is None
    ]
    if faltando:
        warnings.warn(
            "casos de nova tentativa não exercitados: falta "
            + " e ".join(faltando)
            + "; um conector real precisa passar os dois ganchos",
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
