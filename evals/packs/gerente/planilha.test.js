"use strict";

const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const vm = require("node:vm");

const fonte = fs.readFileSync(path.join(__dirname, "planilha.js"), "utf8");
const colunas = ["codigo", "nome", "unidade", "preco", "disponivel"];
const sugestoes = {codigo: 0, nome: 1, unidade: 2, preco: 3, disponivel: 4};
const revisao = {
  revisar: "r1",
  linhas: 1,
  estado: {
    atual: {itens: []},
    pendentes: [{
      id: "r1",
      entrada: {itens: [{id: "CF", nome: "Café coado", unidade: "Xícara",
        centavos: 500, disponivel: true}]},
      fatos: [], agenda: [],
    }],
  },
};

function resposta(dados, ok = true) {
  return {ok, json: async () => dados};
}

function elemento(id, focados) {
  return {
    id, hidden: false, value: "", files: [], disabled: false, textContent: "",
    filhos: [], classList: {toggle() {}},
    append(filho) { this.filhos.push(filho); },
    replaceChildren() { this.filhos = []; },
    querySelectorAll() { return []; },
    focus() { focados.push(id); },
  };
}

async function abrir(...respostas) {
  const elementos = new Map();
  const focados = [];
  const chamadas = [];
  const el = id => {
    if (!elementos.has(id)) elementos.set(id, elemento(id, focados));
    return elementos.get(id);
  };
  class FormDataFalso {
    constructor(formulario) { this.entradas = formulario.entradas ?? []; }
    [Symbol.iterator]() { return this.entradas[Symbol.iterator](); }
  }
  await vm.runInNewContext(fonte, {
    document: {getElementById: el, createElement: tag => elemento(tag, focados)},
    FormData: FormDataFalso,
    async fetch(rota, opcoes = {}) {
      chamadas.push({rota, opcoes});
      const proxima = respostas.shift();
      assert.ok(proxima, "faltou resposta fictícia para " + rota);
      if (proxima instanceof Error) throw proxima;
      return proxima;
    },
  });
  return {el, focados, chamadas};
}

async function importarAutomatico(...respostas) {
  const tela = await abrir(...respostas);
  tela.el("csv").files = [{name: "cardapio.csv"}];
  await tela.el("importar").onsubmit({preventDefault() {}});
  return tela;
}

test("ao abrir o mapeamento, move o foco para o título da etapa", async () => {
  const tela = await importarAutomatico(resposta({colunas, sugestoes: {}}));

  assert.equal(tela.el("mapear").hidden, false);
  assert.deepEqual(tela.focados, ["mapear-titulo"]);
});

test("depois de mapear as colunas, move o foco para o título da revisão", async () => {
  const tela = await importarAutomatico(
    resposta({colunas, sugestoes: {}}), resposta(revisao));
  tela.el("mapeamento").entradas = colunas.map((campo, indice) => [campo, String(indice)]);

  await tela.el("mapeamento").onsubmit({preventDefault() {}});

  assert.equal(tela.el("revisao").hidden, false);
  assert.deepEqual(tela.focados, ["mapear-titulo", "revisao-titulo"]);
});

test("depois de publicar, move o foco para o resultado da decisão", async () => {
  const tela = await importarAutomatico(
    resposta({colunas, sugestoes}), resposta(revisao), resposta({}));

  await tela.el("aprovar").onclick();

  assert.equal(tela.el("revisao").hidden, true);
  assert.match(tela.el("mensagem").textContent, /publicado/i);
  assert.deepEqual(tela.focados, ["revisao-titulo", "mensagem"]);
});

test("se a decisão falha, mantém a revisão e foca a mensagem de erro", async () => {
  const tela = await importarAutomatico(
    resposta({colunas, sugestoes}), resposta(revisao),
    resposta({erro: "Confira a versão atual da loja."}, false));

  await tela.el("aprovar").onclick();

  assert.equal(tela.el("revisao").hidden, false);
  assert.match(tela.el("mensagem").textContent, /versão atual/i);
  assert.deepEqual(tela.focados, ["revisao-titulo", "mensagem"]);
});

test("se não dá para confirmar o resultado, foca o aviso de estado incerto", async () => {
  const tela = await importarAutomatico(
    resposta({colunas, sugestoes}), resposta(revisao), new Error("resposta perdida"));

  await tela.el("aprovar").onclick();

  assert.equal(tela.el("revisao").hidden, false);
  assert.match(tela.el("mensagem").textContent, /não consegui verificar/i);
  assert.deepEqual(tela.focados, ["revisao-titulo", "mensagem"]);
});

