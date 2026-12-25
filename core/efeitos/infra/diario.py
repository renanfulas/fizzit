"""Diário de exclusões: fora do banco restaurável, só de acréscimo, pseudonimizado e cifrado
(ADR-60, ADR-53).

Restaurar o banco a um ponto anterior a uma exclusão traria de volta o dado apagado. O que impede
isso é um registro que **não volta no restore**: o diário mora em armazenamento de objetos de outra
conta (ADR-65), atrás da porta `DiarioDeExclusoes`, e é reaplicado antes de liberar a conta.

O que o diário guarda por exclusão (`EntradaDeExclusao`): conta, tipo, referência e data. A
referência é um HMAC com a chave de índice da conta (`pseudonimizar`). Nunca o dado apagado. Cada
entrada sai cifrada com a chave da conta, com conta e id no dado associado, então uma entrada
copiada para outro diário, outra conta ou outro id não abre.

**Exclusão da conta inteira fica recusada** (`registrar_exclusao(tipo="conta")` levanta
`ExclusaoDeContaInteiraRecusada`) até a issue #134: a ADR-60 pede só o id da conta, mas a entrada
seria selada com a chave da própria conta, e a exclusão da conta apaga essa chave (ADR-11), então
ela não abriria mais. Para o diário provar uma exclusão de conta num cofre restaurado, esse registro
precisa de um selo com chave de instalação, decisão da tarefa de exclusão de conta.

Este módulo **não importa banco**: o diário não pode depender do que o restore devolve. Rede (o
armazenamento do diário) nunca fica dentro de transação (ADR-89): `registrar_exclusao` e
`reaplicar_exclusoes` rodam fora dela; a reaplicação entrega cada entrada a um callback que o
`bootstrap/` liga a uma transação curta da conta. Nada aqui loga.

**Geração (#137).** Depois de um restore ainda pode chegar ao diário uma exclusão publicada pelo
banco antigo, que o banco restaurado não tem. A reaplicação termina fechando o diário para as
gerações anteriores à restauração, num passo atômico com o acréscimo: ou a exclusão entra antes e é
reaplicada, ou é recusada (`GeracaoEncerrada`) a quem publica. Nenhuma entra sem ser reaplicada.
"""

from __future__ import annotations

import hashlib
import hmac
import json
from collections.abc import Callable, Sequence
from datetime import datetime
from typing import Protocol
from uuid import UUID

from core.base.api import (
    ChaveDaConta,
    CifraIlegivel,
    chave_do_indice,
    cifrar,
    decifrar,
    novo_id,
)
from core.efeitos.dominio.restauracao import (
    TIPO,
    TIPO_CONTA_INTEIRA,
    DiarioIlegivel,
    DiarioIndisponivel,
    EntradaDeExclusao,
    EntradaSelada,
    ExclusaoDeContaInteiraRecusada,
    ExclusoesReaplicadas,
    GeracaoEncerrada,
    _recibo,
)
from core.observabilidade.api import iniciar_span

TAMANHO_DO_LOTE = 100
"""Quantas entradas a reaplicação lê do armazenamento por chamada."""

_SEPARADOR = b"\x1f"
_PREFIXO_DO_HMAC = b"fizzit/diario-de-exclusoes/v1"
_PREFIXO_DO_ASSOCIADO = b"core.efeitos_diario"
MAXIMO_DO_IDENTIFICADOR = 512


class DiarioDeExclusoes(Protocol):
    """Porta do armazenamento do diário, ligada pelo `bootstrap/` (adaptador de objetos, outra
    conta, versionamento e retenção imutável; o adaptador real depende da instância da ADR-101).

    **Só de acréscimo:** a porta não tem como alterar nem apagar uma entrada, e um adaptador não
    pode oferecê-lo. Todo método pode levantar `DiarioIndisponivel`; qualquer outra exceção, fora
    `GeracaoEncerrada` em `acrescentar` e `fechar`, é tratada como indisponibilidade pelo chamador.
    As posições vão de 1 em diante, sem lacuna, por conta. Cada conta lê só o próprio diário.

    `acrescentar` e `fechar` da mesma conta são atômicos entre si (por exemplo, disputando a mesma
    próxima posição com gravação condicional): quem perde vê o resultado de quem ganhou.
    """

    def acrescentar(self, conta: str, id: UUID, selado: bytes, *, geracao: UUID | None) -> int:
        """Acrescenta ao fim e devolve a posição. Idempotente por `(conta, id)`: repetir um id já
        gravado devolve a posição que ele já tem, em qualquer geração, e **não** substitui o
        conteúdo. Id novo com `geracao` diferente da vigente (`None` antes do primeiro `fechar`)
        levanta `GeracaoEncerrada` e nada é gravado."""
        ...

    def ler(self, conta: str, *, depois_de: int, limite: int) -> Sequence[EntradaSelada]:
        """Até `limite` entradas com posição maior que `depois_de`, em ordem."""
        ...

    def geracao(self, conta: str) -> UUID | None:
        """A geração vigente; `None` antes do primeiro `fechar`."""
        ...

    def fechar(self, conta: str, *, ate: int, anterior: UUID | None, geracao: UUID) -> int:
        """Torna `geracao` a vigente **só se** a vigente ainda é `anterior` e a última entrada está
        na posição `ate` (0 com o diário vazio), e devolve a posição da última entrada. Se a posição
        é outra, nada muda. Repetir com a geração já vigente não muda nada. Levanta
        `GeracaoEncerrada` se a vigente não é `anterior` nem `geracao`, ou se `geracao` já foi
        vigente e foi superada: o diário nunca volta a uma geração. O adaptador guarda por isso
        todas as que já valeram (por exemplo, cada fechamento como mais um registro)."""
        ...


