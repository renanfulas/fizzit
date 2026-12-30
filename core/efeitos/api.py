"""Interface pública do módulo `efeitos`.

Outros módulos do core importam só daqui, e só se estiverem numa camada acima (ADR-78).

Operações externas duráveis e outbox por classe (ADR-50, ADR-58, ADR-68, ADR-79), registro de
uso (ADR-15) e trava de efeitos por conta (ADR-53). Toda função recebe a transação da etapa, aberta
pelo ponto de entrada no `bootstrap/`, e nunca confirma, desfaz nem abre outra (ADR-82); a rede
fica fora dela (ADR-89). Fluxo, estados e garantias: `core/efeitos/README.md`.

Registro, na transação de quem muda o estado:

- `registrar_operacao(tx, chave, pedido) -> OperacaoRegistrada`: grava intenção, chave de
  idempotência, sequência por destinatário, carga cifrada e uso. Deduplica por `(conta, origem)`;
  a mesma origem com outro pedido levanta `ConflitoDeOrigem`. Pedido fora do contrato levanta
  `PedidoInvalido` (na construção ou aqui).
- `situacao(tx, operacao_id)`, `listar_pendencias(tx)` (`desconhecida`, `escalada`),
  `listar_falhas(tx)` (`falhou`, `bloqueada`), `total_de_uso(tx, medida)`;
  `agregados_em_aberto(tx, tipo=, precondicao=)`, os que têm operação não terminada com ela.
- `marca_do_banco(tx)`, `alinhar_marca(tx, marca)`, `SEM_REGISTRO_DA_MARCA`,
  `REGISTRO_DA_MARCA_ILEGIVEL` e
  `Despachante.admitir(tx, marca_externa=...)`: banco que voltou no tempo não envia (#137, B2).
- `apagar_cargas_vencidas(tx, agora=, prazo=, lote=)` e `ha_carga_vencida(tx, antes=)`: o texto
  enviado sai depois do prazo, e a operação fica (ADR-130).
- `listar_escaladas(tx, acao=)`, `reenviar_escalada(tx, id, acao=, desde=)` e
  `descartar_escalada(tx, id, acao=, desde=)`: o que uma pessoa faz com a operação escalada; quem
  chama confere antes se ela pode (ADR-131).
- `travar_efeitos(tx, motivo)`, `liberar_efeitos(tx)`, `efeitos_travados(tx)`. O motivo
  `restauracao` é reservado: a trava dele só nasce em `iniciar_restauracao` e só sai em
  `concluir_restauracao` (`liberar_efeitos` levanta `RestauracaoEmCurso`, e `travar_efeitos` com
  outro motivo também, enquanto a restauração está em curso).

Despacho, pelo worker do `bootstrap/`: `Despachante(...)` com `admitir(tx)`, `executar(tentativa)`
sem transação e `concluir(tx, tentativa, desfecho)`. Portas: `ProvedorDeEfeito`,
`ConferenteDePrecondicoes` e `RefazResposta` (opcional; ADR-110). Toda chamada ao provedor tem
tempo-limite e vaga num pool com teto global e por conta; `envios_abandonados` conta os envios
abandonados cuja chamada ainda vive (README, "Limites e pendências"). O worker mantém **um único**
`Despachante` por processo: o registro das chamadas abandonadas e as vagas vivem na instância. Os
alertas do despacho são gravados na transação da transição e entregues depois do commit:
`reservar_alertas(tx)`, `entregar_alertas(alertas)` sem transação e `confirmar_alertas(tx,
entrega)`.

Status de entrega depois do aceite (ADR-116), também pelo worker: com
`LimitesDoDespacho.acompanhamento` e a porta `LeitorDeStatusDoEfeito`,
`Despachante.reservar_leituras_de_status(tx)`, `ler_status(leitura)` sem transação e
`concluir_leitura_de_status(tx, leitura, lido)`. Recusa depois do aceite e prazo vencido sem
leitura viram alerta; nada é reenviado.

Restauração da conta depois de um restore do banco (ADR-53, ADR-60), chamada pelo `bootstrap/` antes
de subir qualquer worker: `iniciar_restauracao(tx, agora=, limites=)` trava os efeitos e põe todo
item da outbox ainda não terminado em resultado desconhecido (nunca reenviado sozinho: a leitura
`NAO_EFETIVADO` escala para uma pessoa; conta com trava de outro motivo levanta
`TravaDeOutroMotivo` e uma pessoa a solta antes); `situacao_da_restauracao(tx)`; e
`concluir_restauracao(tx, recibo)`, que só solta a trava com nada a reconciliar e com o recibo de
`reaplicar_exclusoes(diario, chave, aplicar, restauracao=)` (fora de transação) para esta
restauração; `restauracao` é a função que lê `restauracao_em_curso(tx)` do banco. O diário de
exclusões fica fora do banco restaurável (porta `DiarioDeExclusoes`, só de acréscimo):
`registrar_exclusao`, `pseudonimizar`, `EntradaDeExclusao`.
`prender_restauracao(tx, modulo)` e `soltar_restauracao(tx, modulo)`: módulo de camada acima que
ainda precisa conferir algo segura a liberação da conta.
Quem publica apresenta `geracao_do_diario(tx)`; o banco que ficou para trás recebe
`GeracaoEncerrada`. `AplicadorDeExclusoes` é a porta que cada módulo dono do dado implementa para
reaplicar a exclusão.

Alertas duráveis para qualquer módulo de camada acima (issue #63), no mesmo padrão:

- `registrar_alerta(tx, modulo=, motivo=, referencia=, acao=, classe=, agora=, silencio=)`, na
  transação da transição; `motivo` é código de catálogo, nunca texto livre; alerta da conta (sem
  referência) não se repete enquanto o anterior não for entregue nem dentro do `silencio`;
- `reservar_alertas(tx, modulo=, agora=, reserva=, limite=)` curta; `entregar_alertas(alertas,
  coletor, id_de=)` sem transação, com disjuntor; `confirmar_alertas(tx, entrega, modulo=,
  agora=, espera=)` curta, só no módulo dado;
- `listar_alertas_pendentes(tx, modulo=None)`: o que ainda não chegou ao coletor.
"""

