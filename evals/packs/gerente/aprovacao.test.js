"use strict";
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const vm = require("node:vm");

const Revisao = require("../revisao_cardapio/revisao.js");

const cafe = {id: "CF", nome: "Café coado", unidade: "Xícara", centavos: 500, disponivel: true};
const suco = {id: "SL", nome: "Suco de laranja", unidade: "Copo", centavos: 750, disponivel: false};
const alterado = {...cafe, nome: "Café especial", unidade: "Copo", centavos: 755};
const bolo = {id: "BL", nome: "Bolo de limão", unidade: "Fatia", centavos: 755, disponivel: false};
const atual = {conta: "demo", loja: "norte", moeda: "BRL", versao: "1", itens: [cafe, suco]};

function elemento() {
  return {
    filhos: [], classList: {toggle() {}}, showModal() {},
    append(filho) { this.filhos.push(filho); },
    replaceChildren() { this.filhos = []; },
  };
}

// Executa cada página inteira. Os dados da loja ficam no teste, sem servidor.
async function pagina(arquivo, itens, fatos = [], agenda = []) {
  const elementos = {};
  const entrada = {...atual, versao: "2", itens};
  const pendentes = [{id: "r1", base: 1, origem: "planilha", entrada, fatos, agenda}];
  const estado = {atual, pendentes, gerente: true, historico: [], agenda: [],
    semana: {itens: [], por_dia: [], unidades: 0}};
  const tela = {
    Revisao, configurarVoz() {}, window: {scrollTo() {}},
    document: {
      getElementById: id => elementos[id] ??= elemento(),
      createElement: elemento, querySelectorAll: () => [], body: {addEventListener() {}},
    },
    fetch: async () => Response.json(estado),
  };
  await vm.runInNewContext(fs.readFileSync(path.join(__dirname, arquivo), "utf8"), tela);
  if (arquivo === "app.js") {
    tela.abrir("r1");
    return elementos.revisao.innerHTML;
  }
  tela.mostrar({revisar: "r1", linhas: itens.length, estado});
  return elementos.mudancas.filhos.flatMap(ficha => ficha.filhos.map(no => no.textContent))
    .join("\n").replaceAll("\u00a0", " ");
}

for (const arquivo of ["app.js", "planilha.js"]) {
  test(arquivo + " mostra nome, unidade e preço antes e depois da alteração", async () => {
    const revisao = await pagina(arquivo, [alterado]);
    assert.match(revisao, /Café coado → Café especial/);
    assert.match(revisao, /Xícara → Copo/);
    assert.match(revisao, /R\$ 5,00 → R\$ 7,55/);
  });

  test(arquivo + " distingue a troca de unidade de um reajuste isolado", async () => {
    const unidade = await pagina(arquivo, [{...cafe, unidade: "Copo"}]);
    assert.match(unidade, /Xícara → Copo/);
    assert.doesNotMatch(unidade, /R\$ [\d.,]+ → R\$/);
    const preco = await pagina(arquivo, [{...cafe, centavos: 755}]);
    assert.match(preco, /R\$ 5,00 → R\$ 7,55/);
    assert.doesNotMatch(preco, /Xícara →/);
  });
}

test("item novo mostra unidade escapada, preço e disponibilidade na aprovação", async () => {
  const html = await pagina("app.js", [{...bolo, unidade: "<b>Fatia</b>"}]);
  assert.match(html, /&lt;b&gt;Fatia&lt;\/b&gt; · R\$ 7,55 · Esgotado/);
});

test("a planilha mostra o preço por unidade e a disponibilidade do novo item", async () => {
  const revisao = await pagina("planilha.js", [bolo]);
  assert.match(revisao, /Novo produto · R\$ 7,55 por fatia\nEsgotado/);
});

test("a publicação da planilha mostra o lembrete que cria e o que encerra", async () => {
  const revisao = await pagina("planilha.js",
    [{...cafe, disponivel: false}, {...suco, disponivel: true}],
    [{produto: "CF", tipo: "esgotou"}, {produto: "SL", tipo: "voltou"}],
    [{id: "CF", data: "2026-12-28T11:00:00Z"}]);
  assert.match(revisao, /Lembrete de reposição · Café coado\nCriar lembrete de compra · .*08:00/);
  assert.match(revisao, /Lembrete de reposição · Suco de laranja\nEncerrar o lembrete/);
});