def _associado(conta: str, id: UUID) -> bytes:
    return _SEPARADOR.join((_PREFIXO_DO_ASSOCIADO, conta.encode(), str(id).encode()))


def pseudonimizar(chave: ChaveDaConta, tipo: str, identificador: str, *, versao: int = 1) -> str:
    """HMAC-SHA256 do identificador com a chave de índice da conta: `v<versao>:<64 hex>`.

    Determinístico por conta e por tipo: o módulo dono recomputa a referência de um identificador
    que ele ainda conhece (ou compara com o índice cego que ele já guarda) e acha a linha a
    apagar; ninguém recupera o identificador a partir da referência. Outra conta, outro tipo ou
    outra versão dão outro valor. Quem já mantém um índice cego do dado pode passar o próprio
    índice como `referencia` a `registrar_exclusao`, sem passar por aqui.
    """
    if type(tipo) is not str or not TIPO.fullmatch(tipo) or tipo == TIPO_CONTA_INTEIRA:
        raise ValueError("tipo fora do formato [a-z_] ou reservado à conta inteira")
    if (
        type(identificador) is not str
        or not identificador
        or len(identificador) > MAXIMO_DO_IDENTIFICADOR
    ):
        raise ValueError("identificador vazio ou longo demais")
    mensagem = _SEPARADOR.join((_PREFIXO_DO_HMAC, tipo.encode(), identificador.encode()))
    resumo = hmac.new(chave_do_indice(chave, versao=versao), mensagem, hashlib.sha256)
    return f"v{versao}:{resumo.hexdigest()}"


def selar_entrada(chave: ChaveDaConta, entrada: EntradaDeExclusao) -> bytes:
    """Serializa e cifra a entrada com a chave da conta, ligada à conta e ao id."""
    if entrada.conta != chave.conta:
        raise ValueError("a entrada é de outra conta")
    bruto = json.dumps(
        {
            "conta": entrada.conta,
            "em": entrada.em.isoformat(),
            "id": str(entrada.id),
            "referencia": entrada.referencia,
            "tipo": entrada.tipo,
        },
        sort_keys=True,
        separators=(",", ":"),
    ).encode()
    return cifrar(chave, bruto, associado=_associado(entrada.conta, entrada.id))


def abrir_entrada(chave: ChaveDaConta, selada: EntradaSelada) -> EntradaDeExclusao:
    """Abre a entrada ou levanta `DiarioIlegivel` (a mensagem nunca traz o cifrado)."""
    try:
        bruto = decifrar(chave, selada.selado, associado=_associado(chave.conta, selada.id))
        dados = json.loads(bruto)
        entrada = EntradaDeExclusao(
            id=UUID(dados["id"]),
            conta=dados["conta"],
            tipo=dados["tipo"],
            referencia=dados["referencia"],
            em=datetime.fromisoformat(dados["em"]),
        )
    except (CifraIlegivel, ValueError, KeyError, TypeError, AttributeError):
        raise DiarioIlegivel("entrada do diário não abre") from None
    if entrada.id != selada.id or entrada.conta != chave.conta:
        raise DiarioIlegivel("entrada do diário fora do lugar")
    return entrada


