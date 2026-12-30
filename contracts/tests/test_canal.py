from __future__ import annotations

import random
import re
import uuid
from collections.abc import Callable
from datetime import datetime, timedelta
from typing import Any

import pytest
from pydantic import BaseModel, TypeAdapter, ValidationError

from contracts import interpretacao
from contracts.canal import (
    BotaoDeTemplate,
    CanalRef,
    CapacidadesDoCanal,
    ChannelTransport,
    Conteudo,
    ConteudoNaoSuportado,
    ConversaNoCanal,
    DeliveryStatus,
    DescricaoDoCanal,
    Envio,
    Escolha,
    ForaDaJanela,
    IdDaConversa,
    IdentidadeNoCanal,
    ModoDeEnvio,
    NomeDeTemplate,
    Opcao,
    PoliticaDeEnvio,
    Recibo,
    Template,
    Texto,
)
from contracts.classificacao import ClasseDeDado, campos_sem_classe, classe_do_campo
from contracts.conta import ContaDivergente, TenantContext
from contracts.examples import canal as exemplos
from contracts.midia import MidiaRef, TipoDeMidia

AGORA = datetime.fromisoformat(exemplos.INSTANTE_DO_ENVIO)
CONTEUDO: TypeAdapter[Conteudo] = TypeAdapter(Conteudo)
TELEFONE_FICTICIO = "+15555550142"  # NANP 555-0100 a 555-0199, faixa reservada para ficção


def whatsapp() -> CapacidadesDoCanal:
    return CapacidadesDoCanal.model_validate(exemplos.CAPACIDADES_WHATSAPP)


@pytest.mark.parametrize(
    "payload",
    [
        exemplos.CAPACIDADES_WHATSAPP,
        exemplos.CAPACIDADES_COM_BOTOES_DE_TEMPLATE,
        exemplos.CAPACIDADES_API_GENERICA,
        exemplos.CAPACIDADES_INSTAGRAM,
        exemplos.CAPACIDADES_SITE,
    ],
)
def test_capacidades_do_x05_validam_e_voltam_iguais_do_json(payload: dict[str, Any]) -> None:
    capacidades = CapacidadesDoCanal.model_validate(payload)
    assert CapacidadesDoCanal.model_validate_json(capacidades.model_dump_json()) == capacidades


def test_nao_verificado_vale_como_sem_suporte() -> None:
    site = CapacidadesDoCanal.model_validate(exemplos.CAPACIDADES_SITE)
    assert site.max_botoes is None and site.templates is None and site.tipos_de_midia is None
    assert site.max_opcoes == 0
    with pytest.raises(ConteudoNaoSuportado):
        site.conferir_conteudo(CONTEUDO.validate_python(exemplos.ENVIO_CONFIRMACAO["conteudo"]))
    with pytest.raises(ConteudoNaoSuportado):
        site.conferir_conteudo(Template(nome="aviso", idioma="pt_BR"))
    envio = Envio.model_validate(exemplos.ENVIO_TEXTO)
    with pytest.raises(ForaDaJanela) as erro:
        site.conferir_envio(envio, AGORA)
    assert erro.value.modo is ModoDeEnvio.NAO_ENVIA


def test_instagram_nao_verificado_responde_so_dentro_da_janela() -> None:
    instagram = CapacidadesDoCanal.model_validate(exemplos.CAPACIDADES_INSTAGRAM)
    instagram.conferir_envio(Envio.model_validate(exemplos.ENVIO_TEXTO), AGORA)
    with pytest.raises(ForaDaJanela):
        instagram.conferir_envio(Envio.model_validate(exemplos.ENVIO_NO_LIMITE_DA_JANELA), AGORA)