from __future__ import annotations

from core.efeitos.dominio.escaladas import (
    MOTIVO_DESCARTADA,
    EfeitosTravados,
    EscaladaMudou,
    OperacaoEscalada,
)
from core.efeitos.dominio.modelos import (
    MOTIVO_CONVERSA_MUDOU,
    REGISTRO_DA_MARCA_ILEGIVEL,
    SEM_REGISTRO_DA_MARCA,
    Alerta,
    AlertaGravado,
    ClasseDoEfeito,
    Conferencia,
    ConflitoDeOrigem,
    Desfecho,
    Efeito,
    EfeitoDesconhecido,
    EfeitoRecusado,
    EntregaDeAlertas,
    EstadoDaOperacao,
    LeituraDeStatus,
    LimitesDoAcompanhamento,
    LimitesDoDespacho,
    ModoDaTentativa,
    MotivoDoAlerta,
    OperacaoRegistrada,
    PedidoDeOperacao,
    PedidoInvalido,
    Reconciliacao,
    Reconciliado,
    RefAgregado,
    SituacaoDaOperacao,
    Tentativa,
    TipoDeDesfecho,
    Uso,
)
from core.efeitos.dominio.restauracao import (
    MOTIVO_DA_RESTAURACAO,
    MOTIVO_NAO_EFETIVADO_NA_RESTAURACAO,
    TIPO_CONTA_INTEIRA,
    DiarioIlegivel,
    DiarioIndisponivel,
    EntradaDeExclusao,
    EntradaSelada,
    ExclusaoDeContaInteiraRecusada,
    ExclusoesNaoReaplicadas,
    ExclusoesReaplicadas,
    GeracaoEncerrada,
    ReconciliacaoPendente,
    RestauracaoConcluida,
    RestauracaoEmCurso,
    RestauracaoNaoIniciada,
    SituacaoDaRestauracao,
    TipoSemAplicador,
    TravaDeOutroMotivo,
)
from core.efeitos.infra.alertas import (
    confirmar_alertas,
    entregar_alertas,
    listar_alertas_pendentes,
    registrar_alerta,
    reservar_alertas,
)
from core.efeitos.infra.despacho import (
    ConferenteDePrecondicoes,
    Despachante,
    LeitorDeStatusDoEfeito,
    ProvedorDeEfeito,
    RefazResposta,
)
from core.efeitos.infra.diario import (
    DiarioDeExclusoes,
    pseudonimizar,
    reaplicar_exclusoes,
    registrar_exclusao,
)
from core.efeitos.infra.escaladas import (
    descartar_escalada,
    listar_escaladas,
    reenviar_escalada,
)
from core.efeitos.infra.repositorio import (
    agregados_em_aberto,
    alinhar_marca,
    efeitos_travados,
    liberar_efeitos,
    listar_falhas,
    listar_pendencias,
    marca_do_banco,
    registrar_operacao,
    situacao,
    total_de_uso,
    travar_efeitos,
)
from core.efeitos.infra.restauracao import (
    AplicadorDeExclusoes,
    concluir_restauracao,
    geracao_do_diario,
    iniciar_restauracao,
    prender_restauracao,
    restauracao_em_curso,
    situacao_da_restauracao,
    soltar_restauracao,
)
from core.efeitos.infra.retencao import apagar_cargas_vencidas, ha_carga_vencida

