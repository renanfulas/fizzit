"""Casos de dado pessoal em texto livre, comuns a todo saneador (ADR-106).

O saneador do core (`core.base.api.sanear_texto`) e o do cassete HTTP da equipe Codex rodam contra
os mesmos casos. Cada caso diz só o que **não pode sobreviver** no texto saneado (`sensiveis`, com a
categoria de cada trecho) e o que **precisa continuar legível** (`preservados`): o marcador que
entra no lugar é escolha de cada saneador (`[email]` no core, outro no cassete), e o contrato dos
dois é este: nenhum sensível sobrevive e todo preservado fica. `INTACTOS` lista texto sem dado
pessoal que o saneador do core deixa como está.

Categorias: `email`, `telefone`, `cpf`, `cnpj`, `cartao`, `segredo`, `ip` e `url`. Na `url`, o
sensível é só o que a URL perde (credencial, query e fragmento); o endereço e o caminho ficam.
Quando um sensível contém outro (a query leva um token), o de fora vem primeiro.

Tudo sintético, montado em partes para o scanner do repositório
(`tests/test_sem_dados_sensiveis.py`) não ver um literal: e-mail só em `example.com`; telefone só
nas faixas fictícias; CPF e CNPJ com dígito verificador errado (ou o de base sintética, que só a
regra sem pontuação exige); IP só das faixas de documentação (RFC 5737 e RFC 3849); token com
`TESTE` no corpo; cartão só o número de teste que os provedores publicam. Acrescentar caso aqui não
muda contrato publicado: vale nota no `CHANGELOG.md`.
"""

from __future__ import annotations

from typing import Final, NamedTuple


class Sensivel(NamedTuple):
    """Trecho que não pode sobreviver, com a categoria que o saneador deve reconhecer."""

    valor: str
    categoria: str


class CasoDeSaneamento(NamedTuple):
    """Texto de entrada, o que não pode sobreviver a ele e o que precisa ficar."""

    nome: str
    entrada: str
    sensiveis: tuple[Sensivel, ...]
    preservados: tuple[str, ...]


CATEGORIAS: Final = ("email", "telefone", "cpf", "cnpj", "cartao", "segredo", "ip", "url")

_PESOS_CNPJ: Final = ([5, 4, 3, 2, 9, 8, 7, 6, 5, 4, 3, 2], [6, 5, 4, 3, 2, 9, 8, 7, 6, 5, 4, 3, 2])
_PESOS_CPF: Final = (list(range(10, 1, -1)), list(range(11, 1, -1)))


def _verificador(digitos: list[int], pesos: list[int]) -> int:
    resto = sum(d * p for d, p in zip(digitos, pesos, strict=True)) % 11
    return 0 if resto < 2 else 11 - resto


def _com_verificadores(base: str, pesos: tuple[list[int], list[int]]) -> str:
    digitos = [int(c) for c in base]
    for p in pesos:
        digitos.append(_verificador(digitos, p))
    return "".join(map(str, digitos))


def _errado(documento: str) -> str:
    """Troca o último dígito: o verificador deixa de fechar."""
    return documento[:-1] + str((int(documento[-1]) + 1) % 10)


# Dado pessoal fictício. Cada um é montado em partes: nenhum literal no arquivo.
EMAIL: Final = "cliente.teste" + "@" + "example.com"
EMAIL_COM_ETIQUETA: Final = "cliente.teste+pedidos" + "@" + "example.com"
TELEFONE_BR_INTERNACIONAL: Final = "+55 11 " + "99999-" + "0000"
TELEFONE_BR_COMPACTO: Final = "55" + "11" + "99999" + "0000"
TELEFONE_BR_NACIONAL: Final = "(" + "11" + ") " + "99999-" + "0000"
TELEFONE_NANP: Final = "+1 415 555 0123"
TELEFONE_LONDRES: Final = "+44 20 7946 0012"
CPF_SEM_PONTUACAO: Final = _com_verificadores("111444777", _PESOS_CPF)
CPF_FORMATADO: Final = ".".join([CPF_SEM_PONTUACAO[:3], CPF_SEM_PONTUACAO[3:6], "789"]) + "-" + "00"
CNPJ_SEM_PONTUACAO: Final = _com_verificadores("112223330001", _PESOS_CNPJ)
CNPJ_FORMATADO: Final = (
    ".".join(["11", "222", "333"]) + "/" + "0001" + "-" + _errado(CNPJ_SEM_PONTUACAO)[-2:]
)
CARTAO_DE_TESTE: Final = "4" + "1" * 15
CARTAO_AGRUPADO: Final = " ".join(CARTAO_DE_TESTE[i : i + 4] for i in range(0, 16, 4))
CARTAO_COM_PREENCHIMENTO: Final = "\u3164".join(CARTAO_DE_TESTE[i : i + 4] for i in range(0, 16, 4))