def test_envios_do_exemplo() -> None:
    capacidades = whatsapp()
    for payload in (exemplos.ENVIO_TEXTO, exemplos.ENVIO_CONFIRMACAO):
        capacidades.conferir_envio(Envio.model_validate(payload), AGORA)
    template = Envio.model_validate(exemplos.ENVIO_TEMPLATE_FORA_DA_JANELA)
    capacidades.conferir_envio(template, AGORA)
    texto_fora = template.model_copy(update={"conteudo": Texto(corpo="Atrasou.")})
    with pytest.raises(ForaDaJanela) as erro:
        capacidades.conferir_envio(texto_fora, AGORA)
    assert erro.value.modo is ModoDeEnvio.SO_TEMPLATE


def test_limite_exato_da_janela_ja_esta_fechado() -> None:
    envio = Envio.model_validate(exemplos.ENVIO_NO_LIMITE_DA_JANELA)
    assert envio.ultima_entrada_em is not None
    politica = whatsapp().politica
    assert politica.modo(envio.ultima_entrada_em, AGORA) is ModoDeEnvio.SO_TEMPLATE
    quase = envio.ultima_entrada_em + timedelta(seconds=1)
    assert politica.modo(quase, AGORA) is ModoDeEnvio.LIVRE
    with pytest.raises(ForaDaJanela):
        whatsapp().conferir_envio(envio, AGORA)


def test_politica_de_envio() -> None:
    politica = whatsapp().politica
    assert politica.modo(None, AGORA) is ModoDeEnvio.SO_TEMPLATE
    # Última entrada no futuro (relógios divergentes): janela fechada, nunca livre.
    assert politica.modo(AGORA + timedelta(minutes=5), AGORA) is ModoDeEnvio.SO_TEMPLATE
    assert politica.modo(AGORA, AGORA) is ModoDeEnvio.LIVRE
    sem_janela = PoliticaDeEnvio(fora_da_janela=ModoDeEnvio.LIVRE, envio_proativo=ModoDeEnvio.LIVRE)
    assert sem_janela.modo(AGORA - timedelta(days=30), AGORA) is ModoDeEnvio.LIVRE
    assert PoliticaDeEnvio().modo(None, AGORA) is ModoDeEnvio.NAO_ENVIA
    with pytest.raises(ValueError, match="fuso"):
        politica.modo(None, datetime(2027, 1, 4, 12, 0))
    with pytest.raises(ValueError, match="fuso"):
        politica.modo(datetime(2027, 1, 4, 11, 0), AGORA)


def test_escolha_e_midia_conforme_capacidade() -> None:
    capacidades = whatsapp()
    opcoes = [{"id": f"o-{n}", "rotulo": f"Opção {n}"} for n in range(11)]
    grande = Escolha.model_validate({"corpo": "Qual?", "opcoes": opcoes})
    with pytest.raises(ConteudoNaoSuportado):
        capacidades.conferir_conteudo(grande)
    capacidades.conferir_conteudo(grande.model_copy(update={"opcoes": grande.opcoes[:10]}))
    instagram = CapacidadesDoCanal.model_validate(exemplos.CAPACIDADES_INSTAGRAM)
    audio = CONTEUDO.validate_python(
        {
            "tipo": "midia",
            "midia": {
                "tenant_id": "conta-aaaaaaaaaaaaaaaag",
                "id": "midia-0001",
                "tipo_de_midia": "audio",
            },
        }
    )
    capacidades.conferir_conteudo(audio)
    with pytest.raises(ConteudoNaoSuportado, match="audio"):
        instagram.conferir_conteudo(audio)


@pytest.mark.parametrize("nome", list(exemplos.ENVIOS_INVALIDOS))
def test_envios_invalidos(nome: str) -> None:
    with pytest.raises(ValidationError):
        Envio.model_validate(exemplos.ENVIOS_INVALIDOS[nome])


@pytest.mark.parametrize("nome", list(exemplos.DESCRICOES_INVALIDAS))
def test_descricoes_invalidas(nome: str) -> None:
    with pytest.raises(ValidationError):
        DescricaoDoCanal.model_validate(exemplos.DESCRICOES_INVALIDAS[nome])


