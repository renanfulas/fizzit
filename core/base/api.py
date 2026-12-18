"""Interface pública do módulo `base`.

Outros módulos do core importam só daqui, e só se estiverem numa camada acima (ADR-78).

- `criar_engine(url, **opcoes)`: engine do core; ao devolver a conexão ao pool, desfaz a transação
  pendente e roda `RESET ALL` e `RESET ROLE`, para que um `SET` de sessão não vaze a conta.
- `transacao(engine, conta, *, somente_leitura=False)`: só o ponto de entrada no `bootstrap/` (e,
  por enquanto, os testes) chama; abre a transação, aplica `SET LOCAL app.tenant_id`, confirma ao
  sair e desfaz se houver exceção. Conta vazia ou fora do formato levanta `SemConta` antes de tocar
  no banco; engine fora de `criar_engine` levanta `EngineSemLimpeza` (ADR-82, ADR-89, ADR-94).
- `conta_da_transacao(conexao)`: conta aplicada na transação recebida.
- `ponto_de_salvamento(conexao)`: `SAVEPOINT` na transação recebida; falha no bloco desfaz só o
  bloco, e a transação de quem chama segue aberta (`SemTransacaoAberta` fora de transação).
- `exigir_chave_da_transacao(conexao, chave)`: `ChaveDeOutraConta` se a chave não é da conta da
  transação; a `api` de quem cifra chama antes de tocar nas próprias tabelas.
- `EXPRESSAO_DA_POLITICA`: `USING` e `WITH CHECK` exatos de toda política de conta do `core`.
- `aplicar_migracoes(conexao, diretorio)`: executor de SQL puro com o papel dono (ADR-94).
- `novo_id()`: UUIDv7 (ADR-18).
- Cifra por conta (ADR-11, ADR-95): `CofreDeChaves`, `criar_chave_da_conta`, `chave_da_conta`,
  `ChaveDaConta`, `cifrar`, `decifrar`, `chave_do_indice` e as exceções `CifraIlegivel`,
  `ChaveDaContaAusente`, `ChaveJaExiste`, `ChaveDeOutraConta`, `ChaveMestraInvalida`.
- Classe de dado por coluna (ADR-37): `classes_das_colunas(conexao)` e
  `colunas_sem_classe(conexao)`.
- Saneador de texto livre (ADR-106): `sanear_texto(texto)` devolve `TextoSaneado` (texto com marcas
  e contagem por `TipoDado`, nunca o valor); função pura, sem banco, rede, relógio nem chave, que
  `conversas`, `kernel`, `efeitos` e `observabilidade` podem importar daqui. `cpf_valido`,
  `cnpj_valido` e `cnpj_alfanumerico_valido` são os validadores que ele usa.
"""

from __future__ import annotations

from core.base.dominio.cifra import (
    ChaveDaConta,
    ChaveDaContaAusente,
    ChaveDeOutraConta,
    ChaveJaExiste,
    ChaveMestraInvalida,
    CifraIlegivel,
    CofreDeChaves,
    chave_da_conta,
    chave_do_indice,
    cifrar,
    criar_chave_da_conta,
    decifrar,
)
from core.base.dominio.ids import novo_id
from core.base.dominio.saneamento import (
    TextoSaneado,
    TipoDado,
    cnpj_alfanumerico_valido,
    cnpj_valido,
    cpf_valido,
    sanear_texto,
)
from core.base.infra.classes import classes_das_colunas, colunas_sem_classe
from core.base.infra.migracoes import MigracaoInvalida, aplicar_migracoes
from core.base.infra.sessao import (
    EXPRESSAO_DA_POLITICA,
    EngineSemLimpeza,
    SemConta,
    SemTransacaoAberta,
    conta_da_transacao,
    criar_engine,
    exigir_chave_da_transacao,
    ponto_de_salvamento,
    transacao,
)

__all__ = [
    "EXPRESSAO_DA_POLITICA",
    "ChaveDaConta",
    "ChaveDaContaAusente",
    "ChaveDeOutraConta",
    "ChaveJaExiste",
    "ChaveMestraInvalida",
    "CifraIlegivel",
    "CofreDeChaves",
    "EngineSemLimpeza",
    "MigracaoInvalida",
    "SemConta",
    "SemTransacaoAberta",
    "TextoSaneado",
    "TipoDado",
    "aplicar_migracoes",
    "chave_da_conta",
    "chave_do_indice",
    "cifrar",
    "classes_das_colunas",
    "cnpj_alfanumerico_valido",
    "cnpj_valido",
    "colunas_sem_classe",
    "conta_da_transacao",
    "cpf_valido",
    "criar_chave_da_conta",
    "criar_engine",
    "decifrar",
    "exigir_chave_da_transacao",
    "novo_id",
    "ponto_de_salvamento",
    "sanear_texto",
    "transacao",
]
