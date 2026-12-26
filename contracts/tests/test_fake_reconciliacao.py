"""Fake da reconciliação de envio v1 e casos de contrato compartilhados."""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from typing import Any

import pytest
from pydantic import ValidationError

from contracts.canal import (
    CanalDivergente,
    CanalRef,
    ChannelTransport,
    ChaveDeIdempotenciaReutilizada,
    ConversaNoCanal,
    DeliveryStatus,
    Envio,
    ErroDeCanal,
    IdentidadeNoCanal,
    Recibo,
    ResultadoDesconhecido,
    Texto,
)
from contracts.fakes.canal import (
    CONVERSA_DE_OUTRA_INBOX,
    INSTANTE_PADRAO,
    CasoDeContrato,
)
from contracts.fakes.reconciliacao import (
    CASO_REENVIO_DEPOIS_DE_NAO_EFETIVADO,
    TransporteReconciliavelFalso,
    _casos_de_contrato,
    casos_de_contrato,
    consulta_ficticia,
)
from contracts.reconciliacao import (
    ConsultaDeReconciliacao,
    ReconciliadorDeEnvio,
    ResultadoDaReconciliacao,
    SituacaoDoEnvio,
)

CONTATO = "contato-ficticio-0001"


def verificar(factory: Callable[[], Any], casos: Iterable[CasoDeContrato]) -> None:
    """Mesmo laço de ``verificar_contrato`` do kit X0.3, que ``contracts`` não pode importar."""
    for caso in casos:
        resultado = caso.executar(factory())
        try:
            caso.verificar(resultado)
        except AssertionError as erro:
            raise AssertionError(f"contrato falhou em {caso.nome}: {erro}") from erro


def _armar(impl: Any) -> None:
    impl.programar_falha_de_leitura(TimeoutError("tempo esgotado lendo o provedor"))


def _esgotar(impl: Any) -> None:
    """Tempo esgotado no envio sem a mensagem sair (no conector, o cassete com timeout)."""
    impl.programar_falha(ResultadoDesconhecido("tempo esgotado"))


def _casos(esgotar: Callable[[Any], None] | None = _esgotar) -> list[CasoDeContrato]:
    return casos_de_contrato(
        CONTATO,
        lambda: INSTANTE_PADRAO,
        provocar_falha_de_leitura=_armar,
        provocar_tempo_esgotado=esgotar,
    )


def _sem_o_caso_de_reenvio(casos: Iterable[CasoDeContrato]) -> list[CasoDeContrato]:
    return [c for c in casos if c.nome != CASO_REENVIO_DEPOIS_DE_NAO_EFETIVADO]


def _envio(impl: TransporteReconciliavelFalso, chave: str) -> Envio:
    return Envio(
        destinatario=IdentidadeNoCanal(canal=impl.descrever().canal, id_no_canal=CONTATO),
        conteudo=Texto(corpo="Mensagem de teste."),
        chave_idempotencia=chave,
        ultima_entrada_em=INSTANTE_PADRAO,
    )


def _consulta(impl: TransporteReconciliavelFalso, chave: str, **campos: Any) -> Any:
    return consulta_ficticia(impl.descrever().canal, chave, **campos)


def test_fake_cumpre_as_duas_portas() -> None:
    fake = TransporteReconciliavelFalso()
    assert isinstance(fake, ReconciliadorDeEnvio)
    assert isinstance(fake, ChannelTransport)


def test_fake_passa_nos_casos_de_contrato() -> None:
    verificar(lambda: TransporteReconciliavelFalso(leitura_confiavel=True), _casos())


def test_fake_sem_leitura_confiavel_passa_sem_o_gancho_de_tempo_esgotado() -> None:
    """Quem nunca responde ``nao_efetivado`` nunca autoriza reenvio (como o Chatwoot)."""
    verificar(TransporteReconciliavelFalso, _casos(esgotar=None))


def test_casos_cobrem_as_regras_do_contrato() -> None:
    nomes = {caso.nome for caso in _casos()}
    assert {
        "chave nunca enviada não é efetivada",
        "envio com recibo nunca é não efetivado",
        "leitura é estável e sem efeito",
        "recusa consulta de outro canal ou conta",
        "consulta sem dado pessoal",
        "falha de leitura vira indeterminado",
        CASO_REENVIO_DEPOIS_DE_NAO_EFETIVADO,
    } == nomes
    assert nomes - {c.nome for c in _casos(esgotar=None)} == {CASO_REENVIO_DEPOIS_DE_NAO_EFETIVADO}


def test_sem_o_gancho_de_falha_de_leitura_nao_ha_lista() -> None:
    """O gancho não tem valor padrão: o mypy cobra, e em execução a chamada falha com o nome."""
    with pytest.raises(TypeError, match="provocar_falha_de_leitura"):
        casos_de_contrato(provocar_tempo_esgotado=_esgotar)  # type: ignore[call-arg]