@pytest.mark.parametrize("nome", list(exemplos.RECIBOS_INVALIDOS))
def test_recibos_invalidos(nome: str) -> None:
    with pytest.raises(ValidationError):
        Recibo.model_validate(exemplos.RECIBOS_INVALIDOS[nome])


def test_status_fora_de_ordem_nao_regride() -> None:
    recibo = Recibo.model_validate(exemplos.RECIBO)
    for aviso in exemplos.STATUS_FORA_DE_ORDEM:
        recibo = recibo.avancar(
            DeliveryStatus(aviso["status"]),
            datetime.fromisoformat(aviso["em"]),
            aviso.get("codigo_erro"),
        )
    assert recibo.status is DeliveryStatus.LIDA
    assert recibo.codigo_erro is None
    assert recibo.atualizado_em == datetime.fromisoformat("2027-01-04T12:02:00+00:00")


def test_falha_e_terminal_e_so_vem_de_enviada() -> None:
    recibo = Recibo.model_validate(exemplos.RECIBO)
    depois = AGORA + timedelta(minutes=1)
    falhou = recibo.avancar(DeliveryStatus.FALHOU, depois, "erro-ficticio")
    assert falhou.status is DeliveryStatus.FALHOU and falhou.codigo_erro == "erro-ficticio"
    assert falhou.avancar(DeliveryStatus.LIDA, depois) is falhou
    assert recibo.avancar(DeliveryStatus.ENVIADA, depois) is recibo
    antes = recibo.avancar(DeliveryStatus.ENTREGUE, AGORA - timedelta(minutes=1))
    assert antes.status is DeliveryStatus.ENTREGUE and antes.atualizado_em == AGORA
    with pytest.raises(ValidationError):
        recibo.avancar(DeliveryStatus.ENTREGUE, depois, "erro-ficticio")
    with pytest.raises(ValidationError):
        recibo.avancar(DeliveryStatus.ENTREGUE, datetime(2027, 1, 4, 12, 5))


def test_canal_e_midia_sao_referencias_da_conta() -> None:
    contexto = TenantContext(tenant_id="conta-aaaaaaaaaaaaaaaag", fuso_horario="America/Sao_Paulo")
    canal = CanalRef.model_validate(exemplos.CANAL)
    assert contexto.conferir(canal) is canal
    alheio = MidiaRef(
        tenant_id="conta-bbbbbbbbbbbbbbbbr", id="midia-0001", tipo_de_midia=TipoDeMidia.IMAGEM
    )
    with pytest.raises(ContaDivergente):
        contexto.conferir(alheio)


def test_classes_de_dado() -> None:
    modelos = (Envio, Recibo, DescricaoDoCanal, CapacidadesDoCanal, Escolha, Template)
    for modelo in (*modelos, BotaoDeTemplate):
        assert campos_sem_classe(modelo) == []
    assert classe_do_campo(Template, "botoes") is ClasseDeDado.INTERNA
    assert classe_do_campo(BotaoDeTemplate, "id") is ClasseDeDado.INTERNA
    assert classe_do_campo(Envio, "destinatario") is ClasseDeDado.PESSOAL
    assert classe_do_campo(Envio, "conteudo") is ClasseDeDado.PESSOAL
    assert classe_do_campo(Texto, "corpo") is ClasseDeDado.PESSOAL
    # Recibo vai para log: nenhum campo pessoal.
    assert all(
        classe_do_campo(Recibo, nome) is not ClasseDeDado.PESSOAL for nome in Recibo.model_fields
    )


def test_protocolo_e_verificavel_em_tempo_de_execucao() -> None:
    assert not isinstance(object(), ChannelTransport)


def test_entrada_no_futuro_nao_libera_texto_livre() -> None:
    envio = Envio.model_validate(
        exemplos.ENVIO_TEXTO | {"ultima_entrada_em": (AGORA + timedelta(days=2)).isoformat()}
    )
    with pytest.raises(ForaDaJanela):
        whatsapp().conferir_envio(envio, AGORA)