# Segredos fictícios: o corpo diz `TESTE` e nenhum casa com um scanner de segredo por acaso.
TOKEN_DE_REPOSITORIO: Final = "gh" + "p_" + "TESTE" * 8
TOKEN_DE_NUVEM: Final = "AK" + "IA" + "TESTE" + "0" * 11
TOKEN_DA_META: Final = "EA" + "A" + "TESTE" * 6
TOKEN_DE_PAGAMENTO: Final = "s" + "k_live_" + "TESTE0123456789"
TOKEN_DE_API: Final = "s" + "k-" + "teste-nao-e-chave-real-" + "0123456789abcdef"
TOKEN_JWT: Final = ".".join(["ey" + "JTESTECABECALHO", "TESTECARGA", "TESTEASSINATURA"])
SENHA: Final = "troque-aqui-senha-ficticia"
CHAVE_PRIVADA: Final = (
    "-----BEGIN "
    + "PRIVATE KEY-----\n"
    + "TESTETESTETESTETESTETESTETESTE\n"
    + "-----END "
    + "PRIVATE KEY-----"
)

IPV4: Final = "192.0.2.10"
IPV4_DE_OUTRA_FAIXA: Final = "198.51.100.23"
IPV6: Final = "2001:db8::8a2e:370:7334"
IPV6_MAPEADO: Final = "::ffff:192.0.2.1"

CONSULTA_COM_TOKEN: Final = "?token=" + TOKEN_DE_REPOSITORIO + "&cliente=" + EMAIL + "#resumo"
CREDENCIAL_DE_URL: Final = "app:" + SENHA + "@"