def test_gancho_de_leitura_nulo_reprova_o_caso_em_vez_de_sumir_com_ele() -> None:
    nulo: Any = None
    casos = casos_de_contrato(CONTATO, lambda: INSTANTE_PADRAO, provocar_falha_de_leitura=nulo)
    with pytest.raises(TypeError):
        verificar(TransporteReconciliavelFalso, casos)


# ---------------------------------------------------------------------------------------------
# Reenvio depois de leitura não efetivada (issue #121)
# ---------------------------------------------------------------------------------------------


@dataclass
class _NegaSoComHistorico(TransporteReconciliavelFalso):
    """Só responde ``nao_efetivado`` quando o provedor já mostra alguma mensagem."""

    def _ler(self, consulta: ConsultaDeReconciliacao) -> ResultadoDaReconciliacao:
        if not self.enviadas:
            return ResultadoDaReconciliacao.indeterminado()
        return super()._ler(consulta)


@pytest.mark.parametrize(
    "responde_nao_efetivado", [TransporteReconciliavelFalso, _NegaSoComHistorico]
)
def test_quem_responde_nao_efetivado_sem_o_gancho_reprova(
    responde_nao_efetivado: type[TransporteReconciliavelFalso],
) -> None:
    with pytest.raises(AssertionError, match="passe provocar_tempo_esgotado"):
        verificar(lambda: responde_nao_efetivado(leitura_confiavel=True), _casos(esgotar=None))
    verificar(
        lambda: responde_nao_efetivado(leitura_confiavel=True), _sem_o_caso_de_reenvio(_casos())
    )


@dataclass
class _NegaNaLeitura(TransporteReconciliavelFalso):
    """Leitura não confiável que responde ``nao_efetivado`` só nas leituras de número ``quais``."""

    quais: range = range(0)
    lidas: int = 0

    def reconciliar(self, consulta: ConsultaDeReconciliacao) -> ResultadoDaReconciliacao:
        resultado = super().reconciliar(consulta)
        self.lidas += 1
        return ResultadoDaReconciliacao.nao_efetivado() if self.lidas in self.quais else resultado


@pytest.mark.parametrize("esgotar", [_esgotar, None], ids=["com_gancho", "sem_gancho"])
def test_negar_nas_releituras_depois_do_recibo_reprova(
    esgotar: Callable[[Any], None] | None,
) -> None:
    """As três leituras depois do envio são iguais entre si, mas negam o recibo."""
    (caso,) = [c for c in _casos(esgotar) if c.nome == "leitura é estável e sem efeito"]
    resultado = caso.executar(_NegaNaLeitura(quais=range(4, 7)))
    with pytest.raises(AssertionError, match="releitura depois do recibo"):
        caso.verificar(resultado)


def _caso_de_reenvio(casos: Iterable[CasoDeContrato]) -> CasoDeContrato:
    (caso,) = [c for c in casos if c.nome == CASO_REENVIO_DEPOIS_DE_NAO_EFETIVADO]
    return caso


@dataclass
class _RegistraChamadas(TransporteReconciliavelFalso):
    chamadas: list[str] = field(default_factory=list)

    def enviar(self, envio: Envio) -> Recibo:
        try:
            recibo = super().enviar(envio)
        except ErroDeCanal as erro:
            self.chamadas.append(f"enviar:{type(erro).__name__}")
            raise
        self.chamadas.append("enviar:recibo")
        return recibo

    def reconciliar(self, consulta: ConsultaDeReconciliacao) -> ResultadoDaReconciliacao:
        resultado = super().reconciliar(consulta)
        self.chamadas.append(f"reconciliar:{resultado.situacao.value}")
        return resultado


def test_caso_de_reenvio_le_antes_de_repetir_e_sai_uma_vez() -> None:
    """Item c de ``enviar``: depois do desconhecido, a leitura vem antes de qualquer repetição."""
    impl = _RegistraChamadas(leitura_confiavel=True)
    caso = _caso_de_reenvio(_casos())
    caso.verificar(caso.executar(impl))
    assert impl.chamadas[:3] == [
        "enviar:ResultadoDesconhecido",
        "reconciliar:nao_efetivado",
        "enviar:recibo",
    ]
    assert len(impl.enviadas) == 1


def test_caso_de_reenvio_nao_repete_sem_nao_efetivado() -> None:
    """Leitura ``indeterminado``: o caso reprova sem chamar ``enviar`` de novo (nada de retry
    cego, nem dentro do kit)."""
    impl = _RegistraChamadas()
    caso = _caso_de_reenvio(_casos())
    resultado = caso.executar(impl)
    assert impl.chamadas == ["enviar:ResultadoDesconhecido", "reconciliar:indeterminado"]
    with pytest.raises(AssertionError, match="caso de reenvio não exercitado"):
        caso.verificar(resultado)


def test_gancho_que_deixa_a_mensagem_sair_reprova_sem_reenviar() -> None:
    def sai_mesmo_assim(impl: Any) -> None:
        impl.programar_falha(ResultadoDesconhecido("tempo esgotado"), saiu_mesmo_assim=True)

    impl = _RegistraChamadas(leitura_confiavel=True)
    caso = _caso_de_reenvio(_casos(esgotar=sai_mesmo_assim))
    resultado = caso.executar(impl)
    assert len(impl.enviadas) == 1
    with pytest.raises(AssertionError, match="efetivado"):
        caso.verificar(resultado)