@pytest.mark.parametrize(
    "nome", ["aviso", "template+v2", "template/v2", "aviso_v2", "loja.aviso", "ns:aviso", "a-b"]
)
def test_nome_do_template_aceita_formato_do_provedor(nome: str) -> None:
    """Issue #24: o nome do template é do provedor (``NomeDeTemplate``), não id nosso."""
    assert Template(nome=nome, idioma="pt_BR").nome == nome


@pytest.mark.parametrize(
    "nome",
    [
        "",
        "com espaço",
        "quebra\nde linha",
        "largura​zero",
        "<script>",
        '"aspas"',
        "'aspas'",
        "../../x",
        "a/../b",
        "{{1}}",
        "a@b",
        "a=b",
        "x" * 513,
    ],
)
def test_nome_do_template_recusa_marcacao_caminho_e_invisivel(nome: str) -> None:
    """Revisão do PR #31: nada de marcação, aspas, chaves de variável nem ``..`` de caminho."""
    with pytest.raises(ValidationError):
        Template(nome=nome, idioma="pt_BR")


def test_nome_do_template_aceita_tudo_que_o_id_opaco_aceitava() -> None:
    """Compatível com o v1 de ``main`` (``IdOpaco``): letras, dígitos, ``._:-`` até 128."""
    nome = "Aviso.v1:pedido_pronto-" + "x" * 100
    assert Template(nome=nome, idioma="pt_BR").nome == nome


@pytest.mark.parametrize(
    "nome",
    [
        "https://evil.example/x",
        "http://x",
        "/x",
        "/".join(["", "", "x"]),
        "./x",
        ".",
        "a//b",
        "ns" + ":" + "/b",
    ],
)
def test_nome_de_template_recusa_caminho_e_url_absoluta(nome: str) -> None:
    with pytest.raises(ValidationError):
        TypeAdapter(NomeDeTemplate).validate_python(nome)


# ---------------------------------------------------------------------------------------------
# Botões de template (ADR-62, issue #305)
# ---------------------------------------------------------------------------------------------


def com_botoes_de_template() -> CapacidadesDoCanal:
    return CapacidadesDoCanal.model_validate(exemplos.CAPACIDADES_COM_BOTOES_DE_TEMPLATE)


def template_com(quantidade: int) -> Template:
    botoes = tuple(BotaoDeTemplate(id=f"botao-{n}") for n in range(quantidade))
    return Template(nome="aviso", idioma="pt_BR", botoes=botoes)


def test_template_com_botoes_e_valido_e_volta_igual_do_registro() -> None:
    envio = Envio.model_validate(exemplos.ENVIO_TEMPLATE_COM_BOTOES)
    com_botoes_de_template().conferir_envio(envio, AGORA)
    assert Envio.model_validate_json(envio.model_dump_json()) == envio
    assert (
        envio.model_dump(mode="json")["conteudo"]
        == (exemplos.ENVIO_TEMPLATE_COM_BOTOES["conteudo"])
    )


def test_template_sem_botoes_serializa_como_antes() -> None:
    """A carga da outbox e a impressão de um envio antigo não mudam."""
    esperado = '{"tipo":"template","nome":"aviso","idioma":"pt_BR","parametros":["x"]}'
    template = Template(nome="aviso", idioma="pt_BR", parametros=("x",))
    assert template.model_dump_json() == esperado
    assert "botoes" not in template.model_dump()
    assert CONTEUDO.validate_json(esperado) == template
    envio = Envio.model_validate(exemplos.ENVIO_TEMPLATE_FORA_DA_JANELA)
    assert "botoes" not in envio.model_dump_json()


def test_botoes_de_template_ate_o_limite_declarado() -> None:
    capacidades = com_botoes_de_template()
    capacidades.conferir_conteudo(template_com(3))
    with pytest.raises(ConteudoNaoSuportado, match="4 botões; o canal aceita 3"):
        capacidades.conferir_conteudo(template_com(4))


