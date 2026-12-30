from __future__ import annotations

import inspect
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any

import pytest
from pydantic import BaseModel, ValidationError

from contracts.canal import (
    CODIGO_CONVERSA_DE_OUTRO_CONTATO,
    CODIGO_CONVERSA_INEXISTENTE,
    CanalDivergente,
    CanalRef,
    CapacidadesDoCanal,
    ChannelTransport,
    ChaveDeIdempotenciaReutilizada,
    ConversaNoCanal,
    DeliveryStatus,
    DescricaoDoCanal,
    Envio,
    ForaDaJanela,
    ModoDeEnvio,
    PoliticaDeEnvio,
    Recibo,
    RecusadoPeloProvedor,
    ResultadoDesconhecido,
    Template,
    TipoDeIdentidade,
)
from contracts.examples import canal as exemplos
from contracts.fakes.canal import (
    CASO_BOTOES_ACIMA,
    CASO_BOTOES_NA_CHAVE,
    CASO_CHAVE_EM_OUTRA_CONVERSA,
    CASO_CONVERSA_ALHEIA,
    CASO_DEPOIS_DA_RECUSA,
    CONVERSA_DE_OUTRA_INBOX,
    CONVERSA_DE_OUTRO_CONTATO,
    CONVERSA_FICTICIA,
    CONVERSAS_ALHEIAS,
    INSTANTE_PADRAO,
    OUTRA_CONVERSA_FICTICIA,
    CasoDeContrato,
    TransporteFalso,
    casos_de_contrato,
    descricao_ficticia,
)

AGORA = datetime.fromisoformat(exemplos.INSTANTE_DO_ENVIO)
assert AGORA == INSTANTE_PADRAO


def relogio() -> datetime:
    return AGORA


def verificar(factory: Callable[[], Any], casos: Iterable[CasoDeContrato]) -> None:
    """Mesmo laço de ``verificar_contrato`` do kit X0.3, que ``contracts`` não pode importar."""
    for caso in casos:
        resultado = caso.executar(factory())
        try:
            caso.verificar(resultado)
        except AssertionError as erro:
            raise AssertionError(f"contrato falhou em {caso.nome}: {erro}") from erro


CAPACIDADES = {
    "completas": None,
    "whatsapp": exemplos.CAPACIDADES_WHATSAPP,
    "api_generica": exemplos.CAPACIDADES_API_GENERICA,
    "instagram": exemplos.CAPACIDADES_INSTAGRAM,
    # Canal sem janela que só admite template: os casos de chave usam template.
    "so_template": {
        "identidade": "telefone",
        "templates": True,
        "politica": {"fora_da_janela": "so_template", "envio_proativo": "so_template"},
    },
    "so_template_com_um_botao": {
        "identidade": "telefone",
        "templates": True,
        "max_botoes_de_template": 1,
        "politica": {"fora_da_janela": "so_template", "envio_proativo": "so_template"},
    },
    # Limite declarado sem templates: continua sem template nenhum.
    "botoes_sem_template": {
        "identidade": "telefone",
        "templates": False,
        "max_botoes_de_template": 3,
        "politica": {"fora_da_janela": "livre", "envio_proativo": "livre"},
    },
}

CASOS_DE_CHAVE = {
    "repetição devolve o mesmo recibo",
    "recusa chave reutilizada com outro envio",
    CASO_DEPOIS_DA_RECUSA,
}


def _armar_recusa(impl: TransporteFalso) -> None:
    impl.programar_falha(RecusadoPeloProvedor("429", definitivo=False))


def casos_completos() -> list[CasoDeContrato]:
    return casos_de_contrato(
        relogio=relogio,
        provocar_recusa_transitoria=_armar_recusa,
    )


def _fabrica(payload: dict[str, Any] | None) -> Callable[[], TransporteFalso]:
    capacidades = None if payload is None else CapacidadesDoCanal.model_validate(payload)
    descricao = descricao_ficticia(capacidades=capacidades)
    return lambda: TransporteFalso(descricao=descricao, relogio=relogio)


@pytest.mark.parametrize("nome", list(CAPACIDADES))
def test_fake_passa_nos_casos_de_contrato(nome: str) -> None:
    verificar(_fabrica(CAPACIDADES[nome]), casos_completos())