@dataclass
class _TravaAChaveDepoisDoDesconhecido(TransporteReconciliavelFalso):
    """Guarda a chave depois de ``ResultadoDesconhecido`` e recusa o reenvio legítimo."""

    _travadas: set[str] = field(default_factory=set)

    def enviar(self, envio: Envio) -> Recibo:
        if envio.chave_idempotencia in self._travadas:
            raise ChaveDeIdempotenciaReutilizada("chave já tentada")
        try:
            return super().enviar(envio)
        except ResultadoDesconhecido:
            self._travadas.add(envio.chave_idempotencia)
            raise


@dataclass
class _RepeteODesconhecidoGuardado(TransporteReconciliavelFalso):
    """Devolve o desconhecido guardado sem tentar de novo."""

    _guardados: dict[str, ResultadoDesconhecido] = field(default_factory=dict)

    def enviar(self, envio: Envio) -> Recibo:
        guardado = self._guardados.get(envio.chave_idempotencia)
        if guardado is not None:
            raise guardado
        try:
            return super().enviar(envio)
        except ResultadoDesconhecido as erro:
            self._guardados[envio.chave_idempotencia] = erro
            raise


@dataclass
class _ReciboSemEnviar(TransporteReconciliavelFalso):
    """Depois do desconhecido, inventa um recibo para a chave sem a mensagem sair."""

    _desconhecidas: set[str] = field(default_factory=set)

    def enviar(self, envio: Envio) -> Recibo:
        chave = envio.chave_idempotencia
        if chave in self._desconhecidas and chave not in self._recibos:
            recibo = Recibo(
                chave_idempotencia=chave,
                canal=self.descricao.canal,
                id_externo="ext-inventado-0001",
                status=DeliveryStatus.ENVIADA,
                atualizado_em=self.relogio(),
            )
            self._recibos[chave] = (self._impressao(envio), recibo)
            return recibo
        try:
            return super().enviar(envio)
        except ResultadoDesconhecido:
            self._desconhecidas.add(chave)
            raise


@dataclass
class _DuplicaNoReenvio(TransporteReconciliavelFalso):
    """R1 (A): o reenvio depois do desconhecido devolve recibo, mas faz um segundo POST."""

    _desconhecidas: set[str] = field(default_factory=set)

    def enviar(self, envio: Envio) -> Recibo:
        chave = envio.chave_idempotencia
        reenvio = chave in self._desconhecidas and chave not in self._recibos
        try:
            recibo = super().enviar(envio)
        except ResultadoDesconhecido:
            self._desconhecidas.add(chave)
            raise
        if reenvio:
            self.duplicar(envio)
        return recibo


@dataclass
class _PostaDeNovoNaRepeticao(TransporteReconciliavelFalso):
    """R1 (B): a repetição depois do recibo posta de novo, mas devolve o recibo guardado."""

    def enviar(self, envio: Envio) -> Recibo:
        if envio.chave_idempotencia in self._recibos:
            self.duplicar(envio)
        return super().enviar(envio)


@dataclass
class _SaiEMenteNaPrimeiraLeitura(TransporteReconciliavelFalso):
    """R1 (H): o tempo esgotado deixa a mensagem sair e a primeira leitura mente
    ``nao_efetivado``; o reenvio duplica."""

    _mentiu: bool = False

    def programar_falha(self, erro: ErroDeCanal, *, saiu_mesmo_assim: bool = False) -> None:
        super().programar_falha(erro, saiu_mesmo_assim=isinstance(erro, ResultadoDesconhecido))

    def reconciliar(self, consulta: ConsultaDeReconciliacao) -> ResultadoDaReconciliacao:
        resultado = super().reconciliar(consulta)
        if not self._mentiu and consulta.chave_idempotencia == "recon-reenvio":
            self._mentiu = True
            return ResultadoDaReconciliacao.nao_efetivado()
        return resultado


@dataclass
class _NaoEfetivadoForjado(_RegistraChamadas):
    """R2: a leitura devolve um resultado forjado (``nao_efetivado`` com ``id_externo``), que
    não passa na revalidação do modelo."""

    def reconciliar(self, consulta: ConsultaDeReconciliacao) -> ResultadoDaReconciliacao:
        forjado = ResultadoDaReconciliacao.efetivado("ext-forjado-0001")
        object.__setattr__(forjado, "situacao", SituacaoDoEnvio.NAO_EFETIVADO)
        self.chamadas.append("reconciliar:forjado")
        return forjado


def test_caso_de_reenvio_nao_repete_com_resultado_forjado() -> None:
    impl = _NaoEfetivadoForjado(leitura_confiavel=True)
    caso = _caso_de_reenvio(_casos())
    resultado = caso.executar(impl)
    assert impl.chamadas == ["enviar:ResultadoDesconhecido", "reconciliar:forjado"]
    assert len(impl.enviadas) == 0
    with pytest.raises(AssertionError):
        caso.verificar(resultado)