@pytest.mark.parametrize("limite", [None, 0])
def test_canal_com_template_sem_a_capacidade_recusa_botoes(limite: int | None) -> None:
    """``max_botoes`` é da ``Escolha`` e não libera botão de template."""
    capacidades = CapacidadesDoCanal.model_validate(
        exemplos.CAPACIDADES_WHATSAPP | {"max_botoes_de_template": limite}
    )
    assert capacidades.templates and capacidades.max_botoes == 3
    capacidades.conferir_conteudo(template_com(0))
    with pytest.raises(ConteudoNaoSuportado):
        capacidades.conferir_conteudo(template_com(1))


def test_limite_de_botoes_sem_templates_nao_libera_template() -> None:
    capacidades = com_botoes_de_template().model_copy(update={"templates": False})
    with pytest.raises(ConteudoNaoSuportado, match="sem template"):
        capacidades.conferir_conteudo(template_com(1))


def test_id_do_botao_de_template_fora_do_repr_e_imutavel() -> None:
    envio = Envio.model_validate(exemplos.ENVIO_TEMPLATE_COM_BOTOES)
    assert "ref-ficticia" not in repr(envio) + str(envio)
    botao, campo = BotaoDeTemplate(id="ref-ficticia-0001"), "id"
    with pytest.raises(ValidationError):
        setattr(botao, campo, "outro")


def _envio_com(conteudo: Template) -> Envio:
    return Envio.model_validate(exemplos.ENVIO_TEMPLATE_COM_BOTOES | {"conteudo": conteudo})


@pytest.mark.parametrize("colecao", [set, frozenset, iter])
@pytest.mark.parametrize("campo", ["botoes", "parametros"])
def test_template_recusa_colecao_sem_ordem(campo: str, colecao: Any) -> None:
    """A ligação com o template aprovado é posicional: a ordem de um conjunto muda por processo."""
    itens: dict[str, Any] = {
        "botoes": (
            BotaoDeTemplate(id="ref-ficticia-0001"),
            BotaoDeTemplate(id="ref-ficticia-0002"),
        ),
        "parametros": ("primeiro", "segundo"),
    }
    with pytest.raises(ValidationError):
        Template.model_validate({"nome": "aviso", "idioma": "pt_BR", campo: colecao(itens[campo])})
    with pytest.raises(ValidationError):
        Template(nome="aviso", idioma="pt_BR").model_copy(update={campo: colecao(itens[campo])})


@pytest.mark.parametrize("colecao", [list, tuple])
def test_template_preserva_a_ordem_de_lista_e_tupla(colecao: Any) -> None:
    botoes = colecao([BotaoDeTemplate(id="ref-b"), BotaoDeTemplate(id="ref-a")])
    template = Template(nome="aviso", idioma="pt_BR", botoes=botoes, parametros=colecao("zy"))
    assert [botao.id for botao in template.botoes] == ["ref-b", "ref-a"]
    assert template.parametros == ("z", "y")


IDS_FORA_DO_CONTRATO = {"com espaço": "ref ficticia", "acima de 128": "A" * 129}


@pytest.mark.parametrize("nome", list(IDS_FORA_DO_CONTRATO))
def test_botao_de_template_revalida_copia_e_construcao(nome: str) -> None:
    ruim = IDS_FORA_DO_CONTRATO[nome]
    botao = BotaoDeTemplate(id="ref-ficticia-0001")
    tentativas: tuple[Callable[[], object], ...] = (
        lambda: botao.model_copy(update={"id": ruim}),
        lambda: BotaoDeTemplate.model_construct(id=ruim),
    )
    for tentativa in tentativas:
        with pytest.raises(ValidationError) as erro:
            tentativa()
        assert ruim not in str(erro.value) + str(erro.value.errors())