CASOS: Final[tuple[CasoDeSaneamento, ...]] = (
    CasoDeSaneamento(
        "email-no-meio-da-frase",
        f"meu e-mail é {EMAIL}, pode escrever.",
        (Sensivel(EMAIL, "email"),),
        ("meu e-mail é", ", pode escrever."),
    ),
    CasoDeSaneamento(
        "email-com-etiqueta",
        f"contato: {EMAIL_COM_ETIQUETA} (pedidos)",
        (Sensivel(EMAIL_COM_ETIQUETA, "email"),),
        ("contato:", "(pedidos)"),
    ),
    CasoDeSaneamento(
        "telefone-brasil-internacional",
        f"me liga no {TELEFONE_BR_INTERNACIONAL} depois das 18h",
        (Sensivel(TELEFONE_BR_INTERNACIONAL, "telefone"),),
        ("me liga no", "depois das 18h"),
    ),
    CasoDeSaneamento(
        "telefone-brasil-compacto",
        f"wa_id recebido: {TELEFONE_BR_COMPACTO} agora",
        (Sensivel(TELEFONE_BR_COMPACTO, "telefone"),),
        ("wa_id recebido:", "agora"),
    ),
    CasoDeSaneamento(
        "telefone-brasil-nacional",
        f"fala com {TELEFONE_BR_NACIONAL} hoje",
        (Sensivel(TELEFONE_BR_NACIONAL, "telefone"),),
        ("fala com", "hoje"),
    ),
    CasoDeSaneamento(
        "telefone-nanp-ficticio",
        f"call {TELEFONE_NANP} please",
        (Sensivel(TELEFONE_NANP, "telefone"),),
        ("call", "please"),
    ),
    CasoDeSaneamento(
        "telefone-londres-ficticio",
        f"ring {TELEFONE_LONDRES} today",
        (Sensivel(TELEFONE_LONDRES, "telefone"),),
        ("ring", "today"),
    ),
    CasoDeSaneamento(
        "cpf-formatado-com-verificador-errado",
        f"cpf {CPF_FORMATADO} no cadastro",
        (Sensivel(CPF_FORMATADO, "cpf"),),
        ("cpf", "no cadastro"),
    ),
    CasoDeSaneamento(
        "cpf-sem-pontuacao",
        f"documento {CPF_SEM_PONTUACAO} conferido",
        (Sensivel(CPF_SEM_PONTUACAO, "cpf"),),
        ("documento", "conferido"),
    ),
    CasoDeSaneamento(
        "cnpj-formatado-com-verificador-errado",
        f"cnpj {CNPJ_FORMATADO} da loja",
        (Sensivel(CNPJ_FORMATADO, "cnpj"),),
        ("cnpj", "da loja"),
    ),
    CasoDeSaneamento(
        "cnpj-sem-pontuacao",
        f"empresa {CNPJ_SEM_PONTUACAO} ativa",
        (Sensivel(CNPJ_SEM_PONTUACAO, "cnpj"),),
        ("empresa", "ativa"),
    ),
    CasoDeSaneamento(
        "cartao-de-teste-agrupado",
        f"cartão {CARTAO_AGRUPADO} vence logo",
        (Sensivel(CARTAO_AGRUPADO, "cartao"),),
        ("cartão", "vence logo"),
    ),
    CasoDeSaneamento(
        "cartao-de-teste-com-preenchimento-hangul",
        f"cartão {CARTAO_COM_PREENCHIMENTO} vence logo",
        (Sensivel(CARTAO_COM_PREENCHIMENTO, "cartao"),),
        ("cartão", "vence logo"),
    ),
    CasoDeSaneamento(
        "token-de-repositorio",
        f"falhou com o token {TOKEN_DE_REPOSITORIO} no deploy",
        (Sensivel(TOKEN_DE_REPOSITORIO, "segredo"),),
        ("falhou com o token", "no deploy"),
    ),
    CasoDeSaneamento(
        "token-de-nuvem",
        f"chave de acesso {TOKEN_DE_NUVEM} expirada",
        (Sensivel(TOKEN_DE_NUVEM, "segredo"),),
        ("chave de acesso", "expirada"),
    ),
    CasoDeSaneamento(
        "token-da-meta",
        f"graph recusou {TOKEN_DA_META} ontem",
        (Sensivel(TOKEN_DA_META, "segredo"),),
        ("graph recusou", "ontem"),
    ),
    CasoDeSaneamento(
        "token-de-pagamento",
        f"provedor devolveu {TOKEN_DE_PAGAMENTO} no log",
        (Sensivel(TOKEN_DE_PAGAMENTO, "segredo"),),
        ("provedor devolveu", "no log"),
    ),
    CasoDeSaneamento(
        "token-de-api",
        f"variável carregada {TOKEN_DE_API} da conta",
        (Sensivel(TOKEN_DE_API, "segredo"),),
        ("variável carregada", "da conta"),
    ),
    CasoDeSaneamento(
        "token-jwt",
        f"sessão {TOKEN_JWT} aberta",
        (Sensivel(TOKEN_JWT, "segredo"),),
        ("sessão", "aberta"),
    ),
    CasoDeSaneamento(
        "cabecalho-authorization",
        f"Authorization: Bearer {TOKEN_JWT} recusado",
        (Sensivel(TOKEN_JWT, "segredo"),),
        ("Authorization: Bearer", "recusado"),
    ),
    CasoDeSaneamento(
        "senha-em-chave-valor",
        f"conexão com senha={SENHA} falhou",
        (Sensivel(SENHA, "segredo"),),
        ("conexão com senha=", "falhou"),
    ),
    CasoDeSaneamento(
        "api-key-em-json",
        '{"api_key": "' + TOKEN_DE_API + '", "modo": "teste"}',
        (Sensivel(TOKEN_DE_API, "segredo"),),
        ('{"api_key": "', '"modo": "teste"}'),
    ),
    CasoDeSaneamento(
        "chave-privada-pem",
        f"erro ao ler {CHAVE_PRIVADA} e seguiu",
        (Sensivel(CHAVE_PRIVADA, "segredo"),),
        ("erro ao ler", "e seguiu"),
    ),
    CasoDeSaneamento(
        "ipv4-de-documentacao",
        f"conexão recusada de {IPV4} às 10h",
        (Sensivel(IPV4, "ip"),),
        ("conexão recusada de", "às 10h"),
    ),
    CasoDeSaneamento(
        "ipv4-com-porta",
        f"conectou em {IPV4_DE_OUTRA_FAIXA}:5432 sem erro",
        (Sensivel(IPV4_DE_OUTRA_FAIXA, "ip"),),
        (":5432 sem erro",),
    ),
    CasoDeSaneamento(
        "ipv6-de-documentacao",
        f"cliente em {IPV6} voltou",
        (Sensivel(IPV6, "ip"),),
        ("cliente em", "voltou"),
    ),
    CasoDeSaneamento(
        "ipv6-entre-colchetes-com-porta",
        f"ouvindo em [{IPV6}]:8080 agora",
        (Sensivel(IPV6, "ip"),),
        ("ouvindo em [", "]:8080 agora"),
    ),
    CasoDeSaneamento(
        "ipv6-mapeado-de-ipv4",
        f"origem {IPV6_MAPEADO} aceita",
        (Sensivel(IPV6_MAPEADO, "ip"),),
        ("origem", "aceita"),
    ),
    CasoDeSaneamento(
        "url-com-token-na-query",
        f"falha ao chamar https://api.example.com/v1/pedidos{CONSULTA_COM_TOKEN} por timeout",
        (
            Sensivel(CONSULTA_COM_TOKEN, "url"),
            Sensivel(TOKEN_DE_REPOSITORIO, "segredo"),
            Sensivel(EMAIL, "email"),
        ),
        ("falha ao chamar https://api.example.com/v1/pedidos", "por timeout"),
    ),
    CasoDeSaneamento(
        "url-com-fragmento",
        "abra https://www.example.com/cardapio#" + TOKEN_JWT + " e peça",
        (Sensivel("#" + TOKEN_JWT, "url"), Sensivel(TOKEN_JWT, "segredo")),
        ("abra https://www.example.com/cardapio", "e peça"),
    ),
    CasoDeSaneamento(
        "url-com-credencial-na-autoridade",
        f"conectou em postgresql://{CREDENCIAL_DE_URL}localhost:5432/fizzit ok",
        (Sensivel(CREDENCIAL_DE_URL, "url"), Sensivel(SENHA, "segredo")),
        ("conectou em postgresql://", "localhost:5432/fizzit ok"),
    ),
    CasoDeSaneamento(
        "linha-de-log-completa",
        f"cliente {EMAIL} tel {TELEFONE_BR_INTERNACIONAL} cpf {CPF_FORMATADO} "
        f"token {TOKEN_DE_REPOSITORIO} ip {IPV4} url https://api.example.com/v1/pedidos"
        f"{CONSULTA_COM_TOKEN} fim",
        (
            Sensivel(CONSULTA_COM_TOKEN, "url"),
            Sensivel(EMAIL, "email"),
            Sensivel(TELEFONE_BR_INTERNACIONAL, "telefone"),
            Sensivel(CPF_FORMATADO, "cpf"),
            Sensivel(TOKEN_DE_REPOSITORIO, "segredo"),
            Sensivel(IPV4, "ip"),
        ),
        ("cliente", "tel", "cpf", "token", "ip", "url https://api.example.com/v1/pedidos", "fim"),
    ),
)

# Texto sem dado pessoal que o saneador do core não pode alterar: versão com três números, hora,
# preço, número de pedido curto, URL sem query nem credencial, "senha" e "token" fora de par chave e
# valor e dois-pontos soltos.
INTACTOS: Final[tuple[str, ...]] = (
    "versão 2.4.1 publicada",
    "reunião às 10:30:45 no escritório",
    "total R$ 45,90 em 3x",
    "pedido 1234 saiu às 19h30",
    "veja https://www.example.com/cardapio/pizzas e volte",
    "esqueci a senha, pode ajudar?",
    "o token de acesso expirou",
    "razão 1:2 e proporção 3:4:5",
    "arroba @ sozinha e usuario@",
)