@dataclass
class _ErroDeBibliotecaNoReenvio(TransporteReconciliavelFalso):
    """R3: o reenvio vaza uma exceção que não é ``ErroDeCanal``."""

    _desconhecidas: set[str] = field(default_factory=set)

    def enviar(self, envio: Envio) -> Recibo:
        if envio.chave_idempotencia in self._desconhecidas:
            raise RuntimeError("erro sintético da biblioteca HTTP")
        try:
            return super().enviar(envio)
        except ResultadoDesconhecido:
            self._desconhecidas.add(envio.chave_idempotencia)
            raise


def test_excecao_fora_do_contrato_no_reenvio_tem_mensagem_propria() -> None:
    caso = _caso_de_reenvio(_casos())
    resultado = caso.executar(_ErroDeBibliotecaNoReenvio(leitura_confiavel=True))
    with pytest.raises(AssertionError, match="fora do contrato: RuntimeError") as erro:
        caso.verificar(resultado)
    assert "chave presa" not in str(erro.value)


@pytest.mark.parametrize(
    "errada",
    [
        _TravaAChaveDepoisDoDesconhecido,
        _RepeteODesconhecidoGuardado,
        _ReciboSemEnviar,
        _DuplicaNoReenvio,
        _PostaDeNovoNaRepeticao,
        _SaiEMenteNaPrimeiraLeitura,
    ],
    ids=lambda v: v.__name__,
)
def test_reenvio_recusado_so_e_pego_com_o_gancho(
    errada: type[TransporteReconciliavelFalso],
) -> None:
    """Por que quem responde ``nao_efetivado`` é obrigado a passar o gancho: os outros casos não
    pegam a chave presa ao desconhecido nem a duplicata no reenvio."""
    verificar(lambda: errada(leitura_confiavel=True), _sem_o_caso_de_reenvio(_casos()))
    with pytest.raises(
        AssertionError, match=f"contrato falhou em {CASO_REENVIO_DEPOIS_DE_NAO_EFETIVADO}"
    ):
        verificar(lambda: errada(leitura_confiavel=True), _casos())


# ---------------------------------------------------------------------------------------------
# Comportamento do fake
# ---------------------------------------------------------------------------------------------


def test_indeterminado_por_padrao_mesmo_com_envio() -> None:
    fake = TransporteReconciliavelFalso()
    fake.enviar(_envio(fake, "chave-0001"))
    assert (
        fake.reconciliar(_consulta(fake, "chave-0001")) == ResultadoDaReconciliacao.indeterminado()
    )
    assert (
        fake.reconciliar(_consulta(fake, "chave-0002")) == ResultadoDaReconciliacao.indeterminado()
    )


def test_timeout_que_saiu_e_efetivado_e_nao_reenvia() -> None:
    fake = TransporteReconciliavelFalso(leitura_confiavel=True)
    fake.programar_falha(ResultadoDesconhecido("tempo esgotado"), saiu_mesmo_assim=True)
    with pytest.raises(ResultadoDesconhecido):
        fake.enviar(_envio(fake, "chave-0001"))
    lida = fake.reconciliar(_consulta(fake, "chave-0001"))
    assert lida.situacao is SituacaoDoEnvio.EFETIVADO
    assert lida.id_externo == fake.enviadas[0].id_externo
    assert len(fake.enviadas) == 1


def test_timeout_que_nao_saiu_e_nao_efetivado_e_reenvio_sai_uma_vez() -> None:
    fake = TransporteReconciliavelFalso(leitura_confiavel=True)
    fake.programar_falha(ResultadoDesconhecido("tempo esgotado"))
    with pytest.raises(ResultadoDesconhecido):
        fake.enviar(_envio(fake, "chave-0001"))
    assert (
        fake.reconciliar(_consulta(fake, "chave-0001")) == ResultadoDaReconciliacao.nao_efetivado()
    )
    recibo = fake.enviar(_envio(fake, "chave-0001"))
    assert len(fake.enviadas) == 1
    assert fake.reconciliar(_consulta(fake, "chave-0001")) == ResultadoDaReconciliacao.efetivado(
        recibo.id_externo
    )


@pytest.mark.parametrize(
    "erro",
    [TimeoutError("x"), ConnectionError("x"), ValueError("resposta ilegível"), RuntimeError("500")],
    ids=lambda e: type(e).__name__,
)
def test_erro_de_leitura_vira_indeterminado(erro: Exception) -> None:
    fake = TransporteReconciliavelFalso(leitura_confiavel=True)
    fake.enviar(_envio(fake, "chave-0001"))
    fake.programar_falha_de_leitura(erro)
    assert (
        fake.reconciliar(_consulta(fake, "chave-0001")) == ResultadoDaReconciliacao.indeterminado()
    )
    # a falha vale só para a próxima leitura
    assert fake.reconciliar(_consulta(fake, "chave-0001")).situacao is SituacaoDoEnvio.EFETIVADO