@pytest.mark.parametrize("nome", list(IDS_FORA_DO_CONTRATO))
def test_instancia_adulterada_nao_chega_ao_envio(nome: str) -> None:
    """O que o envio registra a tentativa precisa conseguir ler: nada entra sem revalidar."""
    ruim = IDS_FORA_DO_CONTRATO[nome]
    cru = BaseModel.model_construct.__func__  # type: ignore[attr-defined]
    botao = cru(BotaoDeTemplate, id=ruim)
    template = cru(Template, nome="aviso", idioma="pt_BR", botoes=(botao,))
    tentativas: tuple[Callable[[], object], ...] = (
        lambda: Template(nome="aviso", idioma="pt_BR", botoes=(botao,)),
        lambda: _envio_com(template),
        lambda: Envio.model_validate(exemplos.ENVIO_TEXTO).model_copy(
            update={"conteudo": template}
        ),
    )
    for tentativa in tentativas:
        with pytest.raises(ValidationError) as erro:
            tentativa()
        assert ruim not in str(erro.value) + str(erro.value.errors())


def test_id_de_botao_com_128_caracteres_passa() -> None:
    template = Template(nome="aviso", idioma="pt_BR", botoes=(BotaoDeTemplate(id="A" * 128),))
    assert Envio.model_validate_json(_envio_com(template).model_dump_json()).conteudo == template


# ---------------------------------------------------------------------------------------------
# Conversa do provedor no envio (ADR-108, issue #125)
# ---------------------------------------------------------------------------------------------


def test_envio_na_conversa_e_valido_e_volta_igual_do_registro() -> None:
    envio = Envio.model_validate(exemplos.ENVIO_NA_CONVERSA)
    assert envio.conversa == ConversaNoCanal.model_validate(exemplos.CONVERSA)
    assert Envio.model_validate_json(envio.model_dump_json()) == envio


def test_envio_sem_conversa_continua_o_v1() -> None:
    """Campo novo opcional: o envio do v1 continua válido e com ``conversa`` ``None``."""
    assert Envio.model_validate(exemplos.ENVIO_TEXTO).conversa is None


def test_conversa_do_envio_e_interna_e_nao_identifica_o_contato() -> None:
    assert classe_do_campo(Envio, "conversa") is ClasseDeDado.INTERNA
    assert campos_sem_classe(ConversaNoCanal) == []
    assert all(
        classe_do_campo(ConversaNoCanal, nome) is ClasseDeDado.INTERNA
        for nome in ConversaNoCanal.model_fields
    )


@pytest.mark.parametrize(
    "valor",
    [
        "0000000000",
        "+000000000000000",
        "0000000000000000",
        "+1-555-555-0142",
        "+1.555.555.0142",
        "(555)555-0142",
        "conversa-15555550142",
        "15555550142/7",
        "15555550142@example.com",
        "cliente@example.com",
        "@",
        "wamid.ficticio-0001",
        "WAMID.ficticio-0001",
        "00000000-0000-0000-0000-000000000000",
        "0" * 32,
        "conversa-a0000000-0000-4000-8000-00000000000b",
        "a0000000-0000-4000-8000-00000000000b-15555550142",
    ],
)
def test_id_da_conversa_com_forma_de_dado_pessoal_e_recusado(valor: str) -> None:
    """ADR-117: telefone (com ou sem separador), ``@`` e ``wamid.``; UUID só de dígitos também."""
    with pytest.raises(ValidationError) as erro:
        ConversaNoCanal.model_validate(exemplos.CONVERSA | {"id": valor})
    assert valor not in str(erro.value)


@pytest.mark.parametrize(
    ("valor", "motivo"),
    [
        ("cliente@example.com", "tem arroba"),
        ("wamid.ficticio-0001", "prefixo de id de mensagem (WAMID)"),
        ("conversa-15555550142", "10 ou mais dígitos seguidos"),
    ],
)
def test_erro_do_id_da_conversa_diz_a_regra_sem_repetir_o_valor(valor: str, motivo: str) -> None:
    with pytest.raises(ValidationError) as erro:
        ConversaNoCanal.model_validate(exemplos.CONVERSA | {"id": valor})
    assert motivo in str(erro.value) and valor not in str(erro.value)


