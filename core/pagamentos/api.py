"""Interface pública do módulo `pagamentos`.

Outros módulos do core importam só daqui, e só se estiverem numa camada acima (ADR-78).

Cobrança, reconciliação e estorno com o provedor da empresa (ADR-25, ADR-51, ADR-63, ADR-68,
ADR-123). Toda função que recebe `tx` usa a transação do ponto de entrada e nunca confirma nem
desfaz (ADR-82); `executar_*` e `ler_lista` chamam o provedor e não recebem transação (ADR-89).
Fluxo, estados e alertas: `core/pagamentos/README.md`.

- Portas do kernel: `resumir_cobrancas` e `gravar_efeitos_do_pedido`.
- `Vigia`: a varredura da conta, a conferência diária e a da restauração.
- Leitura para mostrar: `ler_pagamento_do_pedido`. Aviso do provedor: `registrar_aviso`.
- Exceções, para uma pessoa autorizada por quem chama: `listar_excecoes`, `assumir_excecao` e
  `resolver_excecao`.
- Publicação da configuração: `PoliticaDePagamento` e `conferir_espera_do_pagamento`.
"""

from __future__ import annotations

from core.pagamentos.dominio.modelos import (
    AssuntoDoAviso,
    AvisoDaCobranca,
    CobrancaNaoPermitida,
    Conexao,
    ConfiguracaoDePagamentoAusente,
    DecisaoDaPessoa,
    DestinoDaCobranca,
    ErroDePagamentos,
    EstadoDoPagamento,
    Excecao,
    Falha,
    FalhaDoEstorno,
    LeituraDaPaga,
    MotivoDaExcecao,
    PagamentoDoPedido,
    PoliticaDePagamento,
    PublicoDoAviso,
    Resultado,
    ResultadoDoEstorno,
    ResumoDasCobrancas,
    Tentativa,
    TentativaDeEstorno,
    chave_da_cobranca,
    conferir_espera_do_pagamento,
)
from core.pagamentos.servicos.cobranca import (
    admitir_etapa,
    concluir_etapa,
    executar_etapa,
    gravar_efeitos_do_pedido,
    ler_pagamento_do_pedido,
    registrar_aviso,
    resumir_cobrancas,
)
from core.pagamentos.servicos.comum import (
    LerDestino,
    LerPolitica,
    PortasDaCobranca,
)
from core.pagamentos.servicos.conferencia import (
    Conferencia,
    ListaLida,
    PendenciasDaRestauracao,
    RecebedoresAConfirmar,
    abrir_conferencia,
    alertar_conferencia_atrasada,
    concluir_conferencia,
    concluir_restauracao,
    conferencias_da_restauracao,
    confirmar_recebedores,
    destinos_com_cobranca,
    iniciar_restauracao,
    ler_lista,
    pendencias_da_restauracao,
    recebedores_a_confirmar,
)
from core.pagamentos.servicos.estorno import (
    admitir_estorno,
    concluir_estorno,
    executar_estorno,
)
from core.pagamentos.servicos.excecoes import (
    alertar_excecoes_vencidas,
    assumir_excecao,
    listar_excecoes,
    resolver_excecao,
)
from core.pagamentos.servicos.vigia import (
    SinalDeParada,
    Vigia,
)

__all__ = [
    "AssuntoDoAviso",
    "AvisoDaCobranca",
    "CobrancaNaoPermitida",
    "Conexao",
    "Conferencia",
    "ConfiguracaoDePagamentoAusente",
    "DecisaoDaPessoa",
    "DestinoDaCobranca",
    "ErroDePagamentos",
    "EstadoDoPagamento",
    "Excecao",
    "Falha",
    "FalhaDoEstorno",
    "LeituraDaPaga",
    "LerDestino",
    "LerPolitica",
    "ListaLida",
    "MotivoDaExcecao",
    "PagamentoDoPedido",
    "PendenciasDaRestauracao",
    "PoliticaDePagamento",
    "PortasDaCobranca",
    "PublicoDoAviso",
    "RecebedoresAConfirmar",
    "Resultado",
    "ResultadoDoEstorno",
    "ResumoDasCobrancas",
    "SinalDeParada",
    "Tentativa",
    "TentativaDeEstorno",
    "Vigia",
    "abrir_conferencia",
    "admitir_estorno",
    "admitir_etapa",
    "alertar_conferencia_atrasada",
    "alertar_excecoes_vencidas",
    "assumir_excecao",
    "chave_da_cobranca",
    "concluir_conferencia",
    "concluir_estorno",
    "concluir_etapa",
    "concluir_restauracao",
    "confirmar_recebedores",
    "conferencias_da_restauracao",
    "conferir_espera_do_pagamento",
    "destinos_com_cobranca",
    "executar_estorno",
    "executar_etapa",
    "gravar_efeitos_do_pedido",
    "iniciar_restauracao",
    "ler_lista",
    "ler_pagamento_do_pedido",
    "listar_excecoes",
    "pendencias_da_restauracao",
    "recebedores_a_confirmar",
    "registrar_aviso",
    "resolver_excecao",
    "resumir_cobrancas",
]
