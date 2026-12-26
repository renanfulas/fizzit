"""Índice cego e detecção de número de cartão (ADR-95, ADR-11, ADR-37). Versão: v1.

Dois acordos pequenos que o core, os conectores, os packs e o aprendizado compartilham para não
vazar dado de cliente:

* **Índice cego** (``indice_cego``): HMAC-SHA256 de um identificador normalizado (telefone, e-mail,
  documento), com a chave do índice da conta. Serve só para igualdade: achar a pessoa pelo telefone
  sem guardar nem comparar o telefone em claro. A coluna original continua cifrada (ADR-11); o
  índice é dado pessoal pseudonimizado, nunca anonimizado. Este módulo não conhece a chave da conta:
  quem a deriva da chave do tenant é ``core/base``.
* **Cartão** (``achar_cartoes``, ``redigir_cartoes``): número que passa no algoritmo de Luhn e
  tem um comprimento que a bandeira do prefixo emite, pela tabela IIN ``FAIXAS_DE_BANDEIRA``
  (sempre entre 13 e 19 dígitos), colado, em grupos, colado ao CVV ou à validade (ADR-103) ou na
  forma do cartão impresso (ADR-111). O Fizzit nunca guarda, loga nem manda ao modelo número de
  cartão; quem recebe texto livre redige antes de gravar.

Tabela de comprimento por bandeira (IIN)
----------------------------------------

Decisão da pessoa que orienta o projeto (ADR-95): só é cartão o número cujo comprimento é
compatível com a bandeira indicada pelo prefixo **e** cujo Luhn fecha. Faixas (fonte em cada
``FaixaDeBandeira``): Visa ``4`` com 13, 16, 18 ou 19; Mastercard ``51``-``55`` e
``2221``-``2720`` com 16; American Express ``34`` e ``37`` com 15; Diners ``300``-``305``,
``3095``, ``36``, ``38`` e ``39`` com 14 a 19; JCB ``3528``-``3589`` e ``2131`` com 16 a 19, mais
as faixas JCB da rede Discover (``3088``-``3094``, ``3096``-``3102``, ``3112``-``3120``,
``3158``-``3159``, ``3337``-``3349``) com 16 a 19; China T-Union ``31`` com 19; Discover ``6011``,
``622126``-``622925``, ``624000``-``626999``, ``628200``-``628899``, ``644``-``649`` e ``65`` com
16 a 19; UnionPay ``62`` com 14 a 19; Mir ``2200``-``2204`` com 16 a 19; BORICA ``2205`` com 16;
Maestro ``50``, ``56``-``69`` e ``493698`` com 13 a 19; Elo, Hipercard e Hiper nas faixas
publicadas, com 16; Aura ``50`` com 16 a 19; UATP ``1`` com 15.

Lado seguro (detectar mais) nas incertezas: Visa soma os comprimentos das duas fontes (18 só na
braintree); Maestro usa a faixa larga antiga (``50``, ``56``-``69``), que cobre também Verve,
RuPay, GPN, Dankort, InterPayment, InstaPayment, UkrCard e as bandeiras brasileiras de prefixo 6
sem tabela pública completa; Diners inclui ``3095`` e ``39`` da rede Discover; as faixas JCB da
rede Discover são **faixa incerta incluída** (não conferidas offline na lista atual). Ficam de
fora a enRoute (``2014``, ``2149``, inativa) e tudo com primeiro dígito 7 a 9 (GPN ``7``-``9``,
UnionPay e RuPay ``81``-``82``, Uzcard ``8600``, Troy ``9792``, Humo ``9860``), como na versão
anterior; ``1946`` (GPN) também, e ``1800`` (JCB) só com 15 dígitos, pela faixa UATP ``1``; o
JCB legado ``2131`` com 15 dígitos também fica de fora. **Faixa não listada não é cartão.** O guarda
contra lacuna é uma lista de bandeiras ativas das fontes, independente desta tabela, nos testes.

Alcance da redação: só texto livre
----------------------------------

A redação vale **só para campo de texto livre**: corpo de mensagem, nota, legenda, descrição
digitada. **Nunca** se aplica a id, telefone, ``wa_id``, chave de idempotência nem a outro campo
estruturado de payload do provedor. Telefone E.164 brasileiro (13 dígitos começando por ``55``,
como o ``wa_id`` e o ``from`` do WhatsApp) não é mais redigido: ``55`` é Mastercard, que só tem
16 dígitos (antes da tabela, cerca de 1 em 10 era redigido pelo acaso do Luhn). Telefone
estrangeiro de 13 dígitos que comece por 4 (comprimento de Visa), por ``50``, ``56``-``59`` ou 6
(faixa Maestro), e id numérico de 16 dígitos com prefixo de bandeira ainda passam no Luhn cerca de
1 em 10 vezes. Redigir o payload
estruturado inteiro trocaria esse ``from`` pelo marcador, e a mensagem ficaria sem resposta sem
alerta (critério 6 do ``AGENTS.md``). Redija o campo de texto livre; o campo estruturado é validado
pelo contrato dele e protegido pela classe de dado (ADR-37).

Como o texto livre é lido para achar cartão
-------------------------------------------

* **Grupo** é uma sequência de dígitos (``\\d``: ASCII ou outro sistema decimal Unicode, como
  dígitos de largura total). Dígitos colados formam um número só.
* Dois grupos seguidos se juntam quando o que há entre eles é só separador: até
  ``SEPARADORES_POR_INTERVALO`` caracteres visíveis entre espaço de qualquer tipo (NBSP, tabulação,
  quebra de linha), hífen, traço Unicode ou sinal de menos, ponto, barra, sublinhado, preenchimento
  hangul (U+3164, U+115F) ou braille em branco (U+2800); caracteres de formato e marcas invisíveis
  (largura zero, word joiner, BOM, hífen suave, seletor de variação) não contam e não separam.
  Vírgula, dois-pontos e os demais só juntam na forma impressa, abaixo.
* **Toda** janela de grupos consecutivos com forma de cartão é candidata, inclusive as que se
  sobrepõem. O achado é a **união** das janelas válidas que se tocam: o cartão sai inteiro mesmo
  quando um número vizinho forma outro cartão de bandeira com parte dele (``55xx`` antes dos 12
  primeiros dígitos de um Visa dá um Mastercard de 16). O preço é redigir o vizinho junto; para
  quem grava texto, errar para o lado de esconder é o lado seguro.
* **Sequência colada** (ADR-103) é a de grupos sem separador visível entre eles (invisível não
  separa). Com 14 a 23 dígitos, os prefixos de 13 a 19 dígitos dela são testados com o mesmo
  critério (prefixo da tabela, comprimento da bandeira e Luhn); se um passa, a sequência inteira é
  achada, e o CVV ou a validade colados saem junto. Só no começo da sequência: dígito colado antes
  do cartão muda o prefixo.
* **Forma impressa** (ADR-111) são os grupos 4-4-4-4, 4-6-5 e 4-6-4, com o mesmo separador repetido
  (qualquer um, até seis caracteres visíveis: vírgula, ``*``, ``<br>``, linha em branco, aspas e
  vírgula de lista JSON) ou com os separadores comuns do item acima. Luhn e bandeira valem para os
  dígitos dos grupos. CVV, validade ou os dois podem vir colados e saem junto: até 10 dígitos
  depois do último grupo; antes do primeiro, 3, 4 ou 6 a 10, ou o ano de ``12/27``. Um ou dois
  dígitos a mais antes do primeiro grupo não valem: é a forma de celular ao lado de fixo, de campo
  de boleto e de lista de ids de 6 dígitos.
* **Campo de cadastro** (ADR-114) fecha a corrida: as janelas de grupos não o atravessam, então
  celular, CPF e CEP do mesmo cadastro não se juntam num cartão. É a linha que só tem CPF
  (``NNN.NNN.NNN-NN``), CEP (``NNNNN-NNN``, ``NN.NNN-NNN``), telefone com DDD que existe (hífen ou
  espaço no meio, parênteses e ``+55`` opcionais) ou celular ``9NNNN-NNNN``. No meio da linha, só
  CPF e celular com DDD e hífen, com espaço antes e espaço, vírgula ou ponto e vírgula depois: CEP e
  celular sem DDD têm ali a mesma forma do fim de um Amex com CVV depois de hífen. Dígito que não é
  ASCII e invisível no meio não formam campo. A forma impressa atravessa o campo, que então sai
  inteiro.
* Invisível não separa os grupos de um cartão, mas pode estar entre dois números: a sequência colada
  e a forma impressa são lidas com e sem ele, e dois cartões que só ele separa saem os dois. Quando
  um achado corta uma sequência dessas ou um E2E do Pix (abaixo), o que sobra é lido de novo:
  redigir duas vezes dá o mesmo que redigir uma.

Formatos ambíguos e como ficam
------------------------------

* 24 dígitos ou mais sem nada entre eles são identificador, não cartão. Cartão seguido de dígitos
  colados (CVV, validade ou os dois, até 23 dígitos no total) é achado inteiro; com separador antes
  do CVV, o cartão é achado e o CVV, grupo à parte, em geral fica no texto.
* Fora da forma impressa, vírgula e dois-pontos não juntam grupos: preservam valores
  (``1.234,50``) e horários.
* Fora da forma impressa, mais de ``SEPARADORES_POR_INTERVALO`` separadores visíveis seguidos não
  juntam grupos (colunas, parágrafos e tabelas).
* A janela exata da máscara do CNPJ (``NN.NNN.NNN/NNNN-NN``) nunca é cartão, mesmo passando no
  Luhn. Com número vizinho separado por espaço ou ponto, outra janela inclui parte do CNPJ e é
  redigida (``NN.NNN.NNN/NNNN-NN NN``: 5,7% dos CNPJs com vizinho de dois dígitos); os mesmos 14
  dígitos sem a máscara são tratados como cartão quando eles, ou os 13 primeiros, têm forma de
  cartão.
* O número de um **identificador de transação do Pix** (E2E) completo nunca é sequência colada:
  ``E`` (``D`` na devolução), 8 dígitos, ``AAAAMMDDHHMM`` de data que existe e 11 alfanuméricos,
  sem letra nem dígito dos lados. Sem a exceção, de 9% a cerca de metade dos E2E de instituição com
  prefixo de bandeira saíam como cartão (15% com código sorteado); com ela, 0%, como antes da
  ADR-103. Qualquer desvio (um caractere a mais ou a menos, invisível no meio) volta à regra comum,
  então ``E`` colado em cartão com validade continua achado. O preço é o cartão com ``E`` antes e
  validade depois que complete os 32 caracteres e forme uma data: cerca de 1 em 5 mil dos que têm
  esse tamanho exato, nenhum dos outros. As demais regras valem também dentro do E2E.
* EAN brasileiro (começa por 7), CPF (11 dígitos), datas e versões curtas ficam de fora pelo
  tamanho ou pelo prefixo. UUID quase sempre fica de fora pelas letras entre os grupos, mas
  cerca de 0,1% tem dígitos vizinhos que formam candidato e é redigido em parte.
* Número comum (sozinho ou juntado pelos separadores) com prefixo e comprimento de bandeira que
  passe no Luhn é redigido. Falsos positivos medidos com o mesmo gerador antes e depois da tabela
  (20 mil casos cada), aceitos como erro do lado seguro **em texto livre** (em campo estruturado
  não se redige, veja acima): ``wa_id`` e ``+55 DD 9XXXX-XXXX``, de 9,7% a 0%; epoch em
  milissegundos depois de 2033, de 9,7% a 0%; EAN-14 começando por 2, de 10,2% a 0%; chave da NF-e
  em grupos de 4, de 37% a 30%; linha digitável de boleto, de 30% a 19%; versão como
  ``N.N.NNNNN.NNNNNNNN``, de 15% a 7,4%; lista de ids de 6 dígitos separados por espaço, de 14% a
  9,1%; protocolo de 16 dígitos aleatório, de 5,3% a 4,2%; CNPJ sem máscara, de 5% a 1,8%;
  telefone estrangeiro de 13 dígitos começando por 4 ou 6, 9,6% (sem mudança); UUID, 0,1%.
* A detecção colada (ADR-103) aumenta o falso positivo de número colado de 14 a 23 dígitos. Medido
  com amostra sintética (20 mil casos por categoria, semente fixa, antes e depois): protocolo
  aleatório de 14 dígitos, de 1,8% a 4,3%; de 16, de 3,8% a 10,2%; de 19, de 3,0% a 15,5%; de 20 a
  23, de 0% a cerca de 16%; id numérico de 15 a 19 dígitos, de 3,3% a 13,2%; id de 18 ou 19
  começando por 1, de 0% a 10%; CNPJ sem máscara, de 1,8% a 3,9%; EAN-14, de 1,9% a 4,2%; epoch em
  microssegundos ou nanossegundos, de 0,1% a cerca de 6,7%; linha digitável de boleto, de 18,8% a
  20,8%; ``wa_id`` brasileiro colado a ramal, de 3,4% a 6,7%; Pix copia e cola com chave aleatória,
  de 0,04% a 5,5% com valor e a 12% sem valor. Sem mudança: ``wa_id`` (0%), carimbo
  ``AAAAMMDDHHMMSS`` (0%, prefixo ``20`` fora da tabela), número de 24 dígitos ou mais e tudo o que
  já vem em grupos curtos (chave da NF-e em grupos, lista de ids, UUID, telefone de 13 dígitos).
* O campo de cadastro (ADR-114) tira o falso positivo do cadastro com pontuação. Medido com amostra
  sintética (20 mil casos por formato, antes e depois): celular, CPF e CEP pontuados, número e
  apartamento em linhas, de 26% a 44% conforme o telefone, a 0%; a mesma lista numa linha só, de 31%
  a 2,1% (o CEP segue juntando com o número); CEP sem hífen e o resto pontuado, de 22% a 40%, a 2%.
  **Dígitos sem pontuação** não formam campo, porque celular ou CPF de 11 dígitos e CEP de 8 são
  também o resto de um cartão cortado em linhas: CPF e CEP assim, de 7,5% a 13%, a 5%; com o celular
  também, 5% (7,7% em ordem sorteada), sem mudança.
* A forma impressa (ADR-111) aumenta o falso positivo de números que caem nos mesmos grupos. O
  principal é a **lista de números de 4 dígitos com o mesmo separador**, que antes só era redigida
  com separador comum. Medido com amostra sintética
  (20 mil casos por categoria, semente fixa, ``main`` antes e depois): quatro preços com vírgula, de
  0% a 4,4% (4,1% se os valores baixos são mais frequentes); o mesmo com ``;``, ``R$`` por linha
  ou ``SKU`` antes do número, cerca de 4,4%; oito preços com vírgula, de 0% a 20% (com espaço já
  eram 20%); quatro números seguidos de pedido com vírgula, de 0% a 9%, e oito, de 0% a 37% (com
  espaço já eram 37%); dois carimbos ``AAAAMMDD HHMMSS`` separados só por espaço, de 0% a 2,5%;
  IPv6, de 0% a 0,03%. Também sobe quando um número maior ocupa o lugar do primeiro ou do último
  grupo: agência, conta e CPF sem máscara (4-6-11), de 1,9% a 6,4%; CPF sem máscara seguido de três
  códigos de 4, de 6,1% a 9,8%, e celular sem máscara, de 10% a 13,5%; CEP sem hífen ou EAN seguido
  de três códigos de 4 com vírgula, de 0% a 4%. Sem mudança pela forma impressa: três preços,
  valores com centavos, horários, datas, anos, CEP, CPF, CNPJ, EAN e telefones (sozinhos ou entre
  si), listas de ids de 5 ou 6 dígitos, boleto, NF-e, UUID e as categorias dos itens anteriores.
  Número com caractere invisível no meio é lido também trecho a trecho, com a taxa que os trechos
  teriam separados.

Limites aceitos (ADR-111, pela pessoa que orienta o projeto, 2026-12-22)
------------------------------------------------------------------------

Continuam passando, não bloqueiam entrega e não viram issue; cada um tem teste que o documenta:

* cartão dividido por palavras (oito dígitos, ``e depois``, os outros oito);
* dois cartões colados (32 dígitos sem nada entre eles, nem invisível);
* dígitos colados antes do número inteiro (CVV ou validade e, sem separador, o cartão).

E um falso positivo: lista de quatro preços de 4 dígitos separados por vírgula é redigida às vezes
(medida acima).

Risco residual medido (não detectado no v1)
-------------------------------------------

* Cartão de bandeira desconhecida (prefixo fora de ``FAIXAS_DE_BANDEIRA``) ou com comprimento que a
  tabela não dá para a bandeira deixa de ser detectado: bandeira nova, faixa nova de bandeira
  conhecida e PAN de tamanho fora do padrão passam. Bandeira de primeiro dígito 7 a 9 nunca foi
  detectada. Faixa nova entra na tabela com teste e nota no
  changelog.
* Cartão colado a mais dígitos do que cabem em 23: PAN de 16 com validade ``MMAA`` e código de 4
  dígitos (24) ou com validade ``MMAAAA`` e CVV (25).
* PAN que não tem forma impressa (13, 17, 18 ou 19 dígitos) em grupos com separador incomum, ou com
  CVV colado ao último grupo.
* Cartão fora da forma impressa em que uma parte tem a forma de um campo de cadastro (ADR-114).
  Passam sempre os cinco últimos dígitos com o CVV depois de hífen, sozinhos na linha
  (``NNNNN-NNN``: Amex em 10 e 5, Visa em 11 e 5), e a parte com a forma de CPF pontuado. Passam em
  cerca de 65% das vezes os dois últimos dígitos separados e seguidos, na mesma linha, de celular
  sem DDD, porque viram o DDD dele (cartão de dois em dois dígitos, Diners em 4-4-4-2). De 150 mil
  cartões cortados e separados ao acaso, 91 (0,06%).
* Grupos impressos com separador de mais de seis caracteres (``</td><td>``, JSON com recuo), com
  separadores incomuns diferentes entre si, com dígito no separador (``%20``, ``&#32;``) ou, colados
  antes do primeiro grupo, com um dígito, mais de dez, ou dois ou cinco que não sejam o ano de
  ``12/27``, sem ou com CVV.
* ``12/27`` colado depois do último grupo: o cartão e o mês saem, mas o que vem depois da barra (ano
  e, se houver, CVV) fica no texto.
* Outros agrupamentos (8-8, 4-12, 6-10, 4-4-8, 12-4; Amex em 4-4-4-3, Diners em 4-4-4-2) com CVV
  ou validade colados ou com vírgula; dígitos um a um ou de dois em dois com vírgula; grupos
  impressos com um separador incomum, ou de mais de três caracteres, só no meio (linha em branco com
  espaços entre as metades); mais de 10 dígitos colados depois do último grupo.

Decisões resolvidas (pela pessoa que orienta o projeto, 2026-12-15)
-------------------------------------------------------------------

* ADR-102: bandeiras de primeiro dígito 7 a 9 (UnionPay e RuPay ``81``-``82``, GPN, Troy
  ``9792``) continuam fora de ``FAIXAS_DE_BANDEIRA``; reabre se uma loja atender público
  estrangeiro ou uma delas passar a circular no Brasil.
* ADR-103: prefixos de 13 a 19 dígitos de sequências coladas de 14 a 23 dígitos são testados (veja
  "Sequência colada"), só em texto livre, com o falso positivo medido acima e no changelog. Fica
  fora deste módulo a mensagem fixa de segurança que o servidor manda quando acha cartão (ADR-24,
  etapa do core).
* ADR-111: a forma do cartão impresso (4-4-4-4, 4-6-5 e 4-6-4) é reconhecida com o mesmo separador
  repetido de até seis caracteres e com CVV ou validade colados (veja "Forma impressa"), com os
  limites aceitos acima.

O custo é linear no tamanho do texto: as expressões não têm retrocesso aninhado, cada início de
janela olha no máximo 19 dígitos e consulta a tabela IIN por dicionário, com prefixos de até 8
dígitos, cada sequência colada de 14 a 23 dígitos testa no máximo sete prefixos, a forma impressa
testa três formas de no máximo quatro blocos a partir de cada número do texto e o campo de cadastro
é procurado linha a linha, com expressões de tamanho limitado.

Só biblioteca padrão. O módulo descreve e calcula; quem aplica a regra é quem consome.
"""