def test_casos_de_chave_usam_template_quando_o_canal_so_admite_template() -> None:
    fabrica = _fabrica(CAPACIDADES["so_template"])
    for caso in casos_completos():
        if caso.nome in CASOS_DE_CHAVE:
            resultado = caso.executar(fabrica())
            caso.verificar(resultado)
            recibos = [r for r in resultado if isinstance(r, Recibo)]
            assert recibos and all(r.chave_idempotencia.endswith("-t") for r in recibos)


def test_canal_que_nao_envia_reprova_os_casos_de_chave() -> None:
    fabrica = _fabrica(exemplos.CAPACIDADES_SITE)
    reprovados = set()
    for caso in casos_completos():
        try:
            caso.verificar(caso.executar(fabrica()))
        except AssertionError as erro:
            assert "caso de chave não exercitado" in str(erro)
            reprovados.add(caso.nome)
    assert reprovados == CASOS_DE_CHAVE


def test_sem_o_gancho_de_recusa_nao_ha_lista() -> None:
    """O gancho não tem valor padrão: o mypy cobra, e em execução a chamada falha com o nome."""
    with pytest.raises(TypeError, match="provocar_recusa_transitoria"):
        casos_de_contrato(relogio=relogio)  # type: ignore[call-arg]


def test_gancho_de_recusa_nulo_reprova_o_caso_em_vez_de_sumir_com_ele() -> None:
    nulo: Any = None
    casos = casos_de_contrato(relogio=relogio, provocar_recusa_transitoria=nulo)
    with pytest.raises(TypeError):
        verificar(_fabrica(None), [c for c in casos if c.nome == CASO_DEPOIS_DA_RECUSA])


def test_nenhum_caso_repete_depois_de_resultado_desconhecido() -> None:
    """Repetir logo depois do desconhecido contradiz o item c de ``enviar``: quem repete é a
    outbox, depois de leitura ``nao_efetivado`` (testado em ``core/efeitos``)."""
    assert "provocar_resultado_desconhecido" not in inspect.signature(casos_de_contrato).parameters
    assert not [c.nome for c in casos_completos() if "desconhecido" in c.nome]


@dataclass
class TransporteQueIgnoraJanela(TransporteFalso):
    """Implementação quebrada: envia texto fora da janela."""

    def enviar(self, envio: Envio) -> Recibo:
        return super().enviar(envio.model_copy(update={"ultima_entrada_em": self.relogio()}))


@dataclass
class TransporteSemIdempotencia(TransporteFalso):
    """Implementação quebrada: reenvia a cada chamada."""

    def enviar(self, envio: Envio) -> Recibo:
        self._recibos.clear()
        return super().enviar(envio)


@dataclass
class TransporteQueReservaAntes(TransporteFalso):
    """Implementação quebrada: reserva a chave antes do POST e recusa a nova tentativa."""

    _reservadas: set[str] | None = None

    def enviar(self, envio: Envio) -> Recibo:
        reservadas = self._reservadas = self._reservadas or set()
        chave = envio.chave_idempotencia
        if chave in reservadas and chave not in self._recibos:
            raise ChaveDeIdempotenciaReutilizada("chave reservada")
        reservadas.add(chave)
        return super().enviar(envio)


@dataclass
class TransporteQueRepeteARecusa(TransporteFalso):
    """Implementação quebrada: depois da recusa devolve a recusa guardada, sem tentar."""

    _recusas: dict[str, RecusadoPeloProvedor] | None = None

    def enviar(self, envio: Envio) -> Recibo:
        recusas = self._recusas = self._recusas or {}
        if envio.chave_idempotencia in recusas:
            raise recusas[envio.chave_idempotencia]
        try:
            return super().enviar(envio)
        except RecusadoPeloProvedor as erro:
            recusas[envio.chave_idempotencia] = erro
            raise


def _sem_os_botoes(envio: Envio) -> Envio:
    if not isinstance(envio.conteudo, Template):
        return envio
    return envio.model_copy(update={"conteudo": envio.conteudo.model_copy(update={"botoes": ()})})


@dataclass
class TransporteQueDescartaBotoes(TransporteFalso):
    """Implementação quebrada: envia o template sem os botões, em silêncio."""

    def enviar(self, envio: Envio) -> Recibo:
        return super().enviar(_sem_os_botoes(envio))