@pytest.mark.parametrize(
    "valor",
    ["4217", "000000000", "conversa-0001", "conta/7/conversa/42", "x-wamid", "000000000/00"],
)
def test_id_da_conversa_opaco_aceito(valor: str) -> None:
    assert ConversaNoCanal.model_validate(exemplos.CONVERSA | {"id": valor}).id == valor


def test_id_da_conversa_aceita_todo_uuid_com_letra() -> None:
    """Sem a exceção, cerca de 8% dos UUIDs formariam 10 dígitos seguidos e seriam recusados."""
    adaptador: TypeAdapter[str] = TypeAdapter(IdDaConversa)
    sorteio = random.Random(117)
    com_dez_digitos = 0
    for _ in range(2_000):
        valor = uuid.UUID(int=sorteio.getrandbits(128), version=4)
        com_dez_digitos += re.search(r"[0-9]{10}", valor.hex) is not None
        for forma in (str(valor), str(valor).upper(), valor.hex):
            if re.search(r"[a-fA-F]", forma):
                assert adaptador.validate_python(forma) == forma
    assert com_dez_digitos > 50  # o sorteio exercita a exceção


def _cru[M: BaseModel](modelo: type[M], **campos: Any) -> M:
    """``model_construct`` do Pydantic, sem a validação de ``ModeloImutavel``."""
    construir: Any = BaseModel.model_construct
    instancia: M = construir.__func__(modelo, **campos)
    return instancia


def _adulterar(instancia: BaseModel, campo: str, valor: object) -> BaseModel:
    object.__setattr__(instancia, campo, valor)
    return instancia


CANAL_VALIDO = CanalRef.model_validate(exemplos.CANAL)
# O espaço está fora de ``IdExterno`` e de ``IdOpaco``.
FORA_DO_CONTRATO = f"{TELEFONE_FICTICIO} Cliente Teste"


def test_identidade_valida_copia_e_construcao() -> None:
    """N4 da issue #143: ``IdentidadeNoCanal`` é ``ModeloImutavel``."""
    identidade = IdentidadeNoCanal.model_validate(exemplos.CONTATO)
    assert identidade.model_copy(update={"id_no_canal": "9002"}).id_no_canal == "9002"
    with pytest.raises(ValidationError):
        identidade.model_copy(update={"id_no_canal": FORA_DO_CONTRATO})
    with pytest.raises(ValidationError):
        IdentidadeNoCanal.model_construct(canal=CANAL_VALIDO, id_no_canal=FORA_DO_CONTRATO)


@pytest.mark.parametrize(
    ("campo", "aninhado"),
    [
        (
            "destinatario",
            lambda: _cru(IdentidadeNoCanal, canal=CANAL_VALIDO, id_no_canal=FORA_DO_CONTRATO),
        ),
        ("destinatario", lambda: _cru(IdentidadeNoCanal, canal=CANAL_VALIDO)),
        (
            "destinatario",
            lambda: _adulterar(
                IdentidadeNoCanal.model_validate(exemplos.CONTATO), "id_no_canal", FORA_DO_CONTRATO
            ),
        ),
        (
            "destinatario",
            lambda: _adulterar(
                IdentidadeNoCanal.model_validate(exemplos.CONTATO),
                "canal",
                _cru(CanalRef, tenant_id="conta-aaaaaaaaaaaaaaaag", id=FORA_DO_CONTRATO),
            ),
        ),
        ("conversa", lambda: _cru(ConversaNoCanal, canal=CANAL_VALIDO, id=TELEFONE_FICTICIO)),
        (
            "conversa",
            lambda: _adulterar(
                ConversaNoCanal.model_validate(exemplos.CONVERSA), "id", TELEFONE_FICTICIO
            ),
        ),
    ],
    ids=[
        "identidade_crua",
        "identidade_sem_campo",
        "identidade_adulterada",
        "canal_adulterado",
        "conversa_crua",
        "conversa_adulterada",
    ],
)
def test_envio_recusa_aninhado_que_contornou_a_validacao(
    campo: str, aninhado: Callable[[], BaseModel]
) -> None:
    """N4 da issue #143: a fronteira valida de novo a instância pronta, e o erro não a repete."""
    # Sem conversa: com ela, a recusa viria da regra do mesmo canal, não da nova validação.
    valido = Envio.model_validate(exemplos.ENVIO_TEXTO)
    dados = {nome: getattr(valido, nome) for nome in Envio.model_fields}
    with pytest.raises(ValidationError) as na_validacao:
        Envio.model_validate(dados | {campo: aninhado()})
    with pytest.raises(ValidationError) as na_copia:
        valido.model_copy(update={campo: aninhado()})
    for erro in (na_validacao.value, na_copia.value):
        assert "5555550142" not in str(erro) + repr(erro)