from __future__ import annotations

import hashlib
import hmac
import re
import unicodedata
from collections.abc import Iterable
from datetime import datetime
from enum import StrEnum
from itertools import accumulate
from typing import Final, NamedTuple

TAMANHO_MINIMO_DA_CHAVE: Final = 32
"""Bytes mínimos da chave do índice cego (256 bits)."""

MARCADOR_CARTAO: Final = "<cartao-redigido>"

SEPARADORES_POR_INTERVALO: Final = 3
"""Máximo de separadores comuns visíveis entre dois grupos de dígitos do mesmo número de cartão.

Na forma do cartão impresso, o mesmo separador repetido pode ter até seis (ADR-111)."""

_PREFIXO_DA_MENSAGEM: Final = b"fizzit/indice-cego/v1"
_SEPARADOR: Final = b"\x1f"
_VERSAO_MAXIMA: Final = 0xFFFF  # a versão entra na mensagem em dois bytes


class FinalidadeDoIndice(StrEnum):
    """Que identificador o índice cego cobre. Versão: v1.

    A finalidade entra na mensagem do HMAC: o mesmo texto indexado para duas finalidades gera
    índices diferentes, então um vazamento de uma coluna não serve para cruzar com outra.
    Valor novo entra aqui com nota no changelog; não indexe atributo de baixa cardinalidade
    (data de nascimento, sexo, estado): o índice cego vaza por frequência.
    """

    TELEFONE = "telefone"
    EMAIL = "email"
    DOCUMENTO = "documento"