@dataclass
class TransporteComImpressaoSemBotoes(TransporteFalso):
    """Implementação quebrada: os botões não entram na impressão do envio."""

    def _impressao(self, envio: Envio) -> str:
        return super()._impressao(_sem_os_botoes(envio))


@dataclass
class TransporteComImpressaoSemOrdem(TransporteFalso):
    """Implementação quebrada: a ordem dos botões não entra na impressão do envio."""

    def _impressao(self, envio: Envio) -> str:
        conteudo = envio.conteudo
        if isinstance(conteudo, Template):
            botoes = tuple(sorted(conteudo.botoes, key=lambda b: b.id))
            conteudo = conteudo.model_copy(update={"botoes": botoes})
        return super()._impressao(envio.model_copy(update={"conteudo": conteudo}))


@pytest.mark.parametrize(
    ("quebrado", "caso"),
    [
        (TransporteQueDescartaBotoes, CASO_BOTOES_ACIMA),
        (TransporteComImpressaoSemOrdem, CASO_BOTOES_NA_CHAVE),
        (TransporteComImpressaoSemBotoes, CASO_BOTOES_NA_CHAVE),
        (TransporteQueIgnoraJanela, "texto fora da janela"),
        (TransporteSemIdempotencia, "repetição devolve o mesmo recibo"),
        (TransporteQueReservaAntes, CASO_DEPOIS_DA_RECUSA),
        (TransporteQueRepeteARecusa, CASO_DEPOIS_DA_RECUSA),
    ],
)
def test_casos_reprovam_implementacao_quebrada(
    quebrado: Callable[..., TransporteFalso], caso: str
) -> None:
    casos = casos_completos()
    with pytest.raises(AssertionError, match=caso):
        verificar(lambda: quebrado(relogio=relogio), casos)


def test_fake_guarda_impressao_e_nao_o_envio() -> None:
    fake = TransporteFalso()
    envio = Envio.model_validate(exemplos.ENVIO_TEXTO)
    fake.enviar(envio)
    guardados = repr(fake._recibos)
    assert envio.destinatario.id_no_canal not in guardados
    assert all(isinstance(impressao, str) for impressao, _ in fake._recibos.values())


def test_mesmo_instante_em_outro_fuso_e_o_mesmo_envio() -> None:
    fake = TransporteFalso()
    envio = Envio.model_validate(exemplos.ENVIO_TEXTO)
    assert envio.ultima_entrada_em is not None
    outro_fuso = envio.model_copy(
        update={
            "ultima_entrada_em": envio.ultima_entrada_em.astimezone(timezone(timedelta(hours=-3)))
        }
    )
    assert fake.enviar(envio) == fake.enviar(outro_fuso)


def test_fake_cumpre_o_protocolo() -> None:
    assert isinstance(TransporteFalso(), ChannelTransport)


def test_envio_feliz_e_duplicata() -> None:
    fake = TransporteFalso()
    envio = Envio.model_validate(exemplos.ENVIO_TEXTO)
    recibo = fake.enviar(envio)
    assert recibo.status is DeliveryStatus.ENVIADA
    assert recibo.atualizado_em == AGORA
    assert fake.enviar(envio) == recibo
    assert len(fake.enviadas) == 1
    with pytest.raises(ChaveDeIdempotenciaReutilizada):
        fake.enviar(Envio.model_validate(exemplos.ENVIO_COM_CHAVE_REPETIDA))
    assert len(fake.enviadas) == 1


def test_template_com_botoes_chega_com_os_ids_na_ordem() -> None:
    fake = TransporteFalso()
    fake.enviar(Envio.model_validate(exemplos.ENVIO_TEMPLATE_COM_BOTOES))
    conteudo = fake.enviadas[0].envio.conteudo
    assert isinstance(conteudo, Template)
    assert [b.id for b in conteudo.botoes] == [
        "ref-ficticia-aceitar-0001",
        "ref-ficticia-recusar-0001",
    ]


