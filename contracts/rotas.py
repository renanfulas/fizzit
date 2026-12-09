"""Rotas de entrada: de uma origem autenticada à conta e ao canal dela. Versão: v1.

Decisões: ADR-52 (roteamento por vínculo com geração), ADR-57 (quarentena de conta desconhecida),
ADR-59 (uma célula e vínculos fixos na F0), ADR-71 (namespace da origem autenticada) e ADR-81
(plano de controle em ``controle/``, lido pelo core só por este contrato).

O plano de controle (``controle/``) implementa ``DiretorioDeRotas`` e ``CadastroDeVinculos``; o
core (``core/entrada``) consome só ``DiretorioDeRotas``, ligado pelo ``bootstrap/``. Um vínculo
liga uma origem autenticada (o namespace em que a entrada foi autenticada e a conexão no provedor)
a um canal configurado de uma conta, numa célula.

Regras do v1:

- O diretório não guarda conversa, pedido nem cliente: os modelos deste módulo só têm campos das
  classes ``publica`` e ``interna`` (``CLASSES_DO_DIRETORIO``). A origem nunca carrega telefone,
  nome, texto de mensagem nem o número exibido do canal; a conexão é o id que o provedor dá à
  caixa ou ao número (por exemplo o id da inbox), não o número em si.
- Uma célula e vínculos fixos (F0, ADR-59): o vínculo nasce com ``geracao`` 1, não troca de conta
  nem de canal (``ReatribuicaoDesabilitada``) e a validade da rota não é verificada. Troca de
  vínculo, várias células e validade entram com o ensaio do protocolo da ADR-52, numa versão nova.
- Resolução determinística e sem efeito: a mesma origem no mesmo diretório dá o mesmo resultado.
- Origem sem vínculo é ``ContaDesconhecida``, um resultado e não um erro: quem consome leva a
  entrada à quarentena (ADR-57). Conta padrão não existe.
- Nunca devolve dado de outra conta: o resultado traz a própria origem consultada e só a conta e o
  canal vinculados a ela.
- Origem igual é igual byte a byte: comparação byte a byte, sem normalização nem collation; a
  unicidade de ``(namespace, conexao)`` é exata. ``inbox-0001`` e ``INBOX-0001`` são origens
  diferentes, e o resultado sempre traz a origem exatamente como foi consultada.
- Autenticar a origem é de quem consome, antes de chamar o diretório (ADR-71). O diretório recusa
  com ``OrigemNaoAutenticada`` o que não chega como ``OrigemAutenticada`` (tipo exato; o modelo
  não aceita subclasse).
- A separação entre consulta e comando é só de tipo: o ``bootstrap/`` entrega ao core uma visão
  que só tem ``resolver``, nunca o objeto que também tem ``vincular`` (a C0.4c testa que o objeto
  recebido por ``core/entrada`` não tem ``vincular``).
- Log: os modelos usam ``hide_input_in_errors``, e o ``ValidationError`` deles não repete o valor
  recebido; mesmo assim, quem consome não loga ``str(ValidationError)`` de entrada de provedor
  nem a origem crua fora destes modelos (ADR-85).
- Alerta: ``conexao`` é id de inbox ou de conexão. Nunca telefone, ``wa_id``, e-mail ou qualquer
  identidade do cliente; o tipo não consegue recusar todos esses formatos, e quem constrói a
  origem responde por isso.
"""

from __future__ import annotations

from typing import Annotated, Any, Literal, Protocol, Self, runtime_checkable

from pydantic import ConfigDict, Field, model_validator

from contracts.canal import CanalRef
from contracts.classificacao import ClasseDeDado, classe
from contracts.conta import IdExterno, IdOpaco, TenantId
from contracts.modelo import ModeloImutavel

CLASSES_DO_DIRETORIO: frozenset[ClasseDeDado] = frozenset(
    {ClasseDeDado.PUBLICA, ClasseDeDado.INTERNA}
)
"""Classes de dado que o diretório de rotas pode guardar e devolver. Versão: v1."""