class IdentificadorInvalido(ValueError):
    """O valor não tem o formato da finalidade; não se indexa o que não se consegue normalizar."""


class ChaveDeIndiceInvalida(ValueError):
    """Chave curta demais. O texto da exceção nunca inclui a chave."""


def _sem_invisiveis(valor: str) -> str:
    """Tira caracteres de formato (largura zero, word joiner, BOM, hífen suave)."""
    return "".join(c for c in valor if unicodedata.category(c) != "Cf")


def _digitos_ascii(valor: str, *, separadores: frozenset[str]) -> str:
    """Converte dígitos decimais Unicode e recusa qualquer caractere fora do formato."""
    digitos: list[str] = []
    for caractere in valor:
        if caractere.isdecimal():
            digitos.append(str(unicodedata.decimal(caractere)))
        elif caractere != " " and caractere not in separadores:
            raise IdentificadorInvalido("identificador contém caractere fora do formato")
    return "".join(digitos)


def _nfkc_sem_digitos_de_compatibilidade(valor: str) -> str:
    """Aplica NFKC sem converter símbolos numéricos em dígitos nem sinais compatíveis em ``+``.

    Recusa o caractere que NFKC dobraria para dígito decimal (circundado, superscrito) ou para
    ``+`` sem ser o ``+`` ASCII (U+207A, U+208A, U+FB29, U+FE62, U+FF0B): a compatibilidade
    Unicode vale só para separadores (issue #30).
    """
    for caractere in valor:
        normalizado = unicodedata.normalize("NFKC", caractere)
        if (not caractere.isdecimal() and any(c.isdecimal() for c in normalizado)) or (
            caractere != "+" and "+" in normalizado
        ):
            raise IdentificadorInvalido("identificador contém caractere fora do formato")
    return unicodedata.normalize("NFKC", valor)


