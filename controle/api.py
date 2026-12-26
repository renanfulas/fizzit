"""Interface pública do plano de controle (ADR-81).

Só o `bootstrap/` e o provisionamento importam daqui; o core não importa `controle/` e lê as rotas
pelo contrato `contracts.rotas`.

- `aplicar_esquema(conexao)`: DDL do diretório no schema `controle`, com o papel dono.
- `Diretorio(engine, *, celula)`: `DiretorioDeRotas` e `CadastroDeVinculos` v1 de uma célula, com
  vínculos fixos (F0, ADR-59); `recarregar()` renova a cópia local em lote e `contas()` lista as
  contas da célula (restauração). `criar_conta(apelido=None)` cadastra uma conta com id gerado e
  `apelido(conta)` lê o nome legível.
- `gerar_id_de_conta()`: id novo no formato da ADR-105.
- `ContaReservada`: `vincular` recusou conta com o prefixo reservado `PREFIXO_RESERVADO`.
- `CelulaDivergente`: a conta do canal já está em outra célula.
"""

from __future__ import annotations

from controle.diretorio import (
    CelulaDivergente,
    ContaReservada,
    Diretorio,
    gerar_id_de_conta,
)
from controle.esquema import PREFIXO_RESERVADO, aplicar_esquema

__all__ = [
    "PREFIXO_RESERVADO",
    "CelulaDivergente",
    "ContaReservada",
    "Diretorio",
    "aplicar_esquema",
    "gerar_id_de_conta",
]