# Configuração dos modelos deste módulo: a de ``ModeloImutavel`` sem repetir a entrada no erro.
_SEM_ENTRADA_NO_ERRO = ConfigDict(frozen=True, extra="forbid", hide_input_in_errors=True)

# Geração do vínculo (ADR-52): inteiro estrito a partir de 1. Na F0 é sempre 1.
Geracao = Annotated[int, Field(strict=True, ge=1, le=2**63 - 1)]


# ---------------------------------------------------------------------------------------------
# Erros
# ---------------------------------------------------------------------------------------------


class ErroDeRota(Exception):
    """Base dos erros do contrato de rotas v1. A mensagem nunca carrega origem nem conta."""


class OrigemNaoAutenticada(ErroDeRota):
    """O valor recebido não é uma ``OrigemAutenticada``. Nada foi consultado nem guardado.

    A entrada que chegou sem autenticação é rejeitada por quem consome (ADR-71); não vai para a
    quarentena.
    """


class CanalInvalido(ErroDeRota):
    """O canal recebido por ``vincular`` não é um ``CanalRef`` válido. Nada mudou."""


class ReatribuicaoDesabilitada(ErroDeRota):
    """A origem já tem vínculo com outro canal ou outra conta. Nada mudou.

    Na F0 os vínculos são fixos (ADR-59); a troca só existe depois do ensaio da ADR-52.
    """


# ---------------------------------------------------------------------------------------------
# Origem e resultado
# ---------------------------------------------------------------------------------------------


class OrigemAutenticada(ModeloImutavel):
    """De onde veio uma entrada já autenticada por quem consome. Versão: v1.

    - ``namespace``: a fonte autenticada, nosso id para a instalação do provedor e o segredo com
      que a entrada foi conferida (por exemplo ``chatwoot:instalacao-0001``). Duas conexões de
      mesmo id em namespaces diferentes são origens diferentes (ADR-71).
    - ``conexao``: o id que o provedor dá à caixa ou ao número dentro do namespace (por exemplo o
      id da inbox). Nunca telefone, ``wa_id``, e-mail, nome ou texto.

    Imutável, comparável por valor exato (byte a byte, sem normalização) e sem campos extras;
    ``model_copy`` e ``model_construct`` revalidam. Não aceita subclasse: uma subclasse passaria
    no ``isinstance`` e, por ser outro tipo na igualdade, criaria um segundo vínculo para a mesma
    origem (``TypeError`` na definição). O tipo não prova a autenticação: quem o constrói afirma
    que conferiu a origem.
    """

    model_config = _SEM_ENTRADA_NO_ERRO

    namespace: Annotated[IdOpaco, classe(ClasseDeDado.INTERNA)]
    conexao: Annotated[IdExterno, classe(ClasseDeDado.INTERNA)]

    def __init_subclass__(cls, **kwargs: Any) -> None:
        raise TypeError("OrigemAutenticada não aceita subclasse")


class RotaResolvida(ModeloImutavel):
    """Vínculo de uma origem com a conta e o canal dela, numa célula. Versão: v1.

    Garantias:
    - ``origem`` é exatamente a origem consultada ou vinculada.
    - ``canal`` é da mesma conta de ``tenant_id``; conta diferente levanta ``ValidationError``.
    - ``vinculo`` é o id do vínculo, estável enquanto ele existir.
    - ``geracao`` vai para o envelope interno (ADR-52); na F0 é 1 e a validade não é aplicada.
    - ``celula`` é a célula que atende a conta; na F0 há uma só.
    """

    model_config = _SEM_ENTRADA_NO_ERRO

    tipo: Annotated[Literal["rota"], classe(ClasseDeDado.PUBLICA)] = "rota"
    origem: Annotated[OrigemAutenticada, classe(ClasseDeDado.INTERNA)]
    tenant_id: Annotated[TenantId, classe(ClasseDeDado.INTERNA)]
    canal: Annotated[CanalRef, classe(ClasseDeDado.INTERNA)]
    celula: Annotated[IdOpaco, classe(ClasseDeDado.INTERNA)]
    vinculo: Annotated[IdOpaco, classe(ClasseDeDado.INTERNA)]
    geracao: Annotated[Geracao, classe(ClasseDeDado.INTERNA)]

    @model_validator(mode="after")
    def _canal_da_conta(self) -> Self:
        if self.canal.tenant_id != self.tenant_id:
            raise ValueError("canal pertence a outra conta")
        return self