def normalizar_telefone(valor: str) -> str:
    """Só dígitos ASCII com código do país (``5511...``).

    Dígitos decimais Unicode (largura total, árabe-índicos) viram ASCII; espaços ASCII, parênteses
    e hífen são separadores. A compatibilidade Unicode (NFKC) vale só para separadores: aceita
    pontuação compatível que vira esses separadores, mas dígitos circundados/superscritos não
    viram dígitos e sinal de mais compatível (largura completa ``＋``, pequeno, sobrescrito,
    subscrito) não vira ``+``. Letras, outros espaços e símbolos são recusados, nunca
    descartados. Com ``+`` ASCII
    explícito, o número já é internacional: nunca ganha ``55`` (7 a 15 dígitos, sem começar por 0).
    Sem ``+``: o prefixo
    ``00`` sai; um único ``0`` de tronco do formato nacional brasileiro (``(011) 9XXXX-XXXX``) sai
    quando sobram 10 ou 11 dígitos; com 10 ou 11 dígitos, assume Brasil e acrescenta ``55``.
    Ambíguo e não tratado: ``00`` seguido de 10 ou 11 dígitos é lido como nacional (número
    estrangeiro curto precisa do ``+``), e código de operadora (``0 XX 11 …``) não é removido.
    """
    texto = _nfkc_sem_digitos_de_compatibilidade(_sem_invisiveis(valor)).strip(" ")
    internacional = texto.startswith("+")
    if internacional:
        texto = texto[1:]
    digitos = _digitos_ascii(texto, separadores=frozenset("()-"))
    if internacional:
        if not 7 <= len(digitos) <= 15 or digitos.startswith("0"):
            raise IdentificadorInvalido("telefone fora do formato internacional")
        return digitos
    if digitos.startswith("00"):
        digitos = digitos[2:]
    elif digitos.startswith("0") and len(digitos) in (11, 12):
        digitos = digitos[1:]
    if len(digitos) in (10, 11):
        digitos = "55" + digitos
    if not 12 <= len(digitos) <= 15:
        raise IdentificadorInvalido("telefone fora do formato internacional")
    return digitos


def normalizar_email(valor: str) -> str:
    """Forma canônica para igualdade: exatamente um ``@`` com algo dos dois lados.

    Tira caracteres de formato (largura zero, word joiner, BOM), aplica NFKC (largura total vira
    ASCII, ``＠`` vira ``@``), casefold e de novo NFKC, tira espaços das pontas e um ponto final do
    domínio (``example.com.``). Não normaliza: pontos e ``+etiqueta`` da parte local (dependem do
    provedor), domínio internacional em Unicode contra punycode (``xn--``) e parte local entre
    aspas; esses formatos geram índices diferentes.
    """
    texto = unicodedata.normalize("NFKC", _sem_invisiveis(valor)).strip().casefold()
    texto = unicodedata.normalize("NFKC", texto)
    local, arroba, dominio = texto.partition("@")
    dominio = dominio.removesuffix(".")
    if (
        not (local and arroba and dominio)
        or "@" in dominio
        or dominio.startswith(".")
        or dominio.endswith(".")
        or any(c.isspace() for c in texto)
    ):
        raise IdentificadorInvalido("e-mail fora do formato")
    return f"{local}@{dominio}"


def normalizar_documento(valor: str) -> str:
    """CPF (11 dígitos) ou CNPJ numérico (14), sem pontuação.

    Aceita as máscaras documentadas com ponto, barra, hífen ASCII e espaços ASCII. Dígitos
    decimais Unicode viram ASCII; letras, sinais, outros espaços e demais símbolos são recusados
    em vez de descartados. CNPJ
    alfanumérico não faz parte da normalização do índice cego v1.
    """
    texto = _sem_invisiveis(valor)
    digitos = _digitos_ascii(texto, separadores=frozenset("./-"))
    if len(digitos) not in (11, 14):
        raise IdentificadorInvalido("documento precisa ter 11 (CPF) ou 14 (CNPJ) dígitos")
    return digitos


_NORMALIZADORES: Final = {
    FinalidadeDoIndice.TELEFONE: normalizar_telefone,
    FinalidadeDoIndice.EMAIL: normalizar_email,
    FinalidadeDoIndice.DOCUMENTO: normalizar_documento,
}


def indice_cego(
    finalidade: FinalidadeDoIndice, valor: str, *, chave: bytes, versao: int = 1
) -> str:
    """Índice cego de ``valor`` para a ``finalidade``: ``v<versao>:<64 hex>``.

    Normaliza antes de calcular, então o telefone com e sem pontuação ou código do país dá o mesmo
    índice. ``chave`` é a chave do índice **da conta** (nunca uma chave global). ``versao`` vai no
    resultado para permitir rotação: reindexar é gravar o índice novo e abandonar o antigo.
    Levanta ``ChaveDeIndiceInvalida`` (chave curta), ``IdentificadorInvalido`` (valor fora do
    formato) e ``ValueError`` (versão fora de 1 a 65535). Determinístico; sem efeito colateral.
    """
    if len(chave) < TAMANHO_MINIMO_DA_CHAVE:
        raise ChaveDeIndiceInvalida(f"chave do índice precisa de {TAMANHO_MINIMO_DA_CHAVE} bytes")
    if not 1 <= versao <= _VERSAO_MAXIMA:
        raise ValueError(f"versão do índice vai de 1 a {_VERSAO_MAXIMA}")
    normalizado = _NORMALIZADORES[finalidade](valor)
    mensagem = _SEPARADOR.join(
        (
            _PREFIXO_DA_MENSAGEM,
            finalidade.value.encode(),
            versao.to_bytes(2, "big"),
            normalizado.encode(),
        )
    )
    return f"v{versao}:" + hmac.new(chave, mensagem, hashlib.sha256).hexdigest()


def indices_iguais(esquerda: str, direita: str) -> bool:
    """Compara dois índices em tempo constante."""
    return hmac.compare_digest(esquerda.encode(), direita.encode())


# --- Cartão ------------------------------------------------------------------------------------