def test_repeticao_devolve_status_mais_recente() -> None:
    fake = TransporteFalso()
    envio = Envio.model_validate(exemplos.ENVIO_TEXTO)
    recibo = fake.enviar(envio)
    lida = fake.simular_status(recibo.id_externo, DeliveryStatus.LIDA, AGORA + timedelta(1))
    assert fake.enviar(envio) == lida
    atrasado = fake.simular_status(recibo.id_externo, DeliveryStatus.ENTREGUE, AGORA)
    assert atrasado.status is DeliveryStatus.LIDA
    with pytest.raises(KeyError):
        fake.simular_status("ext-inexistente", DeliveryStatus.LIDA, AGORA)


def test_janela_e_capacidade_antes_do_provedor() -> None:
    fake = TransporteFalso()
    fake.programar_falha(RecusadoPeloProvedor("limite", definitivo=False))
    with pytest.raises(ForaDaJanela):
        fake.enviar(Envio.model_validate(exemplos.ENVIO_NO_LIMITE_DA_JANELA))
    assert fake.enviadas == []
    # A falha programada continua esperando o próximo envio que passar das conferências.
    with pytest.raises(RecusadoPeloProvedor) as erro:
        fake.enviar(Envio.model_validate(exemplos.ENVIO_TEMPLATE_FORA_DA_JANELA))
    assert erro.value.definitivo is False
    assert fake.enviadas == []


def test_resultado_desconhecido_nao_registra_chave_e_pode_duplicar() -> None:
    fake = TransporteFalso()
    envio = Envio.model_validate(exemplos.ENVIO_TEXTO)
    fake.programar_falha(ResultadoDesconhecido("tempo esgotado"), saiu_mesmo_assim=True)
    with pytest.raises(ResultadoDesconhecido):
        fake.enviar(envio)
    recibo = fake.enviar(envio)
    assert [m.confirmada for m in fake.enviadas] == [False, True]
    assert fake.enviadas[0].id_externo != recibo.id_externo
    with pytest.raises(ValueError):
        fake.programar_falha(RecusadoPeloProvedor("x", definitivo=True), saiu_mesmo_assim=True)


def test_destinatario_de_outra_conta() -> None:
    fake = TransporteFalso(descricao=descricao_ficticia("conta-bbbbbbbbbbbbbbbbr"))
    with pytest.raises(CanalDivergente):
        fake.enviar(Envio.model_validate(exemplos.ENVIO_TEXTO))


def test_canal_sem_janela_envia_proativo() -> None:
    capacidades = CapacidadesDoCanal(
        identidade=TipoDeIdentidade.ID_ESCOPADO,
        politica=PoliticaDeEnvio(
            fora_da_janela=ModoDeEnvio.LIVRE, envio_proativo=ModoDeEnvio.LIVRE
        ),
    )
    fake = TransporteFalso(descricao=descricao_ficticia(capacidades=capacidades))
    envio = Envio.model_validate(exemplos.ENVIO_TEXTO | {"ultima_entrada_em": None})
    assert fake.enviar(envio).status is DeliveryStatus.ENVIADA


def test_descricao_do_fake_bate_com_o_exemplo() -> None:
    assert descricao_ficticia() == DescricaoDoCanal.model_validate(exemplos.DESCRICAO)


def test_mesma_chave_em_outra_conversa_e_reutilizacao() -> None:
    """ADR-108: a conversa entra na impressão; a repetição é na mesma conversa (item 7)."""
    contato = exemplos.CONTATO["id_no_canal"]
    fake = TransporteFalso(conversas={"4217": contato, "4218": contato})
    envio = Envio.model_validate(exemplos.ENVIO_NA_CONVERSA)
    recibo = fake.enviar(envio)
    assert fake.enviar(envio) == recibo
    outra = exemplos.CONVERSA | {"id": "4218"}
    with pytest.raises(ChaveDeIdempotenciaReutilizada):
        fake.enviar(Envio.model_validate(exemplos.ENVIO_NA_CONVERSA | {"conversa": outra}))
    sem_conversa = {k: v for k, v in exemplos.ENVIO_NA_CONVERSA.items() if k != "conversa"}
    with pytest.raises(ChaveDeIdempotenciaReutilizada):
        fake.enviar(Envio.model_validate(sem_conversa))
    assert len(fake.enviadas) == 1
    assert fake.enviadas[0].envio.conversa == envio.conversa


# ---------------------------------------------------------------------------------------------
# Conversa no envio: impressão, conferência antes do POST e revalidação (revisão do #125)
# ---------------------------------------------------------------------------------------------