def test_id_externo_que_nao_bate_e_indeterminado() -> None:
    fake = TransporteReconciliavelFalso(leitura_confiavel=True)
    recibo = fake.enviar(_envio(fake, "chave-0001"))
    bate = _consulta(fake, "chave-0001", id_externo=recibo.id_externo)
    assert fake.reconciliar(bate) == ResultadoDaReconciliacao.efetivado(recibo.id_externo)
    nao_bate = _consulta(fake, "chave-0001", id_externo="mensagem-de-outra")
    assert fake.reconciliar(nao_bate) == ResultadoDaReconciliacao.indeterminado()
    sem_envio = _consulta(fake, "chave-0002", id_externo=recibo.id_externo)
    assert fake.reconciliar(sem_envio) == ResultadoDaReconciliacao.indeterminado()


def test_leitura_nao_muda_nada() -> None:
    fake = TransporteReconciliavelFalso(leitura_confiavel=True)
    fake.programar_falha(ResultadoDesconhecido("tempo esgotado"), saiu_mesmo_assim=True)
    with pytest.raises(ResultadoDesconhecido):
        fake.enviar(_envio(fake, "chave-0001"))
    fake.enviar(_envio(fake, "chave-0002"))
    enviadas = list(fake.enviadas)
    recibos = dict(fake._recibos)
    for chave in ("chave-0001", "chave-0002", "chave-0003"):
        for _ in range(3):
            fake.reconciliar(_consulta(fake, chave))
    assert fake.enviadas == enviadas
    assert fake._recibos == recibos
    assert len(fake.consultas) == 9


def test_consulta_de_outro_canal_e_recusada_sem_ler() -> None:
    fake = TransporteReconciliavelFalso(leitura_confiavel=True)
    for alheio in (
        CanalRef(tenant_id="conta-aaaaaaaaaaaaaaaag", id="canal-0002"),
        CanalRef(tenant_id="conta-bbbbbbbbbbbbbbbbr", id="canal-0001"),
    ):
        with pytest.raises(CanalDivergente) as erro:
            fake.reconciliar(consulta_ficticia(alheio))
        assert "empresa" not in str(erro.value)
    assert fake.consultas == []


# ---------------------------------------------------------------------------------------------
# Implementações erradas são reprovadas pelos casos
# ---------------------------------------------------------------------------------------------


@dataclass
class _SempreNaoEfetivado(TransporteReconciliavelFalso):
    def reconciliar(self, consulta: ConsultaDeReconciliacao) -> ResultadoDaReconciliacao:
        return ResultadoDaReconciliacao.nao_efetivado()


@dataclass
class _SempreEfetivado(TransporteReconciliavelFalso):
    def reconciliar(self, consulta: ConsultaDeReconciliacao) -> ResultadoDaReconciliacao:
        return ResultadoDaReconciliacao.efetivado("mensagem-inventada")


@dataclass
class _EnviaAoReconciliar(TransporteReconciliavelFalso):
    """Retry cego disfarçado: se não acha, envia e diz que saiu."""

    def reconciliar(self, consulta: ConsultaDeReconciliacao) -> ResultadoDaReconciliacao:
        envio = Envio(
            destinatario=IdentidadeNoCanal(canal=consulta.canal, id_no_canal=CONTATO),
            conteudo=Texto(corpo="Mensagem de teste."),
            chave_idempotencia=consulta.chave_idempotencia,
            ultima_entrada_em=INSTANTE_PADRAO,
        )
        return ResultadoDaReconciliacao.efetivado(self.enviar(envio).id_externo)


@dataclass
class _PropagaErroDeLeitura(TransporteReconciliavelFalso):
    def reconciliar(self, consulta: ConsultaDeReconciliacao) -> ResultadoDaReconciliacao:
        if consulta.canal != self.descricao.canal:
            raise CanalDivergente("consulta de outro canal ou conta")
        return self._ler(consulta)


@dataclass
class _ErroViraNaoEfetivado(TransporteReconciliavelFalso):
    def reconciliar(self, consulta: ConsultaDeReconciliacao) -> ResultadoDaReconciliacao:
        if self._falhas_de_leitura:
            self._falhas_de_leitura.pop(0)
            return ResultadoDaReconciliacao.nao_efetivado()
        return super().reconciliar(consulta)


@dataclass
class _IgnoraOCanal(TransporteReconciliavelFalso):
    def reconciliar(self, consulta: ConsultaDeReconciliacao) -> ResultadoDaReconciliacao:
        return self._ler(consulta)


@pytest.mark.parametrize(
    ("errada", "caso"),
    [
        (_SempreNaoEfetivado, "envio com recibo nunca é não efetivado"),
        (_SempreEfetivado, "chave nunca enviada não é efetivada"),
        (_EnviaAoReconciliar, "chave nunca enviada não é efetivada"),
        (_PropagaErroDeLeitura, "falha de leitura vira indeterminado"),
        (_ErroViraNaoEfetivado, "falha de leitura vira indeterminado"),
        (_IgnoraOCanal, "recusa consulta de outro canal ou conta"),
    ],
    ids=lambda v: v.__name__ if isinstance(v, type) else v,
)
def test_casos_reprovam_implementacao_errada(
    errada: type[TransporteReconciliavelFalso], caso: str
) -> None:
    with pytest.raises(AssertionError, match=f"contrato falhou em {caso}"):
        verificar(lambda: errada(leitura_confiavel=True), _casos())