_DIGITOS: Final = re.compile(r"\d+")
_DIGITOS_DE_CARTAO: Final = range(13, 20)
_MAXIMO_DE_DIGITOS: Final = _DIGITOS_DE_CARTAO[-1]
# ADR-103: sequência colada de 14 a 23 dígitos (19 do maior PAN + 4 de CVV ou validade) tem os
# prefixos de 13 a 19 testados; com 24 ou mais é identificador.
_COLADA_MINIMA: Final = 14
_COLADA_MAXIMA: Final = 23
_MAIOR_PREFIXO: Final = 8  # o prefixo mais longo da tabela IIN (Hiper, 8 dígitos)
_DOBRO_DE_LUHN: Final = str.maketrans("0123456789", "0246813579")
# Sinal de menos (U+2212), preenchimentos hangul (U+3164, U+115F) e braille em branco (U+2800)
# aparecem como traço ou espaço e não são espaço nem traço para o Unicode.
_SEPARADORES_VISIVEIS: Final = frozenset("-./_" + "\u2212\u3164\u115f\u2800")
# Formato (Cf: largura zero, word joiner, BOM, hífen suave) e marcas (Mn, Me: seletor de variação,
# keycap) não aparecem como separação e não podem esconder o cartão.
_CATEGORIAS_INVISIVEIS: Final = frozenset({"Cf", "Mn", "Me"})
_MASCARA_DO_CNPJ: Final = ((2, 3, 3, 4, 2), (".", ".", "/", "-"))
# Identificador de transação do Pix (E2E): ``E`` (``D`` na devolução), código da instituição de 8
# dígitos, ``AAAAMMDDHHMM`` e 11 alfanuméricos. Só vale inteiro, sem letra nem dígito dos lados.
_E2E_DO_PIX: Final = re.compile(
    r"(?<![^\W_])[ED][0-9]{8}(20[0-9]{2})([0-9]{2})([0-9]{2})([0-9]{2})([0-9]{2})"
    r"[0-9A-Za-z]{11}(?![^\W_])"
)
# ADR-111: grupos do cartão impresso depois do primeiro, que é sempre de 4: os do meio e o último.
_FORMAS_IMPRESSAS: Final = (([4, 4], 4), ([6], 5), ([6], 4))
_SEPARADOR_REPETIDO_MAXIMO: Final = 6
# Colado aos grupos: CVV (3 ou 4), validade (MMAA ou MMAAAA) ou os dois, até 10 dígitos. Depois do
# último grupo vale qualquer quantidade, como na sequência colada. Antes do primeiro só valem esses
# tamanhos: 1 ou 2 dígitos a mais são a forma do celular (9NNNN-NNNN), do boleto e de lista de ids.
_COLADOS_MAXIMO: Final = 10
_COLADOS_ANTES: Final = frozenset({0, 3, 4, *range(6, _COLADOS_MAXIMO + 1)})
_COLADOS_ANTES_COM_MES: Final = frozenset({2, 5})  # o ano de ``12/27``, sem ou com CVV
_BLOCO_LONGO: Final = _COLADA_MAXIMA + 1  # um a mais que o maior bloco que ainda serve
# ADR-114: campo de cadastro com pontuação, só com dígito ASCII e DDD que existe.
_DDD: Final = r"(?:1[1-9]|2[12478]|3[1-578]|4[1-9]|5[1345]|6[1-9]|7[134579]|8[1-9]|9[1-9])"
_DDI: Final = r"(?:\+?55 ?)?"
# Linha inteira: telefone com DDD, celular sem DDD e CEP.
_LINHA_DE_CADASTRO: Final = re.compile(
    rf"\s*({_DDI}(?:\({_DDD}\) ?|{_DDD}[ -])(?:9 ?)?[0-9]{{4}}[- ][0-9]{{4}}"
    r"|9[0-9]{4}-[0-9]{4}|[0-9]{5}-[0-9]{3}|[0-9]{2}\.[0-9]{3}-[0-9]{3})\s*"
)
# Em qualquer ponto da linha: só CPF e celular com DDD. CEP e celular sem DDD têm a forma do fim de
# um Amex com CVV depois de hífen (NNNN NNNNNN NNNNN-NNN).
_CADASTRO_NA_LINHA: Final = re.compile(
    r"(?<!\S)([0-9]{3}\.[0-9]{3}\.[0-9]{3}-[0-9]{2}"
    rf"|{_DDI}(?:\({_DDD}\) ?|{_DDD} )9[0-9]{{4}}-[0-9]{{4}})(?![^\s,;])"
)


class FaixaDeBandeira(NamedTuple):
    """Faixa de prefixo (IIN) de uma bandeira e os comprimentos de PAN que ela emite. Versão: v1.

    ``inicio`` e ``fim`` têm o mesmo número de dígitos e valem inclusive: o PAN pertence à faixa
    quando os primeiros ``len(inicio)`` dígitos dele estão entre os dois. ``fonte`` diz de onde a
    faixa veio, para revisão.
    """

    bandeira: str
    inicio: str
    fim: str
    comprimentos: frozenset[int]
    fonte: str


_WIKIPEDIA: Final = "Wikipedia, 'Payment card number', tabela de IIN (consulta 2026-12)"
_WIKIPEDIA_ANTIGA: Final = (
    "Wikipedia, 'Payment card number', Maestro 50 e 56-69 com 12 a 19 dígitos (versões até 2016); "
    "faixa larga adotada pelo lado seguro"
)
_BRAINTREE: Final = "braintree/credit-card-type (MIT), padrões de BIN públicos (consulta 2026-12)"
_DISCOVER: Final = (
    "Discover Global Network, faixas aceitas na rede (Diners 300-305, 3095, 36, 38-39; Discover "
    "624000-626999 e 628200-628899)"
)
_JCB_NA_DISCOVER: Final = (
    "Discover Global Network, faixas JCB aceitas na rede; faixa incerta incluída pelo lado seguro "
    "(não conferida offline na lista atual)"
)
_VISA_18: Final = (
    "Wikipedia (Visa 13, 16, 19) e braintree/credit-card-type (Visa 16, 18, 19): união das duas"
)
_AURA: Final = (
    "validadores públicos de bandeira brasileira (Aura: 50, 16 a 19); incerta, coberta também por "
    "Maestro 50 com 13 a 19"
)
_16: Final = frozenset({16})
_13_A_19: Final = frozenset(range(13, 20))
_14_A_19: Final = frozenset(range(14, 20))
_16_A_19: Final = frozenset(range(16, 20))


def _faixas(
    bandeira: str, comprimentos: frozenset[int], fonte: str, *faixas: str
) -> tuple[FaixaDeBandeira, ...]:
    """``"51-55"`` vira a faixa de 51 a 55; ``"34"`` vira a faixa de um prefixo só."""
    resultado = []
    for faixa in faixas:
        inicio, _, fim = faixa.partition("-")
        resultado.append(FaixaDeBandeira(bandeira, inicio, fim or inicio, comprimentos, fonte))
    return tuple(resultado)


