"""A ligação sem banco: recusas do transporte viram desfecho da outbox, a carência da leitura tem
piso (#142) e a configuração não repete instalação nem mostra segredo."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from bootstrap.atendimento.ciclo import LimitesDoAtendimento
from bootstrap.atendimento.configuracao import (
    ConfiguracaoDoAtendimento,
    SegredoAusente,
    resolver_segredo,
)
from bootstrap.atendimento.provedor import ProvedorDosCanais
from bootstrap.tests.apoio import CONTA_A, CONTA_B, Instalacao
from contracts.canal import (
    CanalRef,
    ConteudoNaoSuportado,
    ConversaNoCanal,
    Envio,
    ForaDaJanela,
    IdentidadeNoCanal,
    ModoDeEnvio,
    RecusadoPeloProvedor,
    ResultadoDesconhecido,
    Texto,
)
from core.efeitos.api import Efeito, EfeitoDesconhecido, EfeitoRecusado, LimitesDoDespacho
from core.envio.api import carga_do_envio

CANAL = CanalRef(tenant_id=CONTA_A, id="canal-0001")


def _efeito(prazo: timedelta = timedelta(seconds=60), conta: str = CONTA_A) -> Efeito:
    return Efeito(
        conta=conta,
        operacao_id=uuid.uuid4(),
        acao="enviar_mensagem",
        chave_idempotencia="chave-0001",
        destinatario=uuid.uuid4(),
        prazo=datetime.now(UTC) + prazo,
        carga=carga_do_envio(
            para=IdentidadeNoCanal(canal=CANAL, id_no_canal="9001"),
            conteudo=Texto(corpo="Texto de teste"),
        ),
    )


class _Transporte:
    def __init__(self, erro: Exception) -> None:
        self.erro = erro
        self.chamadas = 0

    def enviar(self, envio: Any) -> Any:
        self.chamadas += 1
        raise self.erro

    def reconciliar(self, consulta: Any) -> Any:
        raise self.erro

    def ler_status(self, consulta: Any) -> Any:
        raise self.erro


@pytest.mark.parametrize(
    ("erro", "codigo", "definitivo"),
    [
        (RecusadoPeloProvedor("conversa_mudou", definitivo=True), "conversa_mudou", True),
        (RecusadoPeloProvedor("prazo-esgotado", definitivo=False), "prazo-esgotado", False),
        (ForaDaJanela(ModoDeEnvio.SO_TEMPLATE), "fora-da-janela", True),
        (ConteudoNaoSuportado("texto-em-branco"), "conteudo-nao-suportado", True),
    ],
)
def test_recusa_do_transporte_vira_recusa_da_outbox(
    erro: Exception, codigo: str, definitivo: bool
) -> None:
    provedor = ProvedorDosCanais({CANAL: _Transporte(erro)}, relogio=lambda: datetime.now(UTC))

    with pytest.raises(EfeitoRecusado) as recusa:
        provedor.executar(_efeito())

    assert (recusa.value.codigo, recusa.value.definitivo) == (codigo, definitivo)


def test_resultado_desconhecido_do_transporte_nao_vira_recusa() -> None:
    transporte = _Transporte(ResultadoDesconhecido("sem resposta"))
    provedor = ProvedorDosCanais({CANAL: transporte}, relogio=lambda: datetime.now(UTC))

    with pytest.raises(EfeitoDesconhecido):
        provedor.executar(_efeito())


def test_sem_tempo_ate_o_prazo_nao_chama_o_transporte() -> None:
    transporte = _Transporte(AssertionError("não deveria chamar"))
    provedor = ProvedorDosCanais({CANAL: transporte}, relogio=lambda: datetime.now(UTC))

    with pytest.raises(EfeitoDesconhecido):
        provedor.executar(_efeito(prazo=timedelta(seconds=1)))

    assert transporte.chamadas == 0


def test_conta_sem_o_canal_recusa_sem_enviar() -> None:
    transporte = _Transporte(AssertionError("não deveria chamar"))
    provedor = ProvedorDosCanais({CANAL: transporte}, relogio=lambda: datetime.now(UTC))

    with pytest.raises(EfeitoRecusado):
        provedor.executar(_efeito(conta=CONTA_B))

    assert transporte.chamadas == 0


def test_carencia_menor_que_o_tempo_da_chamada_e_recusada() -> None:
    curta = LimitesDoDespacho(
        em_voo=timedelta(seconds=60),
        espera=timedelta(seconds=10),
        prazo_de_reconciliacao=timedelta(minutes=10),
        lote=10,
        tempo_limite=timedelta(seconds=20),
    )
    with pytest.raises(ValueError, match="carencia"):
        LimitesDoAtendimento(despacho=curta)


def test_prazo_em_voo_sem_tempo_para_uma_chamada_e_recusado() -> None:
    curto = LimitesDoDespacho(
        em_voo=timedelta(seconds=30),
        espera=timedelta(seconds=10),
        prazo_de_reconciliacao=timedelta(minutes=10),
        lote=10,
        carencia=timedelta(seconds=60),
        tempo_limite=timedelta(seconds=20),
    )
    with pytest.raises(ValueError, match="em_voo"):
        LimitesDoAtendimento(despacho=curto)


def _configuracao(*instalacoes: Instalacao) -> dict[str, Any]:
    return {
        "celula": "celula-0001",
        "contas": [i.configuracao().model_dump() for i in instalacoes],
    }


def test_duas_empresas_na_mesma_instalacao_sao_recusadas() -> None:
    a, b = Instalacao(CONTA_A, "aaaa", 3001), Instalacao(CONTA_B, "bbbb", 3001)

    with pytest.raises(ValueError, match="instalação"):
        ConfiguracaoDoAtendimento.model_validate(_configuracao(a, b))


def test_duas_empresas_em_instalacoes_separadas_valem() -> None:
    a, b = Instalacao(CONTA_A, "aaaa", 3001), Instalacao(CONTA_B, "bbbb", 3002)

    configurado = ConfiguracaoDoAtendimento.model_validate(_configuracao(a, b))

    assert [c.conta for c in configurado.contas] == [CONTA_A, CONTA_B]


def test_turnos_do_copiloto_por_conta_tem_padrao_e_teto() -> None:
    dados = _configuracao(Instalacao(CONTA_A, "aaaa", 3001))
    assert ConfiguracaoDoAtendimento.model_validate(dados).turnos_do_copiloto_por_conta == 4

    um_por_vez = ConfiguracaoDoAtendimento.model_validate(
        {**dados, "turnos_do_copiloto_por_conta": 1}
    )
    assert um_por_vez.turnos_do_copiloto_por_conta == 1


@pytest.mark.parametrize("turnos", [0, 17, "4", True, 2.5])
def test_quantidade_de_turnos_fora_do_teto_e_recusada(turnos: object) -> None:
    dados = _configuracao(Instalacao(CONTA_A, "aaaa", 3001))

    with pytest.raises(ValueError, match="turnos_do_copiloto_por_conta"):
        ConfiguracaoDoAtendimento.model_validate({**dados, "turnos_do_copiloto_por_conta": turnos})


def test_a_mesma_caixa_em_dois_canais_e_recusada() -> None:
    a = Instalacao(CONTA_A, "aaaa", 3001)
    dados = _configuracao(a, a)
    dados["contas"][1]["canal"] = "canal-0002"

    with pytest.raises(ValueError, match="mesma caixa"):
        ConfiguracaoDoAtendimento.model_validate(dados)


@pytest.mark.parametrize("apelido", ["http://[::1]:3001", "https://localhost.:3001"])
def test_apelido_do_mesmo_endereco_nao_separa_duas_empresas(apelido: str) -> None:
    dados = _configuracao(Instalacao(CONTA_A, "aaaa", 3001), Instalacao(CONTA_B, "bbbb", 3001))
    dados["contas"][1]["chatwoot"]["base_url"] = apelido

    with pytest.raises(ValueError, match="instalação"):
        ConfiguracaoDoAtendimento.model_validate(dados)


def test_segredo_vem_do_ambiente_ou_de_arquivo(tmp_path: Path) -> None:
    arquivo = tmp_path / "token"
    arquivo.write_text("valor-ficticio-do-arquivo\n", encoding="utf-8")

    assert resolver_segredo("env:TOKEN", {"TOKEN": "valor-ficticio"}) == "valor-ficticio"
    assert resolver_segredo(f"file:{arquivo}", {}) == "valor-ficticio-do-arquivo"


@pytest.mark.parametrize("ref", ["env:TOKEN", "file:nao-existe", "valor-ficticio-solto"])
def test_segredo_ausente_nao_mostra_valor(ref: str) -> None:
    with pytest.raises(SegredoAusente) as erro:
        resolver_segredo(ref, {"OUTRA": "valor-ficticio"})

    assert "valor-ficticio" not in str(erro.value)


def test_o_cenario_nao_poe_mensagem_a_frente_do_relogio() -> None:
    """Teste rápido escrevia antes de passar o segundo que o simulado soma à mensagem do bot, e o
    envio caía em `fora_da_janela`, sem defeito no produto."""
    caixa = Instalacao(CONTA_A, "aaaa", 3001)
    transporte = caixa.ligar().chatwoot.transporte
    for vez in range(3):
        caixa.cliente_escreve()
        ultima = caixa.chatwoot.mensagens[1][-1]
        transporte.enviar(
            Envio(
                chave_idempotencia=f"chave-000{vez}",
                destinatario=IdentidadeNoCanal(canal=CANAL, id_no_canal="9001"),
                conteudo=Texto(corpo="Texto de teste"),
                ultima_entrada_em=datetime.fromtimestamp(int(ultima["created_at"]), UTC),
                conversa=ConversaNoCanal(canal=CANAL, id="1"),
                ultima_vista=str(ultima["id"]),
            )
        )
    assert len(caixa.enviadas) == 3