# ---------------------------------------------------------------------------------------------
# Leitura por conversa (ADR-108, issue #125)
# ---------------------------------------------------------------------------------------------

CONVERSA = "conversa-0001"


def _duplicar(impl: Any, envio: Envio) -> None:
    impl.duplicar(envio)


def _sobrescrever(impl: Any, id_externo: str) -> None:
    impl.sobrescrever_marcador(id_externo)


def _nova_conversa(impl: Any) -> str:
    return str(impl.nova_conversa(CONTATO))


def _casos_por_conversa(
    esgotar: Callable[[Any], None] | None = _esgotar,
) -> list[CasoDeContrato]:
    return casos_de_contrato(
        CONTATO,
        lambda: INSTANTE_PADRAO,
        provocar_falha_de_leitura=_armar,
        conversa=CONVERSA,
        provocar_duplicata=_duplicar,
        provocar_marcador_sobrescrito=_sobrescrever,
        provocar_nova_conversa=_nova_conversa,
        conversas_de_outra_inbox=(CONVERSA_DE_OUTRA_INBOX,),
        provocar_tempo_esgotado=esgotar,
    )


def _por_conversa() -> TransporteReconciliavelFalso:
    return TransporteReconciliavelFalso(leitura_confiavel=True, leitura_por_conversa=True)


def _envio_na_conversa(
    impl: TransporteReconciliavelFalso, chave: str, conversa: str = CONVERSA
) -> Envio:
    canal = impl.descrever().canal
    return _envio(impl, chave).model_copy(
        update={"conversa": ConversaNoCanal(canal=canal, id=conversa)}
    )


def test_fake_por_conversa_passa_nos_casos_de_contrato() -> None:
    verificar(_por_conversa, _casos_por_conversa())


def test_fake_por_conversa_sem_leitura_confiavel_passa_sem_o_gancho_de_tempo_esgotado() -> None:
    verificar(
        lambda: TransporteReconciliavelFalso(leitura_por_conversa=True),
        _casos_por_conversa(esgotar=None),
    )


@pytest.mark.parametrize("caso", _casos_por_conversa(esgotar=None), ids=lambda c: c.nome)
def test_sem_o_gancho_nao_efetivado_em_qualquer_leitura_reprova(caso: CasoDeContrato) -> None:
    sem_negar = _NegaNaLeitura()
    caso.verificar(caso.executar(sem_negar))
    fim = sem_negar.lidas + 1
    blocos = [range(de, ate) for de in range(1, fim) for ate in range(de + 1, fim + 1)]
    for quais in blocos:
        resultado = caso.executar(_NegaNaLeitura(quais=quais))
        with pytest.raises(AssertionError):
            caso.verificar(resultado)


def test_reenvio_na_conversa_vai_na_mesma_conversa() -> None:
    impl = _por_conversa()
    caso = _caso_de_reenvio(_casos_por_conversa())
    caso.verificar(caso.executar(impl))
    assert [m.envio.conversa for m in impl.enviadas] == [
        ConversaNoCanal(canal=impl.descrever().canal, id=CONVERSA)
    ]
    assert impl.consultas[0].conversa == ConversaNoCanal(canal=impl.descrever().canal, id=CONVERSA)


def test_casos_por_conversa_acrescentam_as_regras_da_adr_108() -> None:
    nomes = {caso.nome for caso in _casos_por_conversa()}
    novos = {
        "sem a conversa a leitura é indeterminada",
        "marcador repetido é indeterminado",
        "marcador sobrescrito nunca vira não efetivado",
        "lê só a conversa da consulta",
        "conversa de outra inbox é indeterminada",
    }
    assert novos <= nomes
    assert not novos & {caso.nome for caso in _casos()}


def test_sem_conversa_e_indeterminado_mesmo_com_leitura_confiavel() -> None:
    fake = _por_conversa()
    fake.programar_falha(ResultadoDesconhecido("tempo esgotado"))
    with pytest.raises(ResultadoDesconhecido):
        fake.enviar(_envio_na_conversa(fake, "chave-0001"))
    sem = _consulta(fake, "chave-0001")
    assert sem.conversa is None
    assert fake.reconciliar(sem) == ResultadoDaReconciliacao.indeterminado()
    com = _consulta(fake, "chave-0001", conversa=CONVERSA)
    assert fake.reconciliar(com) == ResultadoDaReconciliacao.nao_efetivado()


def test_timeout_que_saiu_e_achado_na_conversa() -> None:
    fake = _por_conversa()
    fake.programar_falha(ResultadoDesconhecido("tempo esgotado"), saiu_mesmo_assim=True)
    with pytest.raises(ResultadoDesconhecido):
        fake.enviar(_envio_na_conversa(fake, "chave-0001"))
    lida = fake.reconciliar(_consulta(fake, "chave-0001", conversa=CONVERSA))
    assert lida == ResultadoDaReconciliacao.efetivado(fake.enviadas[0].id_externo)


