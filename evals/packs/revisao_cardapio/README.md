# Revisão de cardápio

Abra [index.html](index.html) em um navegador. O ensaio funciona sem servidor, instalação,
rede ou conta de provedor. Ele compara duas listas de produtos fictícios por código.
O resultado é um arquivo de revisão local. A tela não publica dados nem envia mensagens.

O caso serve para a preparação da revisão humana de catálogos. O [plano da F1](../../../docs/equipes/plano-f1-corda.md)
prevê a planilha e a [trilha Plataforma](../../../docs/equipes/divisao-por-fase.md) prevê
importação assistida de outros formatos. Esta tela recebe os produtos depois da leitura da
fonte. O ensaio é independente dos cartões dessas fases e não define o formato de produção.

## Experimentar

1. Na torta pequena, mantenha o preço novo de R$ 13,50 e escolha **Esgotado**.
   Confira que não é possível confirmar sem escolher a disponibilidade.
2. Confira a alteração da torta grande e a inclusão do bolo de limão.
3. No suco, preencha o preço em reais com vírgula, por exemplo `8,50`.
4. Verifique o resumo, inclusive o café sem mudança e o pão de queijo preservado mesmo
   ausente da nova lista. Use **Editar** para rever uma escolha e **Baixar revisão** no fim.

No celular, abra **Ver lista** para filtrar ou buscar um item. Ao trocar de produto ou
abrir o resumo por teclado, o título recebe foco com contorno visível. As escolhas confirmadas ficam
na memória da página. Fechar ou recarregar a tela descarta a sessão. O arquivo baixado
registra os dois valores de origem, o resultado por produto e as versões usadas na revisão.

## Testar outro lote fictício

Use **Baixar exemplo**, altere o JSON e selecione **Abrir lote JSON**. O limite deste ensaio é
1 MB e 1.000 produtos por lista. O arquivo deve declarar `formato` igual a 1. As listas `atual`
e `entrada` têm os mesmos campos.

| Campo | Significado |
| --- | --- |
| `conta`, `loja`, `versao` | Identificadores de teste em texto. Conta e loja precisam coincidir entre as listas. |
| `moeda` | BRL em ambas as listas. |
| `itens` | Cada código `id` é único na lista. Cada item também leva `nome`, `unidade`, `centavos` e `disponivel`. |
| `centavos` | Inteiro seguro não negativo. Só a entrada aceita `null` para exercitar a correção manual de preço ausente. |
| `disponivel` | Booleano. Qualquer divergência exige escolha explícita para aceitar a mudança. |

A correção manual completa apenas o relatório. Ela não valida o arquivo de origem no serviço.
Erros estruturais rejeitam o lote inteiro e preservam a revisão anterior. Os dados locais são
editáveis e não comprovam identidade, permissão de acesso, validade da versão ou disponibilidade.

## Trocar a origem dos dados

- [revisao.js](revisao.js) compara os itens e controla as decisões da sessão sem depender do navegador.
- [tela.js](tela.js) recebe uma fonte assíncrona em `montarTela(fonte)`. O método `carregar()`
  devolve um lote normalizado. O método `salvar(relatorio)` recebe a revisão completa.
- [local.js](local.js) controla arquivos e download. [lote.js](lote.js) contém os dados fictícios.

Para testar um adaptador sem arquivos, retire os scripts `local.js` e `lote.js` de uma cópia
da página. Depois de carregar os demais scripts, monte a tela com os métodos do adaptador.

```js
montarTela({
  rotuloSalvar: "Salvar revisão",
  carregar: async () => adaptarLote(await cliente.lerLote()),
  salvar: async relatorio => cliente.guardarRevisao(adaptarEscolhas(relatorio)),
});
```

O código acima ilustra a ligação. O cliente e as conversões dependem da futura API.
A integração deverá obter conta e loja da sessão autorizada e conferir versão e revisão
no servidor. Preço e estoque são publicados em conjunto pelo core após validar o lote inteiro
(ADR-64 e ADR-80). Não importar módulos de evals no código de produção.

## Testes

Com Node.js e sem dependências de terceiros, rode na raiz do projeto.

```sh
node --test evals/packs/revisao_cardapio/revisao.test.js
```

A suíte é explícita e fica fora da coleta do pytest. Para testar a interface, execute o roteiro
acima, importe um lote com código repetido no meio da revisão e confirme que a escolha anterior
foi mantida. Com uma fonte de teste, force uma falha ao salvar e tente outra vez.