def casos_com_conversa() -> list[CasoDeContrato]:
    return casos_de_contrato(
        relogio=relogio,
        provocar_recusa_transitoria=_armar_recusa,
        conversa=CONVERSA_FICTICIA,
        outra_conversa=OUTRA_CONVERSA_FICTICIA,
        conversas_alheias=CONVERSAS_ALHEIAS,
    )


@pytest.mark.parametrize("nome", list(CAPACIDADES))
def test_fake_passa_nos_casos_com_conversa(nome: str) -> None:
    verificar(_fabrica(CAPACIDADES[nome]), casos_com_conversa())


def test_casos_com_conversa_so_entram_com_os_parametros() -> None:
    novos = {CASO_CHAVE_EM_OUTRA_CONVERSA, CASO_CONVERSA_ALHEIA}
    assert novos <= {c.nome for c in casos_com_conversa()}
    assert not novos & {c.nome for c in casos_completos()}


@dataclass
class ImpressaoSemConversa(TransporteFalso):
    """R3 da revisão: a impressão ignora a conversa; a mesma chave em outra conversa passa."""

    def _impressao(self, envio: Envio) -> str:
        return super()._impressao(envio.model_copy(update={"conversa": None}))


@dataclass
class AceitaConversaAlheia(TransporteFalso):
    """R2 da revisão: posta na conversa dada sem conferir contato nem inbox."""

    def _conferir_conversa(self, envio: Envio) -> None:
        return None


@dataclass
class PostaNaConversaAtual(TransporteFalso):
    """Ignora ``envio.conversa`` e posta na conversa mais recente do contato."""

    def enviar(self, envio: Envio) -> Recibo:
        if envio.conversa is not None:
            atual = self.conversa_atual(envio.destinatario.id_no_canal)
            assert atual is not None
            envio = envio.model_copy(
                update={"conversa": envio.conversa.model_copy(update={"id": atual})}
            )
        return super().enviar(envio)


@pytest.mark.parametrize(
    ("quebrado", "caso"),
    [
        (ImpressaoSemConversa, CASO_CHAVE_EM_OUTRA_CONVERSA),
        (AceitaConversaAlheia, CASO_CONVERSA_ALHEIA),
        (PostaNaConversaAtual, CASO_CHAVE_EM_OUTRA_CONVERSA),
    ],
    ids=lambda v: v.__name__ if isinstance(v, type) else v,
)
def test_casos_com_conversa_reprovam_transporte_quebrado(
    quebrado: Callable[..., TransporteFalso], caso: str
) -> None:
    casos = casos_com_conversa()
    with pytest.raises(AssertionError, match=caso):
        verificar(lambda: quebrado(relogio=relogio), casos)
    # sem os parâmetros da conversa, a lista antiga não pega o erro
    if quebrado is not PostaNaConversaAtual:
        verificar(lambda: quebrado(relogio=relogio), casos_completos())


@pytest.mark.parametrize(
    ("alheia", "codigo"),
    [
        (CONVERSA_DE_OUTRO_CONTATO, CODIGO_CONVERSA_DE_OUTRO_CONTATO),
        (CONVERSA_DE_OUTRA_INBOX, CODIGO_CONVERSA_INEXISTENTE),
    ],
)
def test_conversa_de_outro_contato_ou_inbox_e_recusa_definitiva_sem_sair(
    alheia: str, codigo: str
) -> None:
    """N3: inexistente e de outro contato têm códigos distintos, os dois definitivos."""
    fake = TransporteFalso()
    envio = Envio.model_validate(
        exemplos.ENVIO_TEXTO | {"conversa": exemplos.CONVERSA | {"id": alheia}}
    )
    with pytest.raises(RecusadoPeloProvedor) as erro:
        fake.enviar(envio)
    assert erro.value.definitivo
    assert erro.value.codigo == codigo
    assert fake.enviadas == []


