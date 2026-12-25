"""Diretório de rotas de uma célula, com vínculos fixos (ADR-52, ADR-59, ADR-81).

Implementa `contracts.rotas.DiretorioDeRotas` e `contracts.rotas.CadastroDeVinculos` v1 sobre o
schema `controle` (`controle/esquema.py`).

- `resolver` responde só da cópia em memória dos vínculos da célula, carregada em lote na criação e
  renovada por `recarregar()`: nenhum comando SQL por mensagem (ADR-59).
- `vincular` grava numa transação curta e própria e só atualiza a cópia em memória depois do
  commit (ou, na reatribuição recusada, com o vínculo vencedor já confirmado). A autoridade é o
  banco: `INSERT ... ON CONFLICT (namespace, conexao) DO NOTHING` e, se a origem já existe, a
  linha vencedora é relida e comparada.
  Duas chamadas concorrentes de processos diferentes, com canais diferentes, dão um sucesso e uma
  `ReatribuicaoDesabilitada`, nunca `IntegrityError`.
- Conta com o prefixo reservado `quarentena-` é recusada com `ContaReservada` (um `CanalInvalido`).
- Mensagens de erro nunca trazem origem, conta nem canal.
"""

from __future__ import annotations

import re
import secrets
import threading
import uuid

from pydantic import ValidationError
from sqlalchemy import Engine, RowMapping, text

from contracts.canal import CanalRef
from contracts.conta import (
    ALFABETO_DO_ID_DE_CONTA,
    PREFIXO_DO_ID_DE_CONTA,
    verificador_do_id_de_conta,
)
from contracts.rotas import (
    CanalInvalido,
    ContaDesconhecida,
    OrigemAutenticada,
    OrigemNaoAutenticada,
    ReatribuicaoDesabilitada,
    RotaResolvida,
)
from controle.esquema import PREFIXO_RESERVADO

_FORMATO_CELULA = re.compile(r"[A-Za-z0-9._:-]{1,128}")


def gerar_id_de_conta() -> str:
    """Id de conta novo (ADR-105): 80 bits de gerador criptográfico e o verificador.

    Ninguém escolhe o id e ele nunca muda: a chave de dado da conta deriva dele.
    """
    corpo = "".join(secrets.choice(ALFABETO_DO_ID_DE_CONTA) for _ in range(16))
    return PREFIXO_DO_ID_DE_CONTA + corpo + verificador_do_id_de_conta(corpo)


class ContaReservada(CanalInvalido):
    """O canal é de uma conta com o prefixo reservado `quarentena-` (ADR-57). Nada mudou."""


class CelulaDivergente(ReatribuicaoDesabilitada):
    """A conta do canal já está em outra célula; troca de célula não existe na F0 (ADR-59)."""


def _conferir_origem(origem: object) -> OrigemAutenticada:
    if type(origem) is not OrigemAutenticada:
        raise OrigemNaoAutenticada("origem não autenticada")
    try:
        return OrigemAutenticada.model_validate(origem.model_dump())
    except ValidationError:
        raise OrigemNaoAutenticada("origem não autenticada") from None


def _conferir_canal(canal: object) -> CanalRef:
    if type(canal) is not CanalRef:
        raise CanalInvalido("canal inválido")
    try:
        conferido = CanalRef.model_validate(canal.model_dump())
    except ValidationError:
        raise CanalInvalido("canal inválido") from None
    if conferido.tenant_id.startswith(PREFIXO_RESERVADO):
        raise ContaReservada("conta reservada à quarentena")
    return conferido


_CARREGAR = text(
    "SELECT id, namespace, conexao, tenant_id, canal_id, celula, geracao "
    "FROM controle.vinculo WHERE celula = :celula"
)
_CONTAS_DA_CELULA = text(
    "SELECT tenant_id FROM controle.conta WHERE celula = :celula ORDER BY tenant_id"
)
_INSERIR_CELULA = text(
    "INSERT INTO controle.celula (id) VALUES (:celula) ON CONFLICT (id) DO NOTHING"
)
_INSERIR_CONTA = text(
    "INSERT INTO controle.conta (tenant_id, celula) VALUES (:conta, :celula) "
    "ON CONFLICT (tenant_id) DO NOTHING"
)
_CRIAR_CONTA = text(
    "INSERT INTO controle.conta (tenant_id, celula, apelido) VALUES (:conta, :celula, :apelido)"
)
_APELIDO_DA_CONTA = text("SELECT apelido FROM controle.conta WHERE tenant_id = :conta")
_CELULA_DA_CONTA = text("SELECT celula FROM controle.conta WHERE tenant_id = :conta")
_INSERIR_VINCULO = text(
    "INSERT INTO controle.vinculo (id, namespace, conexao, tenant_id, canal_id, celula, geracao) "
    "VALUES (:id, :namespace, :conexao, :conta, :canal, :celula, 1) "
    "ON CONFLICT (namespace, conexao) DO NOTHING "
    "RETURNING id, namespace, conexao, tenant_id, canal_id, celula, geracao"
)
_VINCULO_DA_ORIGEM = text(
    "SELECT id, namespace, conexao, tenant_id, canal_id, celula, geracao "
    "FROM controle.vinculo WHERE namespace = :namespace AND conexao = :conexao"
)


def _rota(linha: RowMapping, origem: OrigemAutenticada) -> RotaResolvida:
    return RotaResolvida(
        origem=origem,
        tenant_id=str(linha["tenant_id"]),
        canal=CanalRef(tenant_id=str(linha["tenant_id"]), id=str(linha["canal_id"])),
        celula=str(linha["celula"]),
        vinculo=str(linha["id"]),
        geracao=int(linha["geracao"]),
    )