def test_conversa_errada_nao_acha_a_mensagem() -> None:
    """Por que quem chama garante a conversa do envio registrado: o provedor só mostra a conversa
    lida, e o conector não tem como saber que a mensagem está em outra (``nao_efetivado`` falso).
    O fake imita isso de propósito, para que um teste do ``bootstrap/`` que troque a conversa veja
    a duplicata."""
    fake = _por_conversa()
    fake.enviar(_envio_na_conversa(fake, "chave-0001"))
    errada = _consulta(fake, "chave-0001", conversa="conversa-0002")
    assert fake.reconciliar(errada) == ResultadoDaReconciliacao.nao_efetivado()


def test_duplicata_e_indeterminada_inclusive_com_id_externo() -> None:
    fake = _por_conversa()
    envio = _envio_na_conversa(fake, "chave-0001")
    recibo = fake.enviar(envio)
    fake.duplicar(envio)
    assert len(fake.enviadas) == 2
    for consulta in (
        _consulta(fake, "chave-0001", conversa=CONVERSA),
        _consulta(fake, "chave-0001", conversa=CONVERSA, id_externo=recibo.id_externo),
    ):
        assert fake.reconciliar(consulta) == ResultadoDaReconciliacao.indeterminado()


def test_marcador_sobrescrito_torna_a_conversa_indeterminada() -> None:
    fake = _por_conversa()
    recibo = fake.enviar(_envio_na_conversa(fake, "chave-0001"))
    fake.enviar(_envio_na_conversa(fake, "chave-0009", conversa="conversa-0002"))
    fake.sobrescrever_marcador(recibo.id_externo)
    for chave in ("chave-0001", "chave-0002"):
        lida = fake.reconciliar(_consulta(fake, chave, conversa=CONVERSA))
        assert lida == ResultadoDaReconciliacao.indeterminado()
    # outra conversa, sem marcador sobrescrito, segue legível
    outra = fake.reconciliar(_consulta(fake, "chave-0009", conversa="conversa-0002"))
    assert outra.situacao is SituacaoDoEnvio.EFETIVADO


def test_consulta_com_conversa_de_outro_canal_nem_se_constroi() -> None:
    fake = _por_conversa()
    canal = fake.descrever().canal
    alheia = ConversaNoCanal(canal=CanalRef(tenant_id=canal.tenant_id, id="canal-0002"), id="4217")
    with pytest.raises(ValidationError):
        _consulta(fake, "chave-0001").model_copy(update={"conversa": alheia})


@dataclass
class LeConversaAtual(TransporteReconciliavelFalso):
    """R1 da revisão: lê a conversa mais recente do contato, não ``consulta.conversa``.

    Envio fixado na conversa A, tempo esgotado, o cliente abre a B; o conector lê B, não acha o
    marcador e responde ``nao_efetivado``: a outbox reenviaria e duplicaria a mensagem.
    Começa só com a conversa A do contato, então até o cliente abrir outra ela acerta.
    """

    conversas: dict[str, str] = field(default_factory=lambda: {CONVERSA: CONTATO})

    def _ler(self, consulta: ConsultaDeReconciliacao) -> ResultadoDaReconciliacao:
        atual = self.conversa_atual(CONTATO)
        if consulta.conversa is None or atual is None:
            return ResultadoDaReconciliacao.indeterminado()
        trocada = consulta.model_copy(
            update={"conversa": ConversaNoCanal(canal=consulta.canal, id=atual)}
        )
        return super()._ler(trocada)


@dataclass
class _LeConversaDesconhecida(TransporteReconciliavelFalso):
    """Item 7b: conversa de outra inbox lida como vazia, ``nao_efetivado``."""

    def _ler(self, consulta: ConsultaDeReconciliacao) -> ResultadoDaReconciliacao:
        if consulta.conversa is not None and consulta.conversa.id not in self.conversas:
            return ResultadoDaReconciliacao.nao_efetivado()
        return super()._ler(consulta)


@dataclass
class _LeSemConversa(TransporteReconciliavelFalso):
    """Responde como se a conversa fosse desnecessária: ``nao_efetivado`` sem ler nada."""

    def reconciliar(self, consulta: ConsultaDeReconciliacao) -> ResultadoDaReconciliacao:
        resultado = super().reconciliar(consulta)
        if consulta.conversa is None:
            return ResultadoDaReconciliacao.nao_efetivado()
        return resultado


@dataclass
class _PrimeiraDuplicata(TransporteReconciliavelFalso):
    def duplicar(self, envio: Envio) -> str:
        return "ignorada"  # esconde a duplicata da leitura: devolve efetivado com a primeira


@dataclass
class _IgnoraSobrescrita(TransporteReconciliavelFalso):
    def sobrescrever_marcador(self, id_externo: str) -> None:
        """Lê a mensagem sobrescrita como "sem marcador desta chave": ``nao_efetivado`` falso."""