def test_envio_revalida_model_copy_e_model_construct() -> None:
    """R2: conversa de outra conta não entra pelo ``model_copy`` nem pelo ``model_construct``."""
    envio = Envio.model_validate(exemplos.ENVIO_NA_CONVERSA)
    alheia = ConversaNoCanal(
        canal=CanalRef(tenant_id="conta-bbbbbbbbbbbbbbbbr", id=envio.destinatario.canal.id),
        id="4217",
    )
    with pytest.raises(ValidationError):
        envio.model_copy(update={"conversa": alheia})
    dados: dict[str, Any] = {nome: getattr(envio, nome) for nome in Envio.model_fields}
    dados["conversa"] = alheia
    with pytest.raises(ValidationError):
        Envio.model_construct(**dados)


def test_transporte_recusa_conversa_de_outro_canal_mesmo_fora_do_contrato() -> None:
    """Defesa do item 7a: envio montado pela implementação crua do ``BaseModel``."""
    fake = TransporteFalso()
    envio = Envio.model_validate(exemplos.ENVIO_TEXTO)
    alheia = ConversaNoCanal(
        canal=CanalRef(tenant_id="conta-aaaaaaaaaaaaaaaag", id="canal-0002"), id="4217"
    )
    construir_cru = BaseModel.model_construct.__func__  # type: ignore[attr-defined]
    dados = {nome: getattr(envio, nome) for nome in Envio.model_fields} | {"conversa": alheia}
    forjado = construir_cru(Envio, **dados)
    with pytest.raises(CanalDivergente):
        fake.enviar(forjado)
    assert fake.enviadas == []


@pytest.mark.parametrize(
    ("argumentos", "faltam"),
    [
        ({}, ["outra_conversa", "conversas_alheias"]),
        ({"outra_conversa": OUTRA_CONVERSA_FICTICIA}, ["conversas_alheias"]),
        ({"conversas_alheias": CONVERSAS_ALHEIAS}, ["outra_conversa"]),
        (
            {"outra_conversa": OUTRA_CONVERSA_FICTICIA, "conversas_alheias": ()},
            ["conversas_alheias"],
        ),
    ],
    ids=["nenhum", "sem_alheias", "sem_outra", "alheias_vazias"],
)
def test_conversa_sem_os_companheiros_falha_fechado(
    argumentos: dict[str, Any], faltam: list[str]
) -> None:
    """N1: com ``conversa``, faltar um argumento levanta ``ValueError`` nomeando o que falta."""
    with pytest.raises(ValueError, match="faltam") as erro:
        casos_de_contrato(
            relogio=relogio,
            provocar_recusa_transitoria=_armar_recusa,
            conversa=CONVERSA_FICTICIA,
            **argumentos,
        )
    for nome in faltam:
        assert nome in str(erro.value)


@dataclass
class UmCodigoSo(TransporteFalso):
    """N3: recusa toda conversa alheia com o mesmo código, sem separar a inexistente."""

    def _conferir_conversa(self, envio: Envio) -> None:
        try:
            super()._conferir_conversa(envio)
        except RecusadoPeloProvedor as erro:
            raise RecusadoPeloProvedor(CODIGO_CONVERSA_DE_OUTRO_CONTATO, definitivo=True) from erro


def test_caso_da_conversa_alheia_exige_os_dois_codigos() -> None:
    with pytest.raises(AssertionError, match=CASO_CONVERSA_ALHEIA):
        verificar(lambda: UmCodigoSo(relogio=relogio), casos_com_conversa())
    so_uma = casos_de_contrato(
        relogio=relogio,
        provocar_recusa_transitoria=_armar_recusa,
        conversa=CONVERSA_FICTICIA,
        outra_conversa=OUTRA_CONVERSA_FICTICIA,
        conversas_alheias=(CONVERSA_DE_OUTRO_CONTATO,),
    )
    with pytest.raises(AssertionError, match="uma inexistente e uma de outro contato"):
        verificar(lambda: TransporteFalso(relogio=relogio), so_uma)


# ---------------------------------------------------------------------------------------------
# Conversa padrão nos casos comuns (#144): transporte que exige ``Envio.conversa`` (Chatwoot)
# ---------------------------------------------------------------------------------------------

PREFIXOS_DOS_CASOS_DE_CONVERSA = ("caso-conversa-", "caso-alheia-")