FAIXAS_DE_BANDEIRA: Final[tuple[FaixaDeBandeira, ...]] = (
    *_faixas("Visa", frozenset({13, 16, 18, 19}), _VISA_18, "4"),
    *_faixas("UATP", frozenset({15}), _WIKIPEDIA, "1"),
    *_faixas("Mastercard", _16, _WIKIPEDIA, "51-55", "2221-2720"),
    *_faixas("American Express", frozenset({15}), _WIKIPEDIA, "34", "37"),
    *_faixas("Diners", _14_A_19, _DISCOVER, "300-305", "3095", "36", "38-39"),
    *_faixas("JCB", _16_A_19, _WIKIPEDIA, "3528-3589"),
    *_faixas("JCB", _16_A_19, _BRAINTREE, "2131"),
    *_faixas(
        "JCB",
        _16_A_19,
        _JCB_NA_DISCOVER,
        "3088-3094",
        "3096-3102",
        "3112-3120",
        "3158-3159",
        "3337-3349",
    ),
    *_faixas("Discover", _16_A_19, _WIKIPEDIA, "6011", "622126-622925", "644-649", "65"),
    *_faixas("Discover", _16_A_19, _DISCOVER, "624000-626999", "628200-628899"),
    *_faixas("UnionPay", _14_A_19, _BRAINTREE, "62"),
    *_faixas("China T-Union", frozenset({19}), _WIKIPEDIA, "31"),
    *_faixas("Mir", _16_A_19, _WIKIPEDIA, "2200-2204"),
    *_faixas("BORICA", _16, _WIKIPEDIA, "2205"),
    *_faixas("Maestro", _13_A_19, _WIKIPEDIA_ANTIGA, "50", "56-69"),
    *_faixas("Maestro", _13_A_19, _BRAINTREE, "493698"),
    *_faixas(
        "Elo",
        _16,
        _BRAINTREE,
        "401178-401179",
        "431274",
        "438935",
        "451416",
        "457393",
        "457631-457632",
        "504175",
        "506699-506778",
        "509000-509999",
        "627780",
        "636297",
        "636368",
        "650031-650033",
        "650035-650051",
        "650405-650439",
        "650485-650538",
        "650541-650598",
        "650700-650718",
        "650720-650727",
        "650901-650978",
        "651652-651679",
        "655000-655019",
        "655021-655058",
    ),
    *_faixas("Hipercard", _16, _BRAINTREE, "384100", "384140", "384160", "606282"),
    *_faixas(
        "Hiper",
        _16,
        _BRAINTREE,
        "637095",
        "637568",
        "637599",
        "637609",
        "637612",
        "63737423",
        "63743358",
    ),
    *_faixas("Aura", _16_A_19, _AURA, "50"),
)
"""Tabela de bandeiras (IIN) aceita como cartão. Prefixo fora dela não é cartão (ADR-95).

Faixas que se sobrepõem somam os comprimentos (Elo dentro de Visa, Discover dentro de Maestro 6).
"""


def _indexar_faixas() -> dict[str, frozenset[int]]:
    por_prefixo: dict[str, frozenset[int]] = {}
    for faixa in FAIXAS_DE_BANDEIRA:
        largura = len(faixa.inicio)
        for numero in range(int(faixa.inicio), int(faixa.fim) + 1):
            prefixo = str(numero).zfill(largura)
            por_prefixo[prefixo] = por_prefixo.get(prefixo, frozenset()) | faixa.comprimentos
    return por_prefixo


_COMPRIMENTOS_POR_PREFIXO: Final = _indexar_faixas()
_LARGURAS_DE_PREFIXO: Final = tuple(sorted({len(p) for p in _COMPRIMENTOS_POR_PREFIXO}))
_SEM_BANDEIRA: Final[frozenset[int]] = frozenset()


def comprimentos_da_bandeira(digitos: str) -> frozenset[int]:
    """Comprimentos de PAN que a tabela IIN admite para o prefixo de ``digitos``.

    Olha só o começo (até 8 dígitos ASCII); não confere Luhn nem o tamanho de ``digitos``.
    Conjunto vazio quando o prefixo não é de bandeira da tabela. Função pura.
    """
    comprimentos = _SEM_BANDEIRA
    for largura in _LARGURAS_DE_PREFIXO:
        if len(digitos) < largura:
            break
        achado = _COMPRIMENTOS_POR_PREFIXO.get(digitos[:largura])
        if achado is not None:
            comprimentos = comprimentos | achado
    return comprimentos


class AchadoDeCartao(NamedTuple):
    """Trecho do texto (``texto[inicio:fim]``) que contém número de cartão.

    Pode incluir número vizinho que forme outro candidato com parte do cartão (união das janelas).
    """

    inicio: int
    fim: int


class _Grupo(NamedTuple):
    inicio: int
    fim: int
    digitos: str | None  # ASCII; None quando o grupo sozinho já passa de 19 dígitos
    separador: str  # separadores visíveis antes do grupo; vazio no começo da corrida


def passa_luhn(digitos: str) -> bool:
    """Algoritmo de Luhn; falso para texto vazio ou com caractere que não seja dígito ASCII."""
    if not digitos.isascii() or not digitos.isdigit():
        return False
    invertido = digitos[::-1]
    soma = sum(map(int, invertido[0::2])) + sum(map(int, invertido[1::2].translate(_DOBRO_DE_LUHN)))
    return soma % 10 == 0


def parece_numero_de_cartao(digitos: str) -> bool:
    """Dígitos ASCII com comprimento que a bandeira do prefixo emite, nem todos iguais, e Luhn.

    A bandeira vem de ``FAIXAS_DE_BANDEIRA`` (tabela IIN): prefixo fora da tabela ou comprimento
    que a bandeira não emite (``55`` com 13 dígitos, como o ``wa_id`` brasileiro) não é cartão.
    Todo comprimento aceito fica entre 13 e 19.

    Recusa o PAN em dígitos de largura total (ou outro sistema Unicode), que ``achar_cartoes``
    detecta porque converte para ASCII antes. Para texto, use ``achar_cartoes``.
    """
    return (
        len(digitos) in comprimentos_da_bandeira(digitos)
        and digitos.count(digitos[0]) != len(digitos)
        and passa_luhn(digitos)
    )


def _separadores_visiveis(intervalo: str) -> str | None:
    """Separadores visíveis do intervalo entre dois grupos, ou None se o intervalo não junta."""
    if intervalo == " " or intervalo in _SEPARADORES_VISIVEIS:
        return intervalo
    visiveis: list[str] = []
    for caractere in intervalo:
        if unicodedata.category(caractere) in _CATEGORIAS_INVISIVEIS:
            continue
        if not (
            caractere.isspace()
            or caractere in _SEPARADORES_VISIVEIS
            or unicodedata.category(caractere) == "Pd"
        ):
            return None
        visiveis.append(caractere)
        if len(visiveis) > SEPARADORES_POR_INTERVALO:
            return None
    return "".join(visiveis)


def _visiveis(intervalo: str, maximo: int) -> str | None:
    """Caracteres visíveis do intervalo entre dois números, ou None se passam de ``maximo``."""
    if intervalo.isascii():  # em ASCII tudo conta como visível
        return intervalo if len(intervalo) <= maximo else None
    visiveis = ""
    for caractere in intervalo:
        if unicodedata.category(caractere) in _CATEGORIAS_INVISIVEIS:
            continue
        if len(visiveis) == maximo:
            return None
        visiveis += caractere
    return visiveis


def _como_ascii(digitos: str) -> str:
    if digitos.isascii():
        return digitos
    return "".join(str(unicodedata.decimal(c)) for c in digitos)


def _campos_de_cadastro(texto: str) -> set[tuple[int, int]]:
    """Posições de CPF, telefone e CEP com pontuação (ADR-114), sem sobreposição."""
    campos: set[tuple[int, int]] = set()
    comeco = 0
    for linha in texto.splitlines(keepends=True):
        inteira = _LINHA_DE_CADASTRO.fullmatch(linha)
        for campo in [inteira] if inteira else _CADASTRO_NA_LINHA.finditer(linha):
            campos.add((comeco + campo.start(1), comeco + campo.end(1)))
        comeco += len(linha)
    return campos


