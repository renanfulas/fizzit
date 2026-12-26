"""DDL do diretório de rotas do plano de controle (ADR-52, ADR-59, ADR-81, ADR-94).

O plano de controle tem banco e papéis próprios: este DDL roda com o papel dono do schema
`controle` (`fizzit_controle_dono`) numa conexão em `AUTOCOMMIT`, depois que o provisionamento criou
o schema e os privilégios padrão do papel da aplicação (`fizzit_controle`). Não usa a RLS por conta
do core: o diretório é global da instalação e só guarda contas, células e vínculos.

Regras do schema:

- Origem comparada byte a byte: `namespace` e `conexao` com `COLLATE "C"` (colação determinística,
  sem `citext`) e unicidade exata de `(namespace, conexao)`; essa unicidade é a autoridade do
  `vincular` concorrente.
- O id da conta é gerado aqui (ADR-105); o `apelido` é o nome legível para quem opera e nunca vai
  a log, trace, métrica nem chave.
- Nenhuma coluna de conversa, pedido, cliente ou conteúdo; nenhum `json`, `jsonb` ou `bytea`. Cada
  coluna leva `COMMENT ON COLUMN ... IS 'classe:publica'` ou `'classe:interna'`
  (`contracts.rotas.CLASSES_DO_DIRETORIO`).
- Conta com o prefixo reservado `quarentena-` nunca entra (é a pseudo-conta da quarentena da
  célula, ADR-57): o `CHECK` só aceita `conta-`, além da recusa em `Diretorio.vincular`.
- Vínculo fixo da F0 (ADR-59): `geracao` nasce 1; não há troca, remoção nem validade aplicada.
  O papel `fizzit_controle`, quando existe e não é quem cria, fica sem `UPDATE`, `DELETE` e
  `TRUNCATE` em `controle.vinculo`.
"""

from __future__ import annotations

from sqlalchemy import Connection, text

PREFIXO_RESERVADO = "quarentena-"
"""Prefixo das pseudo-contas da quarentena de cada célula (ADR-57); nunca é conta de vínculo."""

_DDL: tuple[str, ...] = (
    """
    CREATE TABLE controle.celula (
        id text COLLATE "C" NOT NULL CHECK (id ~ '^[A-Za-z0-9._:-]{1,128}$'),
        criada_em timestamptz NOT NULL DEFAULT now(),
        PRIMARY KEY (id)
    )
    """,
    """
    CREATE TABLE controle.conta (
        tenant_id text COLLATE "C" NOT NULL CHECK (tenant_id ~ '^conta-[0-9a-hjkmnp-tv-z]{17}$'),
        apelido text COLLATE "C" CHECK (length(apelido) BETWEEN 1 AND 80),
        celula text COLLATE "C" NOT NULL REFERENCES controle.celula (id),
        criada_em timestamptz NOT NULL DEFAULT now(),
        PRIMARY KEY (tenant_id)
    )
    """,
    """
    CREATE TABLE controle.vinculo (
        id text COLLATE "C" NOT NULL CHECK (id ~ '^[A-Za-z0-9._:-]{1,128}$'),
        namespace text COLLATE "C" NOT NULL CHECK (namespace ~ '^[A-Za-z0-9._:-]{1,128}$'),
        conexao text COLLATE "C" NOT NULL CHECK (conexao ~ '^[!-~]+$' AND length(conexao) <= 256),
        tenant_id text COLLATE "C" NOT NULL REFERENCES controle.conta (tenant_id),
        canal_id text COLLATE "C" NOT NULL CHECK (canal_id ~ '^[A-Za-z0-9._:-]{1,128}$'),
        celula text COLLATE "C" NOT NULL REFERENCES controle.celula (id),
        geracao bigint NOT NULL DEFAULT 1 CHECK (geracao >= 1),
        criado_em timestamptz NOT NULL DEFAULT now(),
        PRIMARY KEY (id),
        CONSTRAINT vinculo_origem_uq UNIQUE (namespace, conexao)
    )
    """,
    "CREATE INDEX vinculo_celula_idx ON controle.vinculo (celula)",
    "CREATE INDEX vinculo_conta_idx ON controle.vinculo (tenant_id)",
    "COMMENT ON COLUMN controle.celula.id IS 'classe:interna'",
    "COMMENT ON COLUMN controle.celula.criada_em IS 'classe:interna'",
    "COMMENT ON COLUMN controle.conta.tenant_id IS 'classe:interna'",
    "COMMENT ON COLUMN controle.conta.apelido IS 'classe:interna'",
    "COMMENT ON COLUMN controle.conta.celula IS 'classe:interna'",
    "COMMENT ON COLUMN controle.conta.criada_em IS 'classe:interna'",
    "COMMENT ON COLUMN controle.vinculo.id IS 'classe:interna'",
    "COMMENT ON COLUMN controle.vinculo.namespace IS 'classe:interna'",
    "COMMENT ON COLUMN controle.vinculo.conexao IS 'classe:interna'",
    "COMMENT ON COLUMN controle.vinculo.tenant_id IS 'classe:interna'",
    "COMMENT ON COLUMN controle.vinculo.canal_id IS 'classe:interna'",
    "COMMENT ON COLUMN controle.vinculo.celula IS 'classe:interna'",
    "COMMENT ON COLUMN controle.vinculo.geracao IS 'classe:interna'",
    "COMMENT ON COLUMN controle.vinculo.criado_em IS 'classe:interna'",
    # O vínculo é fixo (ADR-59): o papel da aplicação lê e insere. Os privilégios padrão do
    # provisionamento dão UPDATE e DELETE em toda tabela nova; aqui eles saem deste diretório.
    """
    DO $$
    BEGIN
        IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'fizzit_controle')
           AND current_user <> 'fizzit_controle' THEN
            REVOKE UPDATE, DELETE, TRUNCATE ON controle.vinculo FROM fizzit_controle;
        END IF;
    END $$
    """,
)


def aplicar_esquema(conexao: Connection) -> None:
    """Cria as tabelas do diretório no schema `controle`, já criado pelo provisionamento.

    Recebe uma conexão do papel dono em `AUTOCOMMIT`; cada comando é aplicado na ordem. Não é
    reentrante: rodar duas vezes falha na criação das tabelas que já existem.
    """
    for comando in _DDL:
        conexao.execute(text(comando))
