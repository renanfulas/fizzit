"""Fake do contrato de rotas v1 e casos de contrato compartilhados. Contrato: rotas v1.

``DiretorioFalso`` cumpre ``DiretorioDeRotas`` e ``CadastroDeVinculos`` em memória, com uma célula
e vínculos fixos (F0, ADR-59), inclusive os erros. Serve para os testes de ``controle/`` e de
``core/entrada`` rodarem sem banco.

``casos_de_contrato`` devolve as verificações que valem para qualquer implementação das duas
portas juntas, no formato de ``contracts.fakes.canal.CasoDeContrato``; ``controle/`` roda a mesma
lista contra o fake e contra o diretório real. Cada caso recebe uma implementação vazia.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any, Protocol

from contracts.canal import CanalRef
from contracts.fakes.canal import CasoDeContrato
from contracts.rotas import (
    CadastroDeVinculos,
    ContaDesconhecida,
    DiretorioDeRotas,
    ErroDeRota,
    OrigemAutenticada,
    OrigemNaoAutenticada,
    ReatribuicaoDesabilitada,
    RotaResolvida,
)

_ESPACO_DOS_IDS = uuid.UUID("3a7c1e5b-9d2f-4e6a-8b0c-1f3e5d7a9c2b")
CELULA_PADRAO = "celula-0001"
NAMESPACE_PADRAO = "chatwoot:instalacao-0001"


def origem_ficticia(
    conexao: str = "inbox-0001", namespace: str = NAMESPACE_PADRAO
) -> OrigemAutenticada:
    """Origem autenticada fictícia: uma inbox de uma instalação de teste."""
    return OrigemAutenticada(namespace=namespace, conexao=conexao)


def _id_do_vinculo(celula: str, origem: OrigemAutenticada) -> str:
    chave = f"{celula}/{origem.namespace}/{origem.conexao}"
    return f"vinculo-{uuid.uuid5(_ESPACO_DOS_IDS, chave)}"


@dataclass
class DiretorioFalso:
    """``DiretorioDeRotas`` e ``CadastroDeVinculos`` v1 em memória, com uma célula.

    ``vinculos`` cria os vínculos iniciais pela mesma regra de ``vincular`` (par repetido com
    outro canal levanta ``ReatribuicaoDesabilitada``). Ids de vínculo são determinísticos: a mesma
    célula e a mesma origem dão o mesmo id. ``consultas`` conta as chamadas a ``resolver``.
    """

    vinculos: Iterable[tuple[OrigemAutenticada, CanalRef]] = ()
    celula: str = CELULA_PADRAO
    consultas: int = 0
    _rotas: dict[OrigemAutenticada, RotaResolvida] = field(default_factory=dict)

    def __post_init__(self) -> None:
        for origem, canal in tuple(self.vinculos):
            self.vincular(origem, canal)

    def resolver(self, origem: OrigemAutenticada) -> RotaResolvida | ContaDesconhecida:
        if not isinstance(origem, OrigemAutenticada):
            raise OrigemNaoAutenticada("origem não autenticada")
        self.consultas += 1
        rota = self._rotas.get(origem)
        if rota is None:
            return ContaDesconhecida(origem=origem)
        return rota

    def vincular(self, origem: OrigemAutenticada, canal: CanalRef) -> RotaResolvida:
        if not isinstance(origem, OrigemAutenticada):
            raise OrigemNaoAutenticada("origem não autenticada")
        anterior = self._rotas.get(origem)
        if anterior is not None:
            if anterior.canal != canal:
                raise ReatribuicaoDesabilitada("vínculo fixo na F0")
            return anterior
        rota = RotaResolvida(
            origem=origem,
            tenant_id=canal.tenant_id,
            canal=canal,
            celula=self.celula,
            vinculo=_id_do_vinculo(self.celula, origem),
            geracao=1,
        )
        self._rotas[origem] = rota
        return rota


# ---------------------------------------------------------------------------------------------
# Casos de contrato
# ---------------------------------------------------------------------------------------------


class DiretorioComCadastro(DiretorioDeRotas, CadastroDeVinculos, Protocol):
    """Implementação das duas portas, como ``controle/`` e ``DiretorioFalso`` as oferecem."""


def _exigir(condicao: bool, mensagem: str) -> None:
    if not condicao:
        raise AssertionError(mensagem)


def _tentar(acao: Any) -> Any:
    try:
        return acao()
    except ErroDeRota as erro:
        return erro


def casos_de_contrato() -> list[CasoDeContrato]:
    """Verificações das portas de rotas v1 que valem para qualquer implementação.

    Cada ``executar`` recebe uma implementação vazia (sem vínculos) das duas portas e usa contas
    fictícias ``empresa-aaaa`` e ``empresa-bbbb``.
    """
    canal_a = CanalRef(tenant_id="empresa-aaaa", id="canal-0001")
    outro_canal_a = CanalRef(tenant_id="empresa-aaaa", id="canal-0002")
    canal_b = CanalRef(tenant_id="empresa-bbbb", id="canal-0001")
    origem_a = origem_ficticia("inbox-0001")
    origem_b = origem_ficticia("inbox-0002")

    def resolve(impl: DiretorioComCadastro) -> tuple[Any, Any]:
        criada = impl.vincular(origem_a, canal_a)
        return criada, impl.resolver(origem_a)

    def verificar_resolve(resultado: tuple[Any, Any]) -> None:
        criada, lida = resultado
        _exigir(isinstance(lida, RotaResolvida), f"esperava RotaResolvida, veio {lida!r}")
        _exigir(lida == criada, "resolver devolveu rota diferente da criada")
        _exigir(lida.origem == origem_a, "rota com outra origem")
        _exigir(lida.tenant_id == "empresa-aaaa" and lida.canal == canal_a, "conta ou canal errado")
        _exigir(lida.geracao == 1, "vínculo fixo da F0 nasce com geração 1")

    def desconhecida(impl: DiretorioComCadastro) -> Any:
        impl.vincular(origem_a, canal_a)
        return impl.resolver(origem_b)

    def verificar_desconhecida(saida: Any) -> None:
        _exigir(
            saida == ContaDesconhecida(origem=origem_b), f"esperava conta desconhecida: {saida!r}"
        )

    def namespace(impl: DiretorioComCadastro) -> Any:
        impl.vincular(origem_a, canal_a)
        return impl.resolver(origem_ficticia("inbox-0001", "chatwoot:instalacao-0002"))

    def verificar_namespace(saida: Any) -> None:
        _exigir(isinstance(saida, ContaDesconhecida), f"namespace alheio resolveu: {saida!r}")

    def deterministica(impl: DiretorioComCadastro) -> list[Any]:
        impl.vincular(origem_a, canal_a)
        return [impl.resolver(origem_a) for _ in range(3)] + [
            impl.resolver(origem_b) for _ in range(3)
        ]

    def verificar_deterministica(saidas: list[Any]) -> None:
        _exigir(len(set(saidas[:3])) == 1 and len(set(saidas[3:])) == 1, "resultado mudou")

    def idempotente(impl: DiretorioComCadastro) -> tuple[Any, Any]:
        return impl.vincular(origem_a, canal_a), impl.vincular(origem_a, canal_a)

    def verificar_idempotente(resultado: tuple[Any, Any]) -> None:
        primeira, segunda = resultado
        _exigir(primeira == segunda, "vincular repetido criou outra rota")

    def reatribuir(impl: DiretorioComCadastro) -> tuple[Any, Any, Any]:
        criada = impl.vincular(origem_a, canal_a)
        outra_conta = _tentar(lambda: impl.vincular(origem_a, canal_b))
        outro_canal = _tentar(lambda: impl.vincular(origem_a, outro_canal_a))
        return criada, (outra_conta, outro_canal), impl.resolver(origem_a)

    def verificar_reatribuir(resultado: tuple[Any, Any, Any]) -> None:
        criada, erros, depois = resultado
        for erro in erros:
            _exigir(isinstance(erro, ReatribuicaoDesabilitada), f"reatribuição aceita: {erro!r}")
        _exigir(depois == criada, "reatribuição recusada mudou o vínculo")

    def contas_isoladas(impl: DiretorioComCadastro) -> tuple[Any, Any]:
        impl.vincular(origem_a, canal_a)
        impl.vincular(origem_b, canal_b)
        return impl.resolver(origem_a), impl.resolver(origem_b)

    def verificar_contas(resultado: tuple[Any, Any]) -> None:
        rota_a, rota_b = resultado
        _exigir(rota_a.origem == origem_a and rota_a.tenant_id == "empresa-aaaa", "conta A errada")
        _exigir(rota_b.origem == origem_b and rota_b.tenant_id == "empresa-bbbb", "conta B errada")
        _exigir(rota_a.canal.tenant_id == "empresa-aaaa", "canal de outra conta em A")
        _exigir(rota_b.canal.tenant_id == "empresa-bbbb", "canal de outra conta em B")
        _exigir(rota_a.vinculo != rota_b.vinculo, "duas origens com o mesmo vínculo")

    def sem_autenticacao(impl: DiretorioComCadastro) -> tuple[Any, Any, Any]:
        crua: Any = origem_a.model_dump()
        return (
            _tentar(lambda: impl.resolver(crua)),
            _tentar(lambda: impl.vincular(crua, canal_a)),
            impl.resolver(origem_a),
        )

    def verificar_sem_autenticacao(resultado: tuple[Any, Any, Any]) -> None:
        resolver, vincular, depois = resultado
        for saida in (resolver, vincular):
            _exigir(isinstance(saida, OrigemNaoAutenticada), f"origem crua aceita: {saida!r}")
        _exigir(isinstance(depois, ContaDesconhecida), "origem crua criou vínculo")

    return [
        CasoDeContrato("resolve a conta da origem vinculada", resolve, verificar_resolve),
        CasoDeContrato(
            "origem sem vínculo é conta desconhecida", desconhecida, verificar_desconhecida
        ),
        CasoDeContrato("namespace separa origens de mesmo id", namespace, verificar_namespace),
        CasoDeContrato("resolução é determinística", deterministica, verificar_deterministica),
        CasoDeContrato("vincular repetido é idempotente", idempotente, verificar_idempotente),
        CasoDeContrato("reatribuição de vínculo desabilitada", reatribuir, verificar_reatribuir),
        CasoDeContrato("nunca devolve dado de outra conta", contas_isoladas, verificar_contas),
        CasoDeContrato(
            "recusa origem não autenticada", sem_autenticacao, verificar_sem_autenticacao
        ),
    ]