__all__ = [
    "Alerta",
    "AlertaGravado",
    "AplicadorDeExclusoes",
    "ClasseDoEfeito",
    "Conferencia",
    "ConferenteDePrecondicoes",
    "ConflitoDeOrigem",
    "Desfecho",
    "Despachante",
    "DiarioDeExclusoes",
    "DiarioIlegivel",
    "DiarioIndisponivel",
    "Efeito",
    "EfeitoDesconhecido",
    "EfeitoRecusado",
    "EfeitosTravados",
    "EntradaDeExclusao",
    "EntradaSelada",
    "EntregaDeAlertas",
    "ExclusaoDeContaInteiraRecusada",
    "EscaladaMudou",
    "EstadoDaOperacao",
    "LeitorDeStatusDoEfeito",
    "LeituraDeStatus",
    "LimitesDoAcompanhamento",
    "ExclusoesNaoReaplicadas",
    "ExclusoesReaplicadas",
    "GeracaoEncerrada",
    "LimitesDoDespacho",
    "MOTIVO_CONVERSA_MUDOU",
    "MOTIVO_DA_RESTAURACAO",
    "MOTIVO_DESCARTADA",
    "MOTIVO_NAO_EFETIVADO_NA_RESTAURACAO",
    "REGISTRO_DA_MARCA_ILEGIVEL",
    "SEM_REGISTRO_DA_MARCA",
    "ModoDaTentativa",
    "MotivoDoAlerta",
    "OperacaoEscalada",
    "OperacaoRegistrada",
    "PedidoDeOperacao",
    "PedidoInvalido",
    "ProvedorDeEfeito",
    "Reconciliacao",
    "ReconciliacaoPendente",
    "Reconciliado",
    "RefAgregado",
    "RefazResposta",
    "RestauracaoConcluida",
    "RestauracaoEmCurso",
    "RestauracaoNaoIniciada",
    "SituacaoDaOperacao",
    "SituacaoDaRestauracao",
    "TIPO_CONTA_INTEIRA",
    "Tentativa",
    "TipoDeDesfecho",
    "TipoSemAplicador",
    "TravaDeOutroMotivo",
    "Uso",
    "agregados_em_aberto",
    "apagar_cargas_vencidas",
    "concluir_restauracao",
    "confirmar_alertas",
    "alinhar_marca",
    "descartar_escalada",
    "efeitos_travados",
    "marca_do_banco",
    "entregar_alertas",
    "geracao_do_diario",
    "ha_carga_vencida",
    "iniciar_restauracao",
    "liberar_efeitos",
    "listar_alertas_pendentes",
    "listar_escaladas",
    "listar_falhas",
    "listar_pendencias",
    "pseudonimizar",
    "reaplicar_exclusoes",
    "registrar_alerta",
    "registrar_exclusao",
    "registrar_operacao",
    "reenviar_escalada",
    "reservar_alertas",
    "prender_restauracao",
    "restauracao_em_curso",
    "situacao",
    "situacao_da_restauracao",
    "soltar_restauracao",
    "total_de_uso",
    "travar_efeitos",
]