def _encobrir(texto: str, trechos: Iterable[tuple[int, int]]) -> str:
    """Troca os trechos por letras, que não juntam grupos, sem mudar as posições do resto."""
    letras = list(texto)
    for inicio, fim in trechos:
        letras[inicio:fim] = "x" * (fim - inicio)
    return "".join(letras)


def _corridas(texto: str) -> list[list[_Grupo]]:
    """Grupos de dígitos do texto, juntados em corridas pelos separadores permitidos."""
    corridas: list[list[_Grupo]] = []
    anterior_fim: int | None = None
    for achado in _DIGITOS.finditer(texto):
        inicio, fim = achado.span()
        bruto = achado.group()
        digitos = _como_ascii(bruto) if len(bruto) <= _MAXIMO_DE_DIGITOS else None
        separador = (
            None if anterior_fim is None else _separadores_visiveis(texto[anterior_fim:inicio])
        )
        if separador is None:
            corridas.append([_Grupo(inicio, fim, digitos, "")])
        else:
            corridas[-1].append(_Grupo(inicio, fim, digitos, separador))
        anterior_fim = fim
    return corridas


def _e_mascara_de_cnpj(grupos: list[_Grupo]) -> bool:
    tamanhos, separadores = _MASCARA_DO_CNPJ
    return (
        tuple(len(g.digitos or "") for g in grupos) == tamanhos
        and tuple(g.separador for g in grupos[1:]) == separadores
    )


def _acumulada_por_paridade(valores: list[int], paridade: int) -> list[int]:
    """Soma acumulada (com zero inicial) só dos índices com a ``paridade`` dada."""
    filtrados = valores.copy()
    filtrados[1 - paridade :: 2] = [0] * len(filtrados[1 - paridade :: 2])
    return list(accumulate(filtrados, initial=0))


def _janelas_validas(corrida: list[_Grupo]) -> list[AchadoDeCartao]:
    """Toda janela de grupos consecutivos com forma de cartão, inclusive as sobrepostas.

    Mesmo critério de ``parece_numero_de_cartao``, calculado em tempo constante por janela com
    somas acumuladas, para que texto hostil (milhares de grupos curtos) continue linear.
    """
    fluxo = "".join(g.digitos or "" for g in corrida)
    # Grupo longo demais (None) fecha toda janela que chegue nele: fim marcado como infinito.
    inicios: list[int] = []
    fins: list[float] = []
    posicao = 0
    for grupo in corrida:
        inicios.append(posicao)
        posicao += len(grupo.digitos or "")
        fins.append(posicao if grupo.digitos is not None else float("inf"))
    # simples[p][k] e dobrados[p][k]: soma dos dígitos de índice com paridade p antes de k.
    valores = list(map(int, fluxo))
    dobros = list(map(int, fluxo.translate(_DOBRO_DE_LUHN)))
    simples = (_acumulada_por_paridade(valores, 0), _acumulada_por_paridade(valores, 1))
    dobrados = (_acumulada_por_paridade(dobros, 0), _acumulada_por_paridade(dobros, 1))
    # fim_da_repeticao[k]: primeiro índice depois de k com dígito diferente de fluxo[k].
    fim_da_repeticao = [len(fluxo)] * len(fluxo)
    for indice in range(len(fluxo) - 2, -1, -1):
        if fluxo[indice] == fluxo[indice + 1]:
            fim_da_repeticao[indice] = fim_da_repeticao[indice + 1]
        else:
            fim_da_repeticao[indice] = indice + 1

    janelas: list[AchadoDeCartao] = []
    for i, primeiro in enumerate(corrida):
        if primeiro.digitos is None:
            continue
        a = inicios[i]
        # A janela válida tem 13 dígitos ou mais sem grupo longo no meio, então os primeiros
        # ``_MAIOR_PREFIXO`` dígitos do fluxo a partir de ``a`` são dela.
        comprimentos = comprimentos_da_bandeira(fluxo[a : a + _MAIOR_PREFIXO])
        if not comprimentos:
            continue
        limite = a + max(comprimentos)
        repeticao = fim_da_repeticao[a]
        for j in range(i, len(corrida)):
            fim = fins[j]
            if fim > limite:
                break
            b = int(fim)
            if b - a not in comprimentos or repeticao >= b:
                continue
            # Luhn: o último dígito (b - 1) fica simples; dobra quem tem a outra paridade.
            p = (b - 1) % 2
            soma = simples[p][b] - simples[p][a] + dobrados[1 - p][b] - dobrados[1 - p][a]
            if soma % 10 == 0 and not (j - i == 4 and _e_mascara_de_cnpj(corrida[i : j + 1])):
                janelas.append(AchadoDeCartao(primeiro.inicio, corrida[j].fim))
    return janelas


class _Bloco(NamedTuple):
    """Unidade da sequência colada (ADR-103) e da forma impressa (ADR-111): um grupo de dígitos, ou
    vários colados por invisíveis."""

    inicio: int
    fim: int
    digitos: str  # ASCII, cortados em ``_BLOCO_LONGO``: com esse tamanho o bloco não serve
    separador: str | None  # visíveis antes do bloco; None no primeiro ou acima do máximo


def _grupos_como_blocos(texto: str) -> list[_Bloco]:
    """Um bloco por grupo de dígitos; separador vazio se só um invisível o separa do anterior."""
    blocos: list[_Bloco] = []
    for achado in _DIGITOS.finditer(texto):
        inicio, fim = achado.span()
        digitos = _como_ascii(texto[inicio : min(fim, inicio + _BLOCO_LONGO)])
        separador = (
            _visiveis(texto[blocos[-1].fim : inicio], _SEPARADOR_REPETIDO_MAXIMO)
            if blocos
            else None
        )
        blocos.append(_Bloco(inicio, fim, digitos, separador))
    return blocos


def _juntar_colados(grupos: list[_Bloco]) -> list[_Bloco]:
    """Junta os grupos que só caracteres invisíveis separam."""
    blocos: list[_Bloco] = []
    for grupo in grupos:
        if grupo.separador == "":
            anterior = blocos.pop()
            digitos = (anterior.digitos + grupo.digitos)[:_BLOCO_LONGO]
            grupo = _Bloco(anterior.inicio, grupo.fim, digitos, anterior.separador)
        blocos.append(grupo)
    return blocos


def _e_numero_de_e2e(texto: str, inicio: int) -> bool:
    """O número que começa em ``inicio`` é o de um E2E do Pix completo, com data e hora válidas."""
    e2e = _E2E_DO_PIX.match(texto, max(inicio - 1, 0))
    if e2e is None:
        return False
    ano, mes, dia, hora, minuto = map(int, e2e.groups())
    try:
        datetime(ano, mes, dia, hora, minuto)
    except ValueError:
        return False
    return True


def _janelas_coladas(texto: str, blocos: list[_Bloco]) -> list[AchadoDeCartao]:
    """Sequências coladas de 14 a 23 dígitos cujo prefixo de 13 a 19 tem forma de cartão (ADR-103).

    O achado é a sequência inteira: o CVV ou a validade colados saem junto. O número de um E2E do
    Pix completo não conta. Custo constante por sequência (no máximo 23 dígitos e sete prefixos).
    """
    return [
        AchadoDeCartao(bloco.inicio, bloco.fim)
        for bloco in blocos
        if _COLADA_MINIMA <= len(bloco.digitos) <= _COLADA_MAXIMA
        and any(parece_numero_de_cartao(bloco.digitos[:p]) for p in _DIGITOS_DE_CARTAO)
        and not _e_numero_de_e2e(texto, bloco.inicio)
    ]


