"use strict";

const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const vm = require("node:vm");

const fonte = fs.readFileSync(path.join(__dirname, "vendas.js"), "utf8");

function elemento(tag) {
  return {
    tag, filhos: [], dataset: {}, classList: {add() {}},
    append(filho) { this.filhos.push(filho); },
    replaceChildren() { this.filhos = []; },
    querySelectorAll() { return []; },
    setAttribute() {},
  };
}

function linhas(no) {
  return no.className === "linhaItem" ? [no] : no.filhos.flatMap(linhas);
}

for (const fim of ["", "confirmado"]) {
  test("resumo do pedido " + (fim || "aberto") + " mostra a unidade de cada item da revisão", async () => {
    const itens = [
      {id: "CF", nome: "Café coado", descricao: "Xícara de 150 ml", valor: "R$ 5,00"},
      {id: "PQ", nome: "Pão de queijo", descricao: "Pacote com 6", valor: "R$ 6,50"},
      {id: "BL", nome: "Bolo de limão", descricao: "Fatia", valor: "R$ 16,00"},
    ].map(item => ({...item, qtd: 1, disponivel: true}));
    // A loja já mudou a unidade do café, mas o pedido ainda usa a revisão anterior.
    const cardapio = itens.map(({id, nome, descricao, valor, disponivel}) =>
      ({id, nome, descricao, preco: valor, disponivel}));
    cardapio[0].descricao = "Copo";
    const chat = elemento("main");
    const tela = {
      document: {
        body: elemento("body"),
        getElementById: id => id === "chat" ? chat : elemento("div"),
        createElement: elemento,
        createElementNS: (_, tag) => elemento(tag),
        querySelectorAll: () => [],
      },
      window: {addEventListener() {}},
      configurarVoz() {},
      fetch: async () => Response.json({cardapio}),
    };
    await vm.runInNewContext(fonte, tela);
    tela.responder({itens, cardapio, fim, total: "R$ 27,50", confirmar: fim ? "" : "revisao"});

    const nomes = linhas(chat).map(linha => linha.filhos[0]);
    assert.deepEqual(nomes.map(no => [no.textContent, ...no.filhos.map(f => f.textContent)]), [
      ["Café coado", "Xícara de 150 ml"],
      ["Pão de queijo", "Pacote com 6"],
      ["Bolo de limão", "Fatia"],
    ]);
  });
}