class Diretorio:
    """`DiretorioDeRotas` e `CadastroDeVinculos` v1 de uma célula, sobre o schema `controle`.

    O `engine` é do papel `fizzit_controle` e esconde os parâmetros no erro
    (`hide_parameters=True`), porque o apelido vai como parâmetro. O `bootstrap/` entrega ao
    core só uma visão com `resolver`; este objeto, que também cadastra, fica no provisionamento.
    """

    def __init__(self, engine: Engine, *, celula: str) -> None:
        if not isinstance(celula, str) or not _FORMATO_CELULA.fullmatch(celula):
            raise ValueError("célula fora do formato de id opaco")
        self._engine = engine
        self._celula = celula
        self._trava = threading.Lock()
        self._rotas: dict[OrigemAutenticada, RotaResolvida] = {}
        self.recarregar()

    @property
    def celula(self) -> str:
        return self._celula

    def contas(self) -> list[str]:
        """Todas as contas da célula, lidas do banco: quem a restauração precisa suspender."""
        with self._engine.connect() as conexao:
            linhas = conexao.execute(_CONTAS_DA_CELULA, {"celula": self._celula}).scalars().all()
        return [str(conta) for conta in linhas]

    def criar_conta(self, *, apelido: str | None = None) -> str:
        """Cadastra uma conta nova na célula e devolve o id gerado (ADR-105).

        `apelido` é o nome legível para quem opera: até 80 caracteres visíveis, fora do id.
        """
        if apelido is not None and not (
            isinstance(apelido, str)
            and 0 < len(apelido) <= 80
            and apelido.isprintable()
            and apelido == apelido.strip()
        ):
            raise ValueError("apelido: de 1 a 80 caracteres visíveis, sem espaço nas bordas")
        parametros = {"conta": gerar_id_de_conta(), "celula": self._celula, "apelido": apelido}
        with self._engine.begin() as conexao:
            conexao.execute(_INSERIR_CELULA, parametros)
            conexao.execute(_CRIAR_CONTA, parametros)
        return str(parametros["conta"])

    def apelido(self, conta: str) -> str | None:
        """Apelido da conta, para a tela de quem opera. Não vai a log, trace nem métrica."""
        with self._engine.connect() as conexao:
            valor = conexao.execute(_APELIDO_DA_CONTA, {"conta": conta}).scalar_one_or_none()
        return None if valor is None else str(valor)

    def recarregar(self) -> None:
        """Renova em lote a cópia local dos vínculos da célula (uma consulta só)."""
        with self._engine.connect() as conexao:
            linhas = conexao.execute(_CARREGAR, {"celula": self._celula}).mappings().all()
        novas: dict[OrigemAutenticada, RotaResolvida] = {}
        for linha in linhas:
            origem = OrigemAutenticada(
                namespace=str(linha["namespace"]), conexao=str(linha["conexao"])
            )
            novas[origem] = _rota(linha, origem)
        with self._trava:
            self._rotas = novas

    def resolver(self, origem: OrigemAutenticada) -> RotaResolvida | ContaDesconhecida:
        """Rota da origem pela cópia local, ou `ContaDesconhecida`; nunca consulta o banco."""
        conferida = _conferir_origem(origem)
        with self._trava:
            rota = self._rotas.get(conferida)
        if rota is None:
            return ContaDesconhecida(origem=conferida)
        return rota

    def vincular(self, origem: OrigemAutenticada, canal: CanalRef) -> RotaResolvida:
        """Cria o vínculo fixo (geração 1) ou devolve o já existente com o mesmo canal."""
        conferida = _conferir_origem(origem)
        canal_conferido = _conferir_canal(canal)
        parametros = {
            "id": f"vinculo-{uuid.uuid4()}",
            "namespace": conferida.namespace,
            "conexao": conferida.conexao,
            "conta": canal_conferido.tenant_id,
            "canal": canal_conferido.id,
            "celula": self._celula,
        }
        vencedora: RotaResolvida | None = None
        try:
            with self._engine.begin() as conexao:
                conexao.execute(_INSERIR_CELULA, parametros)
                conexao.execute(_INSERIR_CONTA, parametros)
                celula_da_conta = conexao.execute(_CELULA_DA_CONTA, parametros).scalar_one()
                if celula_da_conta != self._celula:
                    raise CelulaDivergente("a conta está em outra célula")
                linha = conexao.execute(_INSERIR_VINCULO, parametros).mappings().first()
                if linha is None:
                    # Outra chamada (talvez de outro processo) venceu: em READ COMMITTED, esta
                    # leitura vê o vínculo que ela confirmou.
                    linha = conexao.execute(_VINCULO_DA_ORIGEM, parametros).mappings().one()
                    vencedora = _rota(linha, conferida)
                rota = _rota(linha, conferida)
                if rota.canal != canal_conferido or rota.celula != self._celula:
                    # Levantada dentro da transação: a conta e a célula inseridas acima são
                    # desfeitas.
                    raise ReatribuicaoDesabilitada("vínculo fixo na F0")
        except ReatribuicaoDesabilitada:
            # O vínculo vencedor já estava confirmado por outra transação: a cópia local o aprende.
            if vencedora is not None:
                self._guardar(conferida, vencedora)
            raise
        # Só depois do commit: um commit que falha não deixa na cópia local rota que não existe.
        self._guardar(conferida, rota)
        return rota

    def _guardar(self, origem: OrigemAutenticada, rota: RotaResolvida) -> None:
        if rota.celula == self._celula:
            with self._trava:
                self._rotas[origem] = rota