def _colado_antes_e_de_cartao(blocos: list[_Bloco], i: int, quantos: int) -> bool:
    """Os ``quantos`` dígitos colados antes do primeiro grupo são CVV, validade ou os dois."""
    if quantos in _COLADOS_ANTES:
        return True
    return (
        quantos in _COLADOS_ANTES_COM_MES
        and i > 0
        and len(blocos[i - 1].digitos) <= 2
        and blocos[i].separador in ("/", "-", ".")
    )


def _janelas_impressas(blocos: list[_Bloco]) -> list[AchadoDeCartao]:
    """Grupos do cartão impresso (4-4-4-4, 4-6-5 e 4-6-4) com o que estiver colado neles (ADR-111).

    O PAN são os quatro últimos dígitos do primeiro bloco, os blocos do meio inteiros e os
    primeiros do último; o achado vai do começo do primeiro bloco ao fim do último, então CVV e
    validade colados saem junto. Custo constante por bloco: três formas de no máximo quatro blocos.
    """
    janelas: list[AchadoDeCartao] = []
    tamanhos = [len(bloco.digitos) for bloco in blocos]
    for i, primeiro in enumerate(blocos):
        if not _colado_antes_e_de_cartao(blocos, i, tamanhos[i] - 4):
            continue
        for meio, final in _FORMAS_IMPRESSAS:
            u = i + len(meio) + 1  # posição do último bloco
            if u >= len(blocos) or tamanhos[i + 1 : u] != meio:
                continue
            colados_depois = tamanhos[u] - final
            if not 0 <= colados_depois <= _COLADOS_MAXIMO:
                continue
            separadores = {bloco.separador for bloco in blocos[i + 1 : u + 1]}
            comuns = all(
                s is not None and _separadores_visiveis(s) is not None for s in separadores
            )
            if not comuns and (len(separadores) > 1 or None in separadores):
                continue
            pan = "".join((primeiro.digitos[-4:], *(b.digitos for b in blocos[i + 1 : u])))
            if parece_numero_de_cartao(pan + blocos[u].digitos[:final]):
                janelas.append(AchadoDeCartao(primeiro.inicio, blocos[u].fim))
    return janelas


def _unir(janelas: list[AchadoDeCartao], campos: set[tuple[int, int]]) -> list[AchadoDeCartao]:
    """União das janelas que se sobrepõem, em ordem.

    O campo de cadastro que uma janela corta sai inteiro: o resto dele já não seria um campo, e
    redigir de novo o juntaria aos vizinhos.
    """
    achados: list[AchadoDeCartao] = []
    for inicio, fim in sorted([*janelas, *campos]):
        if achados and inicio < achados[-1].fim:
            achados[-1] = AchadoDeCartao(achados[-1].inicio, max(fim, achados[-1].fim))
        else:
            achados.append(AchadoDeCartao(inicio, fim))
    return [achado for achado in achados if achado not in campos]  # sem os que nada cortou


def _deixa_resto(texto: str, achado: AchadoDeCartao) -> bool:
    """O achado pode ter cortado um número ou um E2E do Pix, e o que sobrou precisa ser relido.

    Corta um número quando começa ou termina no meio de dígitos colados por invisíveis; pode cortar
    um E2E quando começa logo depois de uma letra, nos 11 alfanuméricos do fim dele.
    """
    if texto[max(achado.inicio - 1, 0) : achado.inicio].isalpha():
        return True
    for posicoes in (range(achado.fim, len(texto)), range(achado.inicio - 1, -1, -1)):
        for posicao in posicoes:
            if texto[posicao].isdecimal():
                return True
            if unicodedata.category(texto[posicao]) not in _CATEGORIAS_INVISIVEIS:
                break
    return False


def achar_cartoes(texto: str) -> list[AchadoDeCartao]:
    """Trechos com número de cartão em texto livre, sem sobreposição, em ordem.

    Reconhece o número colado ou em grupos com os separadores descritos no módulo, mesmo quando um
    número vizinho forma outro candidato Luhn com parte dele: o achado é a união das janelas que se
    sobrepõem, então nenhum dígito do cartão fica de fora. Sequência colada de 14 a 23 dígitos é
    achada inteira quando um prefixo de 13 a 19 dígitos tem forma de cartão (cartão colado ao CVV
    ou à validade, ADR-103); 24 dígitos ou mais sem separador são identificador, não cartão. Os
    grupos do cartão impresso (4-4-4-4, 4-6-5, 4-6-4) são achados também com qualquer separador
    repetido de até seis caracteres e com CVV ou validade colados, que saem junto (ADR-111). CPF,
    telefone e CEP com pontuação não se juntam aos números vizinhos (ADR-114).
    Função pura, custo linear no tamanho do texto.

    Só para texto livre: nunca aplique a id, telefone, ``wa_id`` ou campo estruturado de payload
    (cerca de 1 em 10 telefones estrangeiros de 13 dígitos começando por 4 ou 6 tem forma de cartão;
    o brasileiro, nenhum; veja o docstring do módulo).
    """
    grupos = _grupos_como_blocos(texto)
    blocos = _juntar_colados(grupos)
    janelas = _janelas_coladas(texto, blocos) + _janelas_impressas(blocos)
    if len(blocos) < len(grupos):
        # Dois números que só um invisível separa: juntos passam do tamanho, um a um não.
        janelas += _janelas_coladas(texto, grupos) + _janelas_impressas(grupos)
    campos = _campos_de_cadastro(texto)
    for corrida in _corridas(_encobrir(texto, campos)):
        janelas += _janelas_validas(corrida)
    achados = novos = _unir(janelas, campos)
    # O resto de um número cortado ficou mais curto e pode ter forma de cartão sozinho, e um E2E
    # cortado deixa de ser E2E; sem reler com os achados encobertos, eles só sairiam ao redigir de
    # novo. São no máximo três releituras: a primeira só tira números inteiros, a segunda só o de
    # E2E que a primeira cortou, e a terceira não acha nada.
    while any(_deixa_resto(texto, achado) for achado in novos):
        encoberto = _encobrir(texto, achados)
        blocos = _juntar_colados(_grupos_como_blocos(encoberto))
        novos = _janelas_coladas(encoberto, blocos) + _janelas_impressas(blocos)
        achados = _unir(achados + novos, campos)
    return achados


def contem_cartao(texto: str) -> bool:
    """Verdadeiro se o texto tem ao menos um número de cartão."""
    return bool(achar_cartoes(texto))


def redigir_cartoes(texto: str, marcador: str = MARCADOR_CARTAO) -> str:
    """Troca cada trecho com número de cartão por ``marcador``; o resto fica intacto.

    Idempotente com o marcador padrão: redigir de novo não muda o texto. Só para campo de
    texto livre (corpo de mensagem, nota, legenda): nunca aplique a id, telefone, ``wa_id`` ou campo
    estruturado de payload do provedor, que perderia o ``from`` de cerca de 1 em 10 clientes com
    telefone estrangeiro de 13 dígitos começando por 4 ou 6, sem alerta.
    """
    partes: list[str] = []
    cursor = 0
    for achado in achar_cartoes(texto):
        partes.append(texto[cursor : achado.inicio])
        partes.append(marcador)
        cursor = achado.fim
    partes.append(texto[cursor:])
    return "".join(partes)