@pytest.mark.parametrize(
    ("errada", "caso"),
    [
        (_LeSemConversa, "sem a conversa a leitura é indeterminada"),
        (_PrimeiraDuplicata, "marcador repetido é indeterminado"),
        (_IgnoraSobrescrita, "marcador sobrescrito nunca vira não efetivado"),
        (LeConversaAtual, "lê só a conversa da consulta"),
        (_LeConversaDesconhecida, "conversa de outra inbox é indeterminada"),
    ],
    ids=lambda v: v.__name__ if isinstance(v, type) else v,
)
def test_casos_por_conversa_reprovam_implementacao_errada(
    errada: type[TransporteReconciliavelFalso], caso: str
) -> None:
    with pytest.raises(AssertionError, match=f"contrato falhou em {caso}"):
        verificar(
            lambda: errada(leitura_confiavel=True, leitura_por_conversa=True),
            _casos_por_conversa(),
        )


def test_le_conversa_atual_passava_nos_casos_sem_nova_conversa() -> None:
    """Prova de R1: sem o gancho ``provocar_nova_conversa`` a lista não pega o erro.

    Por isso a porta pública recusa ``conversa`` sem os companheiros (N1); a prova usa o
    construtor interno, que não confere os argumentos."""
    sem_gancho = _casos_de_contrato(
        CONTATO,
        lambda: INSTANTE_PADRAO,
        provocar_falha_de_leitura=_armar,
        conversa=CONVERSA,
        provocar_duplicata=_duplicar,
        provocar_marcador_sobrescrito=_sobrescrever,
        provocar_tempo_esgotado=_esgotar,
    )
    verificar(
        lambda: LeConversaAtual(leitura_confiavel=True, leitura_por_conversa=True), sem_gancho
    )


def test_conversa_de_outra_inbox_e_indeterminada_no_fake() -> None:
    fake = _por_conversa()
    fake.enviar(_envio_na_conversa(fake, "chave-0001"))
    lida = fake.reconciliar(_consulta(fake, "chave-0001", conversa=CONVERSA_DE_OUTRA_INBOX))
    assert lida == ResultadoDaReconciliacao.indeterminado()


GANCHOS_DA_CONVERSA: dict[str, Any] = {
    "provocar_duplicata": _duplicar,
    "provocar_marcador_sobrescrito": _sobrescrever,
    "provocar_nova_conversa": _nova_conversa,
    "conversas_de_outra_inbox": (CONVERSA_DE_OUTRA_INBOX,),
}


@pytest.mark.parametrize(
    "ausentes",
    [
        *([nome] for nome in GANCHOS_DA_CONVERSA),
        list(GANCHOS_DA_CONVERSA),
        ["provocar_marcador_sobrescrito", "provocar_duplicata"],
    ],
    ids=[*GANCHOS_DA_CONVERSA, "nenhum", "sem_marcador_nem_duplicata"],
)
def test_conversa_sem_os_companheiros_falha_fechado(ausentes: list[str]) -> None:
    """N1 e M1: com ``conversa``, faltar qualquer um dos quatro levanta ``ValueError`` que nomeia
    os ausentes e o motivo; ``conversas_de_outra_inbox`` vazia conta como ausente."""
    argumentos = {k: v for k, v in GANCHOS_DA_CONVERSA.items() if k not in ausentes}
    if "conversas_de_outra_inbox" in ausentes:
        argumentos["conversas_de_outra_inbox"] = ()
    with pytest.raises(ValueError, match="faltam") as erro:
        casos_de_contrato(
            CONTATO,
            lambda: INSTANTE_PADRAO,
            provocar_falha_de_leitura=_armar,
            conversa=CONVERSA,
            **argumentos,
        )
    for nome in GANCHOS_DA_CONVERSA:
        assert (nome in str(erro.value)) == (nome in ausentes)
    assert "nao_efetivado falso" in str(erro.value)


@dataclass
class _SobrescritaViraAusente(TransporteReconciliavelFalso):
    """M1: lê a mensagem de marcador sobrescrito como "sem marcador" (``nao_efetivado`` falso)."""

    def sobrescrever_marcador(self, id_externo: str) -> None:
        self.enviadas[:] = [m for m in self.enviadas if m.id_externo != id_externo]


def test_sobrescrita_lida_como_ausente_so_e_pega_com_o_gancho() -> None:
    """Por que o gancho é obrigatório: sem ``provocar_marcador_sobrescrito`` a lista não pega."""
    sem = {k: v for k, v in GANCHOS_DA_CONVERSA.items() if k != "provocar_marcador_sobrescrito"}
    verificar(
        lambda: _SobrescritaViraAusente(leitura_confiavel=True, leitura_por_conversa=True),
        _casos_de_contrato(
            CONTATO,
            lambda: INSTANTE_PADRAO,
            provocar_falha_de_leitura=_armar,
            conversa=CONVERSA,
            provocar_tempo_esgotado=_esgotar,
            **sem,
        ),
    )
    with pytest.raises(AssertionError, match="marcador sobrescrito nunca vira não efetivado"):
        verificar(
            lambda: _SobrescritaViraAusente(leitura_confiavel=True, leitura_por_conversa=True),
            _casos_por_conversa(),
        )