class ContaDesconhecida(ModeloImutavel):
    """A origem autenticada não tem vínculo: a entrada vai para a quarentena (ADR-57). Versão: v1.

    Não traz conta, canal nem palpite: só a origem consultada.
    """

    model_config = _SEM_ENTRADA_NO_ERRO

    tipo: Annotated[Literal["conta_desconhecida"], classe(ClasseDeDado.PUBLICA)] = (
        "conta_desconhecida"
    )
    origem: Annotated[OrigemAutenticada, classe(ClasseDeDado.INTERNA)]


ResultadoDaRota = Annotated[RotaResolvida | ContaDesconhecida, Field(discriminator="tipo")]
"""Resultado de ``DiretorioDeRotas.resolver``, distinguido pelo campo ``tipo``. Versão: v1."""


# ---------------------------------------------------------------------------------------------
# Portas
# ---------------------------------------------------------------------------------------------


@runtime_checkable
class DiretorioDeRotas(Protocol):
    """Porta de consulta das rotas, consumida por ``core/entrada``. Versão: v1.

    Só leitura (ADR-88): sem sessão, transação ou efeito. Responde da cópia de vínculos que a
    célula mantém; não faz rede nem consulta o plano de controle a cada mensagem (ADR-59). Como
    essa cópia é preenchida é da implementação e do ``bootstrap/``. O ``bootstrap/`` entrega ao
    core uma visão que só expõe ``resolver``; o objeto que também implementa
    ``CadastroDeVinculos`` não chega ao core.
    """

    def resolver(self, origem: OrigemAutenticada) -> RotaResolvida | ContaDesconhecida:
        """Conta, canal, célula, vínculo e geração da origem, ou ``ContaDesconhecida``.

        Garantias:
        1. ``origem`` que não é ``OrigemAutenticada`` válida: ``OrigemNaoAutenticada``, sem
           consulta.
        2. Origem vinculada: ``RotaResolvida`` com ``origem`` igual à consultada.
        3. Origem sem vínculo: ``ContaDesconhecida`` com a mesma origem; nunca conta padrão.
           A busca é exata, byte a byte, sem normalização nem collation: origem que difere só
           por maiúscula ou espaço Unicode não é a vinculada.
        4. Determinística: mesma origem, mesmo resultado, enquanto o vínculo não mudar (na F0
           não muda). Sem efeito; repetir não altera nada.
        """
        ...


@runtime_checkable
class CadastroDeVinculos(Protocol):
    """Porta de comando dos vínculos fixos, usada no provisionamento e nos testes. Versão: v1.

    Separada da consulta (ADR-88): o core não a recebe. Na F0 só cria vínculo; não troca, não
    apaga e não renova validade.

    ``vincular`` é atômico: duas chamadas concorrentes para a mesma origem com canais diferentes
    resultam em exatamente um sucesso e uma ``ReatribuicaoDesabilitada``; no banco, unicidade em
    ``(namespace, conexao)``, exata (sem collation que ignore maiúsculas).
    """

    def vincular(self, origem: OrigemAutenticada, canal: CanalRef) -> RotaResolvida:
        """Cria o vínculo fixo da origem com o canal da conta dele e devolve a rota.

        Garantias:
        1. ``origem`` que não é ``OrigemAutenticada`` válida: ``OrigemNaoAutenticada``; nada
           muda. ``canal`` que não é ``CanalRef`` válido: ``CanalInvalido``; nada muda.
        2. Origem sem vínculo: cria com ``geracao`` 1 na célula do diretório; a partir daí
           ``resolver(origem)`` devolve esta rota.
        3. Origem já vinculada ao mesmo canal: devolve a mesma rota, sem criar outra
           (idempotente).
        4. Origem já vinculada a outro canal, da mesma conta ou de outra:
           ``ReatribuicaoDesabilitada``; o vínculo anterior continua valendo.
        """
        ...