def test_id_da_conversa_e_o_mesmo_tipo_da_interpretacao() -> None:
    """``MensagemRecebida.conversa`` e ``ConversaNoCanal.id`` aceitam e recusam o mesmo valor."""
    assert interpretacao.IdDaConversa is IdDaConversa


def test_conversa_de_outro_canal_no_envio_e_recusada() -> None:
    with pytest.raises(ValidationError):
        Envio.model_validate(
            exemplos.ENVIO_NA_CONVERSA
            | {
                "conversa": exemplos.CONVERSA
                | {"canal": exemplos.CANAL | {"tenant_id": "conta-bbbbbbbbbbbbbbbbr"}}
            }
        )


@pytest.mark.parametrize(
    ("modelo", "dados"),
    [
        (Envio, exemplos.ENVIO_TEXTO | {"conversa": exemplos.CONVERSA | {"id": TELEFONE_FICTICIO}}),
        (
            Envio,
            exemplos.ENVIO_TEXTO
            | {"conversa": exemplos.CONVERSA | {"telefone": TELEFONE_FICTICIO}},
        ),
        (Envio, exemplos.ENVIO_TEXTO | {"telefone": TELEFONE_FICTICIO}),
        (
            Envio,
            exemplos.ENVIO_TEXTO
            | {"conteudo": {"tipo": "texto", "corpo": "x", "extra": TELEFONE_FICTICIO}},
        ),
        (IdentidadeNoCanal, exemplos.CONTATO | {"extra": TELEFONE_FICTICIO}),
        (ConversaNoCanal, exemplos.CONVERSA | {"id": TELEFONE_FICTICIO}),
        (Recibo, exemplos.RECIBO | {"status": TELEFONE_FICTICIO}),
        (Opcao, {"id": "a", "rotulo": "A", "extra": TELEFONE_FICTICIO}),
        (BotaoDeTemplate, {"id": TELEFONE_FICTICIO}),
        (
            Template,
            {"nome": "aviso", "idioma": "pt_BR", "botoes": [{"id": "5555550142"}] * 2},
        ),
        (PoliticaDeEnvio, {"janela_segundos": TELEFONE_FICTICIO}),
        (CapacidadesDoCanal, exemplos.CAPACIDADES_WHATSAPP | {"max_botoes": TELEFONE_FICTICIO}),
        (DescricaoDoCanal, exemplos.DESCRICAO | {"extra": TELEFONE_FICTICIO}),
    ],
    ids=[
        "envio_conversa_telefone",
        "envio_conversa_extra",
        "envio_extra",
        "envio_conteudo",
        "identidade",
        "conversa",
        "recibo",
        "opcao",
        "botao_de_template",
        "botoes_repetidos",
        "politica",
        "capacidades",
        "descricao",
    ],
)
def test_erro_de_validacao_do_canal_nao_repete_a_entrada(
    modelo: type[BaseModel], dados: dict[str, Any]
) -> None:
    """R4 da revisão: ``hide_input_in_errors`` em todos os modelos do canal."""
    with pytest.raises(ValidationError) as erro:
        modelo.model_validate(dados)
    texto = str(erro.value) + repr(erro.value)
    assert "5555550142" not in texto