def registrar_exclusao(
    diario: DiarioDeExclusoes,
    chave: ChaveDaConta,
    *,
    tipo: str,
    em: datetime,
    geracao: UUID | None,
    identificador: str | None = None,
    referencia: str | None = None,
    id: UUID | None = None,
) -> EntradaDeExclusao:
    """Cifra e acrescenta ao diário a exclusão de um dado da conta, **fora de transação**.

    O fluxo da exclusão grava a intenção na outbox, na mesma transação que apaga o dado, e a
    publicação no diário é o efeito dela (ADR-60: a exclusão só é dada como concluída depois de
    publicada). Passe o `identificador` (vira HMAC aqui) **ou** a `referencia` já pseudonimizada.
    Repetir o mesmo `id` não duplica a entrada. `tipo="conta"` (conta inteira) é recusado com
    `ExclusaoDeContaInteiraRecusada` até a issue #134.

    `geracao` é a do banco de quem publica (`geracao_do_diario(tx)`). Se o diário já está noutra,
    levanta `GeracaoEncerrada`: a exclusão não foi registrada e não pode ser dada como concluída.
    """
    if tipo == TIPO_CONTA_INTEIRA:
        raise ExclusaoDeContaInteiraRecusada(
            "a exclusão da conta inteira não entra no diário até a issue #134"
        )
    if (identificador is None) == (referencia is None):
        raise ValueError("informe o identificador ou a referência, só um dos dois")
    if identificador is not None:
        referencia = pseudonimizar(chave, tipo, identificador)
    entrada = EntradaDeExclusao(
        id=id if id is not None else novo_id(),
        conta=chave.conta,
        tipo=tipo,
        referencia=referencia,
        em=em,
    )
    selado = selar_entrada(chave, entrada)
    try:
        diario.acrescentar(chave.conta, entrada.id, selado, geracao=geracao)
    except GeracaoEncerrada:
        raise GeracaoEncerrada("o diário já está noutra geração") from None
    except Exception:  # noqa: BLE001 - qualquer falha do armazenamento é indisponibilidade
        raise DiarioIndisponivel("o diário não aceitou a entrada") from None
    return entrada


def reaplicar_exclusoes(
    diario: DiarioDeExclusoes,
    chave: ChaveDaConta,
    aplicar: Callable[[EntradaDeExclusao], None],
    *,
    restauracao: Callable[[], UUID],
) -> ExclusoesReaplicadas:
    """Lê o diário da conta do começo ao fim, entrega cada exclusão a `aplicar`, em ordem, e o
    fecha para bancos anteriores à restauração em curso, que `restauracao()` lê do banco
    (`restauracao_em_curso(tx)`), numa transação própria.

    A ordem importa: primeiro a geração vigente do diário, depois a restauração do banco. Se outra
    pessoa repetir o início e chegar antes ao fim, o fechamento desta levanta `GeracaoEncerrada`.

    Chamar fora de transação: a leitura é rede (ADR-89). `aplicar` abre a própria transação curta
    da conta (o `bootstrap/`) e é idempotente, então repetir a reaplicação inteira é seguro. Para
    na primeira falha, sem recibo: diário indisponível ou incoerente (`DiarioIndisponivel`),
    entrada que não abre ou lacuna na sequência (`DiarioIlegivel`), ou o erro de `aplicar` (por
    exemplo `TipoSemAplicador`). Termina só quando o diário aceita fechar na posição lida: se uma
    exclusão entrou depois da última leitura, ele não fecha, e ela é lida e reaplicada antes do
    recibo.
    """
    conta = chave.conta
    with iniciar_span(
        "efeitos.exclusoes_reaplicar",
        {"fizzit.modulo": "efeitos", "fizzit.etapa": "exclusao", "fizzit.tenant": conta},
    ) as span:
        try:
            anterior = diario.geracao(conta)
        except Exception:  # noqa: BLE001 - qualquer falha do armazenamento
            raise DiarioIndisponivel("o diário não respondeu à leitura") from None
        em_curso = restauracao()
        if not isinstance(em_curso, UUID):
            raise TypeError("restauracao precisa devolver o UUID da restauração em curso")
        posicao = 0
        total = 0
        fim = 0  # onde o diário disse estar a última entrada, quando não aceitou fechar
        while True:
            try:
                lote = diario.ler(conta, depois_de=posicao, limite=TAMANHO_DO_LOTE)
            except Exception:  # noqa: BLE001 - qualquer falha do armazenamento
                raise DiarioIndisponivel("o diário não respondeu à leitura") from None
            for selada in lote:
                if not isinstance(selada, EntradaSelada) or selada.posicao != posicao + 1:
                    raise DiarioIlegivel("lacuna ou desordem na sequência do diário")
                aplicar(abrir_entrada(chave, selada))
                posicao = selada.posicao
                total += 1
            if lote:
                continue
            if fim > posicao:
                raise DiarioIndisponivel("o diário tem entrada que a leitura não devolve")
            try:
                fim = diario.fechar(conta, ate=posicao, anterior=anterior, geracao=em_curso)
            except GeracaoEncerrada:
                raise GeracaoEncerrada(
                    "o diário já passou desta restauração: confira o ritual e repita"
                ) from None
            except Exception:  # noqa: BLE001 - qualquer falha do armazenamento
                raise DiarioIndisponivel("o diário não respondeu ao fechamento") from None
            if fim < posicao:
                raise DiarioIndisponivel("o diário perdeu entradas que já foram lidas")
            if fim == posicao:
                break
        span.definir_atributo("fizzit.itens", total)
        return _recibo(conta, em_curso, posicao, total)
