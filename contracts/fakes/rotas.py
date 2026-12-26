"""Fake do contrato de rotas v1 e casos de contrato compartilhados. Contrato: rotas v1.

``DiretorioFalso`` cumpre ``DiretorioDeRotas`` e ``CadastroDeVinculos`` em memória, com uma célula
e vínculos fixos (F0, ADR-59), inclusive os erros. Serve para os testes de ``controle/`` e de
``core/entrada`` rodarem sem banco.

``casos_de_contrato`` devolve as verificações que valem para qualquer implementação das duas
portas juntas, no formato de ``contracts.fakes.canal.CasoDeContrato``; ``controle/`` roda a mesma
lista contra o fake e contra o diretório real. Cada caso recebe uma implementação vazia.
"""

from __future__ import annotations

import threading
import uuid
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any, Protocol

from pydantic import ValidationError

from contracts.canal import CanalRef
from contracts.fakes.canal import CasoDeContrato
from contracts.rotas import (
    CadastroDeVinculos,
    CanalInvalido,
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

    - A chave é a origem exata, comparada byte a byte, sem normalização.
    - Origem e canal recebidos são revalidados (tipo exato e ``model_validate`` do conteúdo): um
      valor forjado pelo ``model_construct`` cru do ``BaseModel`` é recusado com o erro tipado.
    - Ler e gravar um vínculo acontece sob uma trava: ``vincular`` concorrente na mesma origem com
      canais diferentes dá um sucesso e uma ``ReatribuicaoDesabilitada``.
    """

    vinculos: Iterable[tuple[OrigemAutenticada, CanalRef]] = ()
    celula: str = CELULA_PADRAO
    consultas: int = 0
    _rotas: dict[OrigemAutenticada, RotaResolvida] = field(default_factory=dict)
    _trava: threading.Lock = field(default_factory=threading.Lock, repr=False, compare=False)

    def __post_init__(self) -> None:
        for origem, canal in tuple(self.vinculos):
            self.vincular(origem, canal)

    def resolver(self, origem: OrigemAutenticada) -> RotaResolvida | ContaDesconhecida:
        conferida = _conferir_origem(origem)
        with self._trava:
            self.consultas += 1
            rota = self._rotas.get(conferida)
        if rota is None:
            return ContaDesconhecida(origem=conferida)
        return rota

    def vincular(self, origem: OrigemAutenticada, canal: CanalRef) -> RotaResolvida:
        conferida = _conferir_origem(origem)
        canal_conferido = _conferir_canal(canal)
        with self._trava:
            anterior = self._rotas.get(conferida)
            if anterior is not None:
                if anterior.canal != canal_conferido:
                    raise ReatribuicaoDesabilitada("vínculo fixo na F0")
                return anterior
            rota = RotaResolvida(
                origem=conferida,
                tenant_id=canal_conferido.tenant_id,
                canal=canal_conferido,
                celula=self.celula,
                vinculo=_id_do_vinculo(self.celula, conferida),
                geracao=1,
            )
            self._rotas[conferida] = rota
            return rota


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
        return CanalRef.model_validate(canal.model_dump())
    except ValidationError:
        raise CanalInvalido("canal inválido") from None


# ---------------------------------------------------------------------------------------------
# Casos de contrato
# ---------------------------------------------------------------------------------------------


class DiretorioComCadastro(DiretorioDeRotas, CadastroDeVinculos, Protocol):
    """Implementação das duas portas, como ``controle/`` e ``DiretorioFalso`` as oferecem."""


def _exigir(condicao: bool, mensagem: str) -> None:
    if not condicao:
        raise AssertionError(mensagem)


def _exigir_origem(saida: Any, consultada: OrigemAutenticada) -> None:
    """Todo resultado traz a origem exatamente como foi consultada."""
    _exigir(
        isinstance(saida, RotaResolvida | ContaDesconhecida),
        f"resultado fora do contrato: {saida!r}",
    )
    _exigir(saida.origem == consultada, "resultado com origem diferente da consultada")


def _tentar(acao: Any) -> Any:
    try:
        return acao()
    except ErroDeRota as erro:
        return erro


def casos_de_contrato() -> list[CasoDeContrato]:
    """Verificações das portas de rotas v1 que valem para qualquer implementação.

    Cada ``executar`` recebe uma implementação vazia (sem vínculos) das duas portas e usa contas
    fictícias ``conta-aaaaaaaaaaaaaaaag`` e ``conta-bbbbbbbbbbbbbbbbr``. Todo resultado precisa
    trazer a origem
    exatamente como foi consultada. Concorrência não entra aqui: o fake a testa nos testes dele, e
    a implementação com banco, nos aceites da C0.4c.
    """
    canal_a = CanalRef(tenant_id="conta-aaaaaaaaaaaaaaaag", id="canal-0001")
    outro_canal_a = CanalRef(tenant_id="conta-aaaaaaaaaaaaaaaag", id="canal-0002")
    canal_b = CanalRef(tenant_id="conta-bbbbbbbbbbbbbbbbr", id="canal-0001")
    origem_a = origem_ficticia("inbox-0001")
    origem_b = origem_ficticia("inbox-0002")

    def resolve(impl: DiretorioComCadastro) -> tuple[Any, Any]:
        criada = impl.vincular(origem_a, canal_a)
        return criada, impl.resolver(origem_a)

    def verificar_resolve(resultado: tuple[Any, Any]) -> None:
        criada, lida = resultado
        _exigir(isinstance(lida, RotaResolvida), f"esperava RotaResolvida, veio {lida!r}")
        _exigir(lida == criada, "resolver devolveu rota diferente da criada")
        _exigir_origem(criada, origem_a)
        _exigir_origem(lida, origem_a)
        _exigir(
            lida.tenant_id == "conta-aaaaaaaaaaaaaaaag" and lida.canal == canal_a,
            "conta ou canal errado",
        )
        _exigir(lida.geracao == 1, "vínculo fixo da F0 nasce com geração 1")

    def desconhecida(impl: DiretorioComCadastro) -> Any:
        impl.vincular(origem_a, canal_a)
        return impl.resolver(origem_b)

    def verificar_desconhecida(saida: Any) -> None:
        _exigir(
            saida == ContaDesconhecida(origem=origem_b), f"esperava conta desconhecida: {saida!r}"
        )

    def namespace(impl: DiretorioComCadastro) -> tuple[OrigemAutenticada, Any]:
        impl.vincular(origem_a, canal_a)
        consultada = origem_ficticia("inbox-0001", "chatwoot:instalacao-0002")
        return consultada, impl.resolver(consultada)

    def verificar_namespace(resultado: tuple[OrigemAutenticada, Any]) -> None:
        consultada, saida = resultado
        _exigir(isinstance(saida, ContaDesconhecida), f"namespace alheio resolveu: {saida!r}")
        _exigir_origem(saida, consultada)

    def exata(impl: DiretorioComCadastro) -> list[tuple[OrigemAutenticada, Any]]:
        impl.vincular(origem_a, canal_a)
        variantes = [
            origem_a,
            origem_ficticia("INBOX-0001"),
            origem_ficticia("Inbox-0001"),
            origem_ficticia("inbox-0001", NAMESPACE_PADRAO.upper()),
            origem_ficticia("inbox-0001", "Chatwoot:instalacao-0001"),
        ]
        return [(consultada, impl.resolver(consultada)) for consultada in variantes]

    def verificar_exata(resultados: list[tuple[OrigemAutenticada, Any]]) -> None:
        for consultada, saida in resultados:
            _exigir_origem(saida, consultada)
        (_, vinculada), *variantes = resultados
        _exigir(isinstance(vinculada, RotaResolvida), "origem vinculada não resolveu")
        for consultada, saida in variantes:
            _exigir(
                isinstance(saida, ContaDesconhecida),
                f"origem que difere só por maiúscula resolveu: {consultada!r}",
            )

    def deterministica(impl: DiretorioComCadastro) -> list[Any]:
        impl.vincular(origem_a, canal_a)
        return [impl.resolver(origem_a) for _ in range(3)] + [
            impl.resolver(origem_b) for _ in range(3)
        ]

    def verificar_deterministica(saidas: list[Any]) -> None:
        for saida in saidas[:3]:
            _exigir_origem(saida, origem_a)
        for saida in saidas[3:]:
            _exigir_origem(saida, origem_b)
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
        _exigir(
            rota_a.origem == origem_a and rota_a.tenant_id == "conta-aaaaaaaaaaaaaaaag",
            "conta A errada",
        )
        _exigir(
            rota_b.origem == origem_b and rota_b.tenant_id == "conta-bbbbbbbbbbbbbbbbr",
            "conta B errada",
        )
        _exigir(rota_a.canal.tenant_id == "conta-aaaaaaaaaaaaaaaag", "canal de outra conta em A")
        _exigir(rota_b.canal.tenant_id == "conta-bbbbbbbbbbbbbbbbr", "canal de outra conta em B")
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
        CasoDeContrato("comparação exata da origem", exata, verificar_exata),
        CasoDeContrato("resolução é determinística", deterministica, verificar_deterministica),
        CasoDeContrato("vincular repetido é idempotente", idempotente, verificar_idempotente),
        CasoDeContrato("reatribuição de vínculo desabilitada", reatribuir, verificar_reatribuir),
        CasoDeContrato("nunca devolve dado de outra conta", contas_isoladas, verificar_contas),
        CasoDeContrato(
            "recusa origem não autenticada", sem_autenticacao, verificar_sem_autenticacao
        ),
    ]
