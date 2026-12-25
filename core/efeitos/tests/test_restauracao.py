"""Aceite parcial da C0.8: restore começa com efeitos suspensos e a outbox restaurada fica
desconhecida até reconciliar (ADR-53, ADR-60, ADR-75; guia, regra 4).

**Não é o ensaio real de restore.** O PITR, o RPO e o RTO dependem da instância gerenciada da
ADR-101, ainda não provisionada. Aqui o estado pós-restore é simulado pelo banco: o administrador
fotografa as tabelas de efeitos num ponto e, depois, devolve o conteúdo, enquanto o provedor falso
(que não deduplica pela chave, como o Chatwoot no modo transporte, ADR-96) guarda o que já saiu.

O que estes testes fixam:

- Restaurar a um ponto anterior ao envio **não repete o efeito**: o item volta `pendente` do banco,
  a restauração o põe em resultado desconhecido, a leitura acha o efeito e o fecha como `aceita`.
  O controle do teste mostra que, sem a restauração, o mesmo cenário repete o efeito.
- Todo item ainda não terminado fica `desconhecida` (motivo `restauracao`); os terminados não
  mudam; conclusão tardia de tentativa do processo antigo é ignorada.
- Leitura `NAO_EFETIVADO` e prazo vencido **escalam**; nada volta a `pendente`, nem depois de
  liberar a conta.
- A trava é só da conta restaurada, e só `concluir_restauracao` a solta: exige o recibo do diário
  desta conta e nenhum item ainda desconhecido pela restauração.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any
from uuid import UUID, uuid4

import pytest
from sqlalchemy import Engine
from sqlalchemy.exc import IntegrityError

from core.base.api import transacao
from core.efeitos import api
from core.efeitos.api import (
    Desfecho,
    EstadoDaOperacao,
    ExclusoesReaplicadas,
    MotivoDoAlerta,
    TipoDeDesfecho,
)
from core.efeitos.tests.apoio import (
    EM_VOO,
    ESPERA,
    PRAZO,
    A,
    B,
    admitir,
    cena,
    ciclo,
    ciclos,
    concluir,
    contar,
    entregar,
    gravar_estado,
    motivos,
    registrar,
    situacao,
)
from core.efeitos.tests.apoio_restauracao import (
    DiarioEmMemoria,
    Intercalada,
    como_administrador,
    fotografar,
    limites,
    restaurar,
)

pytestmark = pytest.mark.banco


def _iniciar(banco: Engine, conta: str, agora: datetime) -> int:
    with transacao(banco, conta) as tx:
        return api.iniciar_restauracao(tx, agora=agora, limites=limites())


def _recibo(
    banco: Engine, chaves: dict[str, Any], conta: str, restauracao: UUID | None = None
) -> ExclusoesReaplicadas:
    """O recibo de um diário vazio, para a restauração em curso na conta (ou a que o teste der)."""
    if restauracao is None:
        with transacao(banco, conta, somente_leitura=True) as tx:
            restauracao = api.restauracao_em_curso(tx)
    return api.reaplicar_exclusoes(
        DiarioEmMemoria(), chaves[conta], lambda entrada: None, restauracao=lambda: restauracao
    )


def _em_curso(banco: Engine, conta: str) -> UUID:
    with transacao(banco, conta, somente_leitura=True) as tx:
        return api.restauracao_em_curso(tx)


def _concluir(banco: Engine, conta: str, recibo: ExclusoesReaplicadas) -> Any:
    with transacao(banco, conta) as tx:
        return api.concluir_restauracao(tx, recibo)


def _estado(banco: Engine, conta: str, operacao: Any) -> tuple[str, str | None]:
    atual = situacao(banco, conta, operacao.operacao_id)
    return atual.estado, atual.motivo


def _travada(banco: Engine, conta: str) -> bool:
    with transacao(banco, conta, somente_leitura=True) as tx:
        return bool(api.efeitos_travados(tx))


def _restore_apos_o_envio(
    banco: Engine, engine_admin: Engine, chaves: dict[str, Any], **campos: Any
) -> Any:
    """O cenário do aceite: o item existe no ponto da restauração, o envio sai depois dele e o
    banco volta ao ponto, sem saber que saiu. Devolve a cena do processo antigo e o registro."""
    antigo = cena(chaves)
    registro = registrar(banco, chaves[A], A, **campos)
    fotografar(engine_admin)
    ciclo(antigo.despachante, banco, A)  # o envio sai de verdade
    assert antigo.provedor.executadas() == [registro.operacao_id]
    assert _estado(banco, A, registro)[0] == EstadoDaOperacao.ACEITA
    restaurar(engine_admin)  # PITR: o banco volta a antes do envio; o provedor não
    assert _estado(banco, A, registro)[0] == EstadoDaOperacao.PENDENTE
    return antigo, registro


def test_restaurar_antes_do_envio_nao_repete_o_efeito(
    banco: Engine, engine_admin: Engine, chaves: dict[str, Any]
) -> None:
    antigo, registro = _restore_apos_o_envio(banco, engine_admin, chaves, destinatario=uuid4())
    chave = antigo.provedor.chamadas[0].chave
    # O processo novo sobe sobre o banco restaurado, que ainda mostra o item como `pendente`.
    novo = cena(chaves, provedor=antigo.provedor, relogio=antigo.relogio, alertas=antigo.alertas)

    assert _iniciar(banco, A, antigo.relogio()) == 1
    assert _travada(banco, A) is True
    assert _estado(banco, A, registro) == (EstadoDaOperacao.DESCONHECIDA, "restauracao")
    ciclos(novo.despachante, banco, antigo.relogio, A, voltas=6)

    assert antigo.provedor.executadas() == [registro.operacao_id], "o efeito se repetiu"
    assert antigo.provedor.tipos(registro.operacao_id) == ["executar", "reconciliar"]
    assert len(antigo.provedor.efeitos[chave]) == 1
    final = situacao(banco, A, registro.operacao_id)
    assert final.estado == EstadoDaOperacao.ACEITA
    assert final.motivo is None
    assert final.id_externo == antigo.provedor.efeitos[chave][0]


def test_sem_a_restauracao_o_mesmo_cenario_repete_o_efeito(
    banco: Engine, engine_admin: Engine, chaves: dict[str, Any]
) -> None:
    # Controle: prova que o teste acima pega o defeito. Sem `iniciar_restauracao`, o item volta
    # `pendente` do banco e o despachante o envia de novo (critério 4 do AGENTS.md).
    antigo, registro = _restore_apos_o_envio(banco, engine_admin, chaves, destinatario=uuid4())
    novo = cena(chaves, provedor=antigo.provedor, relogio=antigo.relogio, alertas=antigo.alertas)

    ciclos(novo.despachante, banco, antigo.relogio, A, voltas=3)

    assert antigo.provedor.executadas() == [registro.operacao_id, registro.operacao_id]
    chave = antigo.provedor.chamadas[0].chave
    assert len(antigo.provedor.efeitos[chave]) == 2


def test_item_nao_terminado_fica_desconhecido_e_o_terminado_nao_muda(
    banco: Engine, engine_admin: Engine, chaves: dict[str, Any]
) -> None:
    c = cena(chaves)
    aceita = registrar(banco, chaves[A], A)
    ciclo(c.despachante, banco, A)

    falhou = registrar(banco, chaves[A], A)
    c.provedor.roteiro[falhou.operacao_id] = ["erro_definitivo"]
    ciclo(c.despachante, banco, A)

    agregado = uuid4()
    bloqueada = registrar(banco, chaves[A], A, agregado=agregado)
    with transacao(banco, A) as tx:
        gravar_estado(tx, agregado, 2)  # a versão mudou: a precondição falha
    ciclo(c.despachante, banco, A)

    duvida = registrar(banco, chaves[A], A)
    c.provedor.roteiro[duvida.operacao_id] = ["timeout_enviado"]
    ciclo(c.despachante, banco, A)

    escalada = registrar(banco, chaves[A], A)
    como_administrador(
        engine_admin,
        "UPDATE core.efeitos_operacao SET estado = 'escalada', prazo_de_reconciliacao = now() "
        "WHERE id = :i",
        i=escalada.operacao_id,
    )

    em_voo = registrar(banco, chaves[A], A)
    tentativas = admitir(c.despachante, banco, A)  # admitida e nunca concluída: o processo caiu
    assert [t.operacao_id for t in tentativas] == [em_voo.operacao_id]
    pendente = registrar(banco, chaves[A], A)

    antes = {
        nome: _estado(banco, A, op)[0]
        for nome, op in {
            "aceita": aceita,
            "falhou": falhou,
            "bloqueada": bloqueada,
            "duvida": duvida,
            "escalada": escalada,
            "em_voo": em_voo,
            "pendente": pendente,
        }.items()
    }
    assert antes == {
        "aceita": "aceita",
        "falhou": "falhou",
        "bloqueada": "bloqueada",
        "duvida": "desconhecida",
        "escalada": "escalada",
        "em_voo": "em_voo",
        "pendente": "pendente",
    }

    assert _iniciar(banco, A, c.relogio()) == 3  # em_voo, pendente e a que já estava em dúvida

    for terminada, estado in (
        (aceita, "aceita"),
        (falhou, "falhou"),
        (bloqueada, "bloqueada"),
        (escalada, "escalada"),
    ):
        assert _estado(banco, A, terminada)[0] == estado
        assert _estado(banco, A, terminada)[1] != "restauracao"
    for em_duvida in (duvida, em_voo, pendente):
        assert _estado(banco, A, em_duvida) == ("desconhecida", "restauracao")
    sem_tentativa = contar(
        engine_admin,
        "SELECT count(*) FROM core.efeitos_operacao WHERE motivo = 'restauracao' "
        "AND tentativa_id IS NULL AND tentativa_modo IS NULL AND em_voo_ate IS NULL",
    )
    assert sem_tentativa == 3
    with transacao(banco, A, somente_leitura=True) as tx:
        pendencias = {p.operacao_id for p in api.listar_pendencias(tx)}
        resumo = api.situacao_da_restauracao(tx)
    assert {duvida.operacao_id, em_voo.operacao_id, pendente.operacao_id} <= pendencias
    assert (resumo.em_curso, resumo.a_reconciliar, resumo.escaladas) == (True, 3, 0)

    # A conclusão tardia da tentativa do processo antigo não muda nada: o item é do despachante
    # novo e a tentativa que ela carrega já não é a vigente.
    tardio = Desfecho(tipo=TipoDeDesfecho.ACEITO, id_externo="externo-9999")
    concluir(c.despachante, banco, A, tentativas[0], tardio)
    assert _estado(banco, A, em_voo) == ("desconhecida", "restauracao")


def test_leitura_nao_efetivada_escala_e_nunca_reenvia(
    banco: Engine, engine_admin: Engine, chaves: dict[str, Any]
) -> None:
    # O item estava no ponto da restauração e o envio nunca saiu. Mesmo assim ele não é reenviado
    # sozinho: o banco voltou no tempo e uma pessoa decide (ADR-60, F0).
    c = cena(chaves)
    registro = registrar(banco, chaves[A], A, destinatario=uuid4())
    fotografar(engine_admin)
    restaurar(engine_admin)
    _iniciar(banco, A, c.relogio())

    # Antes da carência a leitura `NAO_EFETIVADO` vale como indeterminada: uma chamada do
    # processo antigo ainda pode chegar ao provedor.
    ciclo(c.despachante, banco, A)
    assert _estado(banco, A, registro) == (EstadoDaOperacao.DESCONHECIDA, "restauracao")

    c.relogio.avancar(EM_VOO + ESPERA)
    ciclo(c.despachante, banco, A)
    assert _estado(banco, A, registro) == (EstadoDaOperacao.ESCALADA, "restauracao_nao_efetivada")
    assert motivos(c.alertas, registro.operacao_id) == ["restauracao_nao_efetivada"]
    assert c.provedor.executadas() == []
    with transacao(banco, A, somente_leitura=True) as tx:
        assert api.situacao_da_restauracao(tx) == api.SituacaoDaRestauracao(True, 0, 1)

    # Liberada a conta, o item escalado continua sem sair: nenhuma volta o reenvia.
    resumo = _concluir(banco, A, _recibo(banco, chaves, A))
    assert (resumo.escaladas, resumo.exclusoes_reaplicadas) == (1, 0)
    assert _travada(banco, A) is False
    c.relogio.avancar(PRAZO)
    ciclos(c.despachante, banco, c.relogio, A, voltas=5)
    assert c.provedor.executadas() == []
    assert _estado(banco, A, registro)[0] == EstadoDaOperacao.ESCALADA


def test_leitura_indeterminada_escala_no_prazo_sem_reenviar(
    banco: Engine, engine_admin: Engine, chaves: dict[str, Any]
) -> None:
    # Sem consulta confiável no provedor (o Chatwoot no modo transporte, ADR-96 condição 1), o
    # conector responde INDETERMINADO: o item escala no prazo e a conta não reenvia nada.
    c = cena(chaves)
    registro = registrar(banco, chaves[A], A, destinatario=uuid4())
    c.provedor.sempre_indeterminado.add(registro.operacao_id)
    fotografar(engine_admin)
    restaurar(engine_admin)
    _iniciar(banco, A, c.relogio())

    ciclos(c.despachante, banco, c.relogio, A, voltas=4)
    assert _estado(banco, A, registro) == (EstadoDaOperacao.DESCONHECIDA, "restauracao")
    with transacao(banco, A, somente_leitura=True) as tx:
        assert api.situacao_da_restauracao(tx).a_reconciliar == 1

    c.relogio.avancar(PRAZO + ESPERA)
    ciclo(c.despachante, banco, A)
    assert _estado(banco, A, registro) == (EstadoDaOperacao.ESCALADA, "restauracao")
    assert motivos(c.alertas, registro.operacao_id) == ["prazo_de_reconciliacao"]
    assert c.provedor.executadas() == []
    # Escalado, o item deixa de segurar a liberação: uma pessoa decide, e ele não é elegível.
    resumo = _concluir(banco, A, _recibo(banco, chaves, A))
    assert resumo.escaladas == 1
    ciclos(c.despachante, banco, c.relogio, A, voltas=3)
    assert c.provedor.executadas() == []


def test_operacao_nova_durante_a_restauracao_so_sai_depois_da_liberacao(
    banco: Engine, engine_admin: Engine, chaves: dict[str, Any]
) -> None:
    antigo, registro = _restore_apos_o_envio(banco, engine_admin, chaves, destinatario=uuid4())
    novo = cena(chaves, provedor=antigo.provedor, relogio=antigo.relogio, alertas=antigo.alertas)
    _iniciar(banco, A, antigo.relogio())

    # A conta registra normalmente enquanto está travada, mas nada sai.
    nova = registrar(banco, chaves[A], A, destinatario=uuid4())
    ciclos(novo.despachante, banco, antigo.relogio, A, voltas=5)
    assert _estado(banco, A, registro)[0] == EstadoDaOperacao.ACEITA  # reconciliado
    assert _estado(banco, A, nova)[0] == EstadoDaOperacao.PENDENTE
    assert antigo.provedor.executadas() == [registro.operacao_id]

    _concluir(banco, A, _recibo(banco, chaves, A))
    ciclos(novo.despachante, banco, antigo.relogio, A, voltas=3)
    assert antigo.provedor.executadas() == [registro.operacao_id, nova.operacao_id]
    assert _estado(banco, A, nova)[0] == EstadoDaOperacao.ACEITA


def test_a_trava_da_restauracao_so_sai_por_concluir_restauracao(
    banco: Engine, chaves: dict[str, Any]
) -> None:
    c = cena(chaves)
    registrar(banco, chaves[A], A)
    assert _iniciar(banco, A, c.relogio()) == 1

    with pytest.raises(api.RestauracaoEmCurso), transacao(banco, A) as tx:
        api.liberar_efeitos(tx)
    assert _travada(banco, A) is True

    # O motivo é reservado: ninguém cria "à mão" uma trava de restauração sem marcar os itens.
    with pytest.raises(ValueError, match="reservado"), transacao(banco, B) as tx:
        api.travar_efeitos(tx, "restauracao")
    assert _travada(banco, B) is False

    # Iniciar de novo marca também o registrado depois, durante a trava: num segundo restore, ele
    # pode ter saído depois da liberação anterior.
    nova = registrar(banco, chaves[A], A)
    assert _iniciar(banco, A, c.relogio()) == 2
    assert _estado(banco, A, nova)[0] == EstadoDaOperacao.DESCONHECIDA


def _trava_de(engine_admin: Engine, motivo: str) -> int:
    return contar(
        engine_admin, "SELECT count(*) FROM core.efeitos_trava WHERE motivo = :m", m=motivo
    )


def test_iniciar_recusa_conta_com_trava_de_outro_motivo_e_nada_muda(
    banco: Engine, engine_admin: Engine, chaves: dict[str, Any]
) -> None:
    c = cena(chaves)
    item = registrar(banco, chaves[A], A, destinatario=uuid4())
    with transacao(banco, A) as tx:
        api.travar_efeitos(tx, "incidente")

    with pytest.raises(api.TravaDeOutroMotivo) as erro, transacao(banco, A) as tx:
        api.iniciar_restauracao(tx, agora=c.relogio(), limites=limites())

    # A restauração não herda nem troca a trava: pede que uma pessoa a solte, e nada foi marcado.
    assert (erro.value.conta, erro.value.motivo) == (A, "incidente")
    assert "liberar_efeitos" in str(erro.value)
    assert _trava_de(engine_admin, "incidente") == 1
    assert _trava_de(engine_admin, "restauracao") == 0
    assert _estado(banco, A, item) == (EstadoDaOperacao.PENDENTE, None)
    with transacao(banco, A, somente_leitura=True) as tx:
        assert api.situacao_da_restauracao(tx) == api.SituacaoDaRestauracao(False, 0, 0)
    # A trava de incidente segue como era: só `liberar_efeitos` a solta.
    ciclos(c.despachante, banco, c.relogio, A, voltas=2)
    assert c.provedor.executadas() == []


def test_depois_de_soltar_o_incidente_a_restauracao_conclui_sem_deixar_trava(
    banco: Engine, engine_admin: Engine, chaves: dict[str, Any]
) -> None:
    c = cena(chaves)
    item = registrar(banco, chaves[A], A, destinatario=uuid4())
    with transacao(banco, A) as tx:
        api.travar_efeitos(tx, "incidente")
    with pytest.raises(api.TravaDeOutroMotivo), transacao(banco, A) as tx:
        api.iniciar_restauracao(tx, agora=c.relogio(), limites=limites())

    # Uma pessoa solta a trava do incidente, de forma explícita, e repete o início.
    with transacao(banco, A) as tx:
        api.liberar_efeitos(tx)
    assert _trava_de(engine_admin, "incidente") == 0
    assert _iniciar(banco, A, c.relogio()) == 1
    assert _trava_de(engine_admin, "restauracao") == 1

    c.provedor.efeitos[f"fz-{item.operacao_id.hex}"].append("externo-0001")
    ciclos(c.despachante, banco, c.relogio, A, voltas=3)
    recibo = _recibo(banco, chaves, A)
    assert _concluir(banco, A, recibo).conta == A

    # Estado depois de concluir: nenhuma trava, de nenhum motivo, e nada sobrou da restauração.
    assert contar(engine_admin, "SELECT count(*) FROM core.efeitos_trava") == 0
    assert _travada(banco, A) is False
    with transacao(banco, A, somente_leitura=True) as tx:
        assert api.situacao_da_restauracao(tx) == api.SituacaoDaRestauracao(False, 0, 0)

    # E concluir não solta, por tabela, o que não é dele: uma trava nova, de incidente, fica.
    with transacao(banco, A) as tx:
        api.travar_efeitos(tx, "incidente")
    with pytest.raises(api.RestauracaoNaoIniciada):
        _concluir(banco, A, recibo)
    assert _trava_de(engine_admin, "incidente") == 1
    assert _travada(banco, A) is True
    with transacao(banco, A) as tx:
        api.liberar_efeitos(tx)  # a trava comum continua se soltando como antes
    assert _travada(banco, A) is False


def test_concluir_nunca_solta_trava_que_nao_e_da_restauracao(
    banco: Engine, engine_admin: Engine, chaves: dict[str, Any]
) -> None:
    with transacao(banco, A) as tx:
        api.travar_efeitos(tx, "incidente")
    with pytest.raises(api.RestauracaoNaoIniciada):
        _concluir(banco, A, _recibo(banco, chaves, A, uuid4()))
    assert _trava_de(engine_admin, "incidente") == 1


def test_liberar_efeitos_nao_apaga_a_trava_de_uma_restauracao_iniciada_no_meio(
    banco: Engine, engine_admin: Engine, chaves: dict[str, Any], novo_engine: Any
) -> None:
    # Corrida de duas conexões em READ COMMITTED: `liberar_efeitos` não vê trava, e outra conexão
    # inicia e confirma a restauração antes de ela apagar. Ler e depois apagar levaria a trava da
    # restauração junto; o `DELETE` condicional não.
    outra = novo_engine()
    c = cena(chaves)
    registrar(banco, chaves[A], A)

    def iniciar_em_outra_conexao() -> None:
        with transacao(outra, A) as tx_outra:
            assert api.iniciar_restauracao(tx_outra, agora=c.relogio(), limites=limites()) == 1

    with pytest.raises(api.RestauracaoEmCurso), transacao(banco, A) as tx:
        api.liberar_efeitos(
            Intercalada(tx, "efeitos_trava", iniciar_em_outra_conexao).como_transacao()
        )

    assert _trava_de(engine_admin, "restauracao") == 1
    with transacao(banco, A, somente_leitura=True) as tx:
        assert api.situacao_da_restauracao(tx) == api.SituacaoDaRestauracao(True, 1, 0)


def test_travar_por_incidente_durante_a_restauracao_levanta_em_vez_de_engolir(
    banco: Engine, engine_admin: Engine, chaves: dict[str, Any]
) -> None:
    c = cena(chaves)
    with transacao(banco, A) as tx:
        api.iniciar_restauracao(tx, agora=c.relogio(), limites=limites())

    with pytest.raises(api.RestauracaoEmCurso), transacao(banco, A) as tx:
        api.travar_efeitos(tx, "incidente")

    assert _trava_de(engine_admin, "restauracao") == 1
    assert _trava_de(engine_admin, "incidente") == 0


def test_iniciar_recusa_se_outra_conexao_travar_a_conta_no_meio(
    banco: Engine, engine_admin: Engine, chaves: dict[str, Any], novo_engine: Any
) -> None:
    outra = novo_engine()
    c = cena(chaves)
    item = registrar(banco, chaves[A], A, destinatario=uuid4())

    def travar_em_outra_conexao() -> None:
        with transacao(outra, A) as tx_outra:
            api.travar_efeitos(tx_outra, "incidente")

    with pytest.raises(api.TravaDeOutroMotivo) as erro, transacao(banco, A) as tx:
        interceptada = Intercalada(
            tx, "SELECT motivo FROM core.efeitos_trava", travar_em_outra_conexao
        )
        api.iniciar_restauracao(interceptada.como_transacao(), agora=c.relogio(), limites=limites())

    assert erro.value.motivo == "incidente"
    assert _trava_de(engine_admin, "incidente") == 1
    assert _trava_de(engine_admin, "restauracao") == 0
    assert _estado(banco, A, item) == (EstadoDaOperacao.PENDENTE, None)  # nada foi marcado


def test_conclusao_exige_restauracao_reconciliacao_e_recibo_da_conta(
    banco: Engine, chaves: dict[str, Any]
) -> None:
    c = cena(chaves)
    registro = registrar(banco, chaves[A], A, destinatario=uuid4())

    # Sem restauração em curso não há o que concluir, nem de que tirar recibo.
    with pytest.raises(api.RestauracaoNaoIniciada):
        _concluir(banco, A, _recibo(banco, chaves, A, uuid4()))
    with pytest.raises(api.RestauracaoNaoIniciada):
        _recibo(banco, chaves, A)

    _iniciar(banco, A, c.relogio())

    # O recibo é da conta: o de outra conta, um objeto qualquer e um recibo montado à mão não valem.
    with pytest.raises(api.ExclusoesNaoReaplicadas):
        _concluir(banco, A, _recibo(banco, chaves, B, _em_curso(banco, A)))
    with pytest.raises(api.ExclusoesNaoReaplicadas):
        _concluir(banco, A, None)  # type: ignore[arg-type]
    with pytest.raises(TypeError):
        ExclusoesReaplicadas(A, uuid4(), 0, 0)

    # Item ainda desconhecido pela restauração: a conta fica presa.
    with pytest.raises(api.ReconciliacaoPendente) as erro:
        _concluir(banco, A, _recibo(banco, chaves, A))
    assert erro.value.pendentes == 1
    assert registro.operacao_id.hex not in str(erro.value)
    assert _travada(banco, A) is True

    # Reconciliado (a leitura acha o efeito), a conta é liberada.
    c.provedor.efeitos[f"fz-{registro.operacao_id.hex}"].append("externo-0001")
    ciclos(c.despachante, banco, c.relogio, A, voltas=3)
    assert _estado(banco, A, registro)[0] == EstadoDaOperacao.ACEITA
    resumo = _concluir(banco, A, _recibo(banco, chaves, A))
    assert (resumo.conta, resumo.escaladas, resumo.exclusoes_reaplicadas) == (A, 0, 0)
    assert _travada(banco, A) is False
    with transacao(banco, A, somente_leitura=True) as tx:
        assert api.situacao_da_restauracao(tx) == api.SituacaoDaRestauracao(False, 0, 0)
    assert c.provedor.executadas() == []


def test_recibo_de_outra_restauracao_nao_libera_a_conta(
    banco: Engine, engine_admin: Engine, chaves: dict[str, Any]
) -> None:
    c = cena(chaves)
    _iniciar(banco, A, c.relogio())
    antigo = _recibo(banco, chaves, A)
    fotografar(engine_admin)  # backup feito com a primeira restauração ainda em curso
    _concluir(banco, A, antigo)

    # Segunda restauração da mesma conta: o recibo da primeira não vale mais.
    _iniciar(banco, A, c.relogio())
    with pytest.raises(api.ExclusoesNaoReaplicadas, match="outra restauração"):
        _concluir(banco, A, antigo)
    assert _travada(banco, A) is True
    _concluir(banco, A, _recibo(banco, chaves, A))

    # Restore para um ponto em que a trava já existia: repetir o início (o runbook manda) troca o
    # id da restauração, e o recibo tirado antes do restore também não vale.
    restaurar(engine_admin)
    assert _em_curso(banco, A) == antigo.restauracao
    assert _iniciar(banco, A, c.relogio()) == 0
    with pytest.raises(api.ExclusoesNaoReaplicadas):
        _concluir(banco, A, antigo)
    assert _travada(banco, A) is True


def test_concluir_ensina_ao_banco_a_geracao_do_diario(
    banco: Engine, engine_admin: Engine, chaves: dict[str, Any]
) -> None:
    c = cena(chaves)

    def geracao(conta: str) -> UUID | None:
        with transacao(banco, conta, somente_leitura=True) as tx:
            return api.geracao_do_diario(tx)

    with transacao(banco, A) as tx:
        api.alinhar_marca(tx, 7)
    assert geracao(A) is None
    fotografar(engine_admin)
    _iniciar(banco, A, c.relogio())
    restauracao = _em_curso(banco, A)
    assert geracao(A) is None  # até liberar, este banco não publica exclusão
    _concluir(banco, A, _recibo(banco, chaves, A))
    assert (geracao(A), geracao(B)) == (restauracao, None)
    with transacao(banco, A) as tx:
        assert api.marca_do_banco(tx) == 7  # a marca não muda aqui
    restaurar(engine_admin)
    assert geracao(A) is None  # o banco que volta no tempo volta também na geração


def test_o_banco_nao_deixa_item_da_restauracao_voltar_a_sair(
    banco: Engine, engine_admin: Engine, chaves: dict[str, Any]
) -> None:
    c = cena(chaves)
    registro = registrar(banco, chaves[A], A, destinatario=uuid4())
    _iniciar(banco, A, c.relogio())

    volta = (
        "UPDATE core.efeitos_operacao SET estado = 'pendente', prazo_de_reconciliacao = NULL, "
        "motivo = NULL WHERE id = :i"
    )
    with pytest.raises(IntegrityError, match="efeitos_operacao_da_restauracao_ck"):
        como_administrador(engine_admin, volta, i=registro.operacao_id)

    # O marcador fica depois de resolvido: a regra não depende do motivo, que muda.
    c.provedor.efeitos[f"fz-{registro.operacao_id.hex}"].append("externo-0001")
    ciclos(c.despachante, banco, c.relogio, A, voltas=3)
    assert _estado(banco, A, registro) == (EstadoDaOperacao.ACEITA, None)
    assert contar(engine_admin, "SELECT count(*) FROM core.efeitos_operacao WHERE da_restauracao")


def test_restaurar_uma_conta_nao_suspende_nem_marca_a_outra(
    banco: Engine, chaves: dict[str, Any]
) -> None:
    c = cena(chaves)
    da_a = registrar(banco, chaves[A], A, destinatario=uuid4())
    da_b = registrar(banco, chaves[B], B, destinatario=uuid4())

    assert _iniciar(banco, A, c.relogio()) == 1
    assert _travada(banco, A) is True
    assert _travada(banco, B) is False
    assert _estado(banco, B, da_b)[0] == EstadoDaOperacao.PENDENTE

    ciclos(c.despachante, banco, c.relogio, A, B, voltas=3)
    assert c.provedor.executadas() == [da_b.operacao_id]  # só a conta B enviou
    assert _estado(banco, B, da_b)[0] == EstadoDaOperacao.ACEITA
    assert _estado(banco, A, da_a) == (EstadoDaOperacao.DESCONHECIDA, "restauracao")


def test_data_da_restauracao_precisa_ser_utc(banco: Engine, chaves: dict[str, Any]) -> None:
    sem_fuso = datetime(2027, 1, 4, 12, 0)
    with pytest.raises(ValueError, match="UTC"), transacao(banco, A) as tx:
        api.iniciar_restauracao(tx, agora=sem_fuso, limites=limites())
    com_fuso = datetime(2027, 1, 4, 12, 0, tzinfo=UTC)
    assert _iniciar(banco, A, com_fuso) == 0


# -- marca do banco (#137, B2) -----------------------------------------------------------------


def _volta(c: Any, banco: Engine, marcas: dict[str, int]) -> int:
    """Uma volta do worker com a marca guardada fora, como o `bootstrap/` faz."""
    with transacao(banco, A) as tx:
        tentativas = c.despachante.admitir(tx, marca_externa=marcas.get(A, 0))
    entregar(c.despachante, banco, A)
    marcas[A] = max([marcas.get(A, 0), *(t.marca for t in tentativas)])
    for item in tentativas:
        concluir(c.despachante, banco, A, item, c.despachante.executar(item))
    return len(tentativas)


def test_banco_que_voltou_no_tempo_nao_envia_sem_ninguem_iniciar_a_restauracao(
    banco: Engine, engine_admin: Engine, chaves: dict[str, Any]
) -> None:
    c = cena(chaves)
    marcas: dict[str, int] = {}
    registro = registrar(banco, chaves[A], A)
    fotografar(engine_admin)
    assert _volta(c, banco, marcas) == 1
    assert marcas[A] == 1
    restaurar(engine_admin)  # o passo da suspensão é pulado
    assert _estado(banco, A, registro)[0] == EstadoDaOperacao.PENDENTE

    for _ in range(3):
        assert _volta(c, banco, marcas) == 0

    assert c.provedor.executadas() == [registro.operacao_id]
    assert _estado(banco, A, registro)[0] == EstadoDaOperacao.PENDENTE
    assert MotivoDoAlerta.MARCA_DIVERGENTE in [a.motivo for a in c.alertas]

    # O ritual: suspender, ler no provedor, liberar. A liberação alcança a marca de fora.
    _iniciar(banco, A, c.relogio())
    assert _volta(c, banco, marcas) == 1  # só a leitura
    assert _estado(banco, A, registro)[0] == EstadoDaOperacao.ACEITA
    recibo = _recibo(banco, chaves, A)
    with transacao(banco, A) as tx:
        api.concluir_restauracao(tx, recibo)
        assert api.alinhar_marca(tx, marcas[A]) == 1

    novo = registrar(banco, chaves[A], A)
    assert _volta(c, banco, marcas) == 1
    assert c.provedor.executadas() == [registro.operacao_id, novo.operacao_id]
    assert marcas[A] == 2


def test_sem_registro_de_fora_so_envia_quem_nunca_enviou(
    banco: Engine, chaves: dict[str, Any]
) -> None:
    c = cena(chaves)
    registrar(banco, chaves[A], A)

    def admitidas() -> int:
        with transacao(banco, A) as tx:
            feitas = c.despachante.admitir(tx, marca_externa=api.SEM_REGISTRO_DA_MARCA)
        return len(feitas)

    with transacao(banco, A) as tx:
        assert api.alinhar_marca(tx, 5) == 5
        assert api.alinhar_marca(tx, 3) == 5  # nunca diminui
    assert admitidas() == 0
    with transacao(banco, A, somente_leitura=True) as tx:
        assert api.marca_do_banco(tx) == 5


def test_registro_ilegivel_nao_envia_nem_de_banco_sem_envio(
    banco: Engine, chaves: dict[str, Any]
) -> None:
    c = cena(chaves)
    registrar(banco, chaves[A], A)

    with transacao(banco, A) as tx:
        assert c.despachante.admitir(tx, marca_externa=api.REGISTRO_DA_MARCA_ILEGIVEL) == []
    with transacao(banco, A, somente_leitura=True) as tx:
        assert api.marca_do_banco(tx) == 0