@dataclass
class ExigeConversa(TransporteFalso):
    """Como o transporte Chatwoot (ADR-108): sem ``Envio.conversa`` recusa definitivo, depois de
    conferir a chave (``enviar`` do fake confere a chave antes de ``_conferir_conversa``)."""

    def _conferir_conversa(self, envio: Envio) -> None:
        if envio.conversa is None:
            raise RecusadoPeloProvedor(CODIGO_CONVERSA_INEXISTENTE, definitivo=True)
        super()._conferir_conversa(envio)


@dataclass
class EspiaConversa(TransporteFalso):
    """Registra a chave e a conversa de cada ``Envio`` que chega a ``enviar``."""

    registro: list[tuple[str, ConversaNoCanal | None]] | None = None

    def enviar(self, envio: Envio) -> Recibo:
        assert self.registro is not None
        self.registro.append((envio.chave_idempotencia, envio.conversa))
        return super().enviar(envio)


def _espiar(
    payload: dict[str, Any] | None, casos: list[CasoDeContrato]
) -> tuple[DescricaoDoCanal, list[tuple[str, ConversaNoCanal | None]]]:
    capacidades = None if payload is None else CapacidadesDoCanal.model_validate(payload)
    descricao = descricao_ficticia(capacidades=capacidades)
    registro: list[tuple[str, ConversaNoCanal | None]] = []
    verificar(lambda: EspiaConversa(descricao=descricao, relogio=relogio, registro=registro), casos)
    return descricao, registro


@pytest.mark.parametrize("nome", list(CAPACIDADES))
def test_transporte_que_exige_conversa_passa_na_lista_completa(nome: str) -> None:
    casos = casos_com_conversa()
    assert {CASO_CHAVE_EM_OUTRA_CONVERSA, CASO_CONVERSA_ALHEIA} <= {c.nome for c in casos}
    capacidades = (
        None if CAPACIDADES[nome] is None else CapacidadesDoCanal.model_validate(CAPACIDADES[nome])
    )
    descricao = descricao_ficticia(capacidades=capacidades)
    verificar(lambda: ExigeConversa(descricao=descricao, relogio=relogio), casos)


def test_sem_conversa_o_transporte_que_exige_reprova_no_primeiro_caso_comum() -> None:
    """Contraprova: sem ``conversa`` nenhum envio dos casos comuns leva conversa (como antes)."""
    with pytest.raises(AssertionError, match="envia texto conforme a janela") as erro:
        verificar(lambda: ExigeConversa(relogio=relogio), casos_completos())
    assert CODIGO_CONVERSA_INEXISTENTE in str(erro.value)


@pytest.mark.parametrize("nome", list(CAPACIDADES))
def test_com_conversa_todo_envio_dos_casos_comuns_leva_a_conversa(nome: str) -> None:
    descricao, registro = _espiar(CAPACIDADES[nome], casos_com_conversa())
    padrao = ConversaNoCanal(canal=descricao.canal, id=CONVERSA_FICTICIA)
    comuns = [(c, v) for c, v in registro if not c.startswith(PREFIXOS_DOS_CASOS_DE_CONVERSA)]
    assert {c for c, _ in comuns} >= {"caso-texto-1", "caso-proativo-1", "caso-canal-1"}
    assert [c for c, v in comuns if c != "caso-canal-1" and v != padrao] == []
    # Destinatário de outro canal: ``Envio`` exige a conversa no canal dele, com o mesmo id.
    alheio = CanalRef(tenant_id=descricao.canal.tenant_id, id=f"{descricao.canal.id}-outro")
    assert dict(comuns)["caso-canal-1"] == ConversaNoCanal(canal=alheio, id=CONVERSA_FICTICIA)
    # Os casos de conversa trazem a conversa própria; o "sem" vai sem conversa de propósito.
    da_chave = {None if v is None else v.id for c, v in registro if c.startswith("caso-conversa-")}
    assert da_chave == {CONVERSA_FICTICIA, OUTRA_CONVERSA_FICTICIA, None}
    alheias = {None if v is None else v.id for c, v in registro if c.startswith("caso-alheia-")}
    assert alheias == set(CONVERSAS_ALHEIAS)


@pytest.mark.parametrize("nome", list(CAPACIDADES))
def test_sem_conversa_nenhum_envio_dos_casos_comuns_leva_conversa(nome: str) -> None:
    _, registro = _espiar(CAPACIDADES[nome], casos_completos())
    assert registro
    assert [c for c, v in registro if v is not None] == []
