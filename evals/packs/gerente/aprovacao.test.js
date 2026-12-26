"use strict";
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const vm = require("node:vm");

const ler = arquivo => fs.readFileSync(path.join(__dirname, arquivo), "utf-8").replaceAll("\r\n", "\n");
const fonte = ler("app.js");
const funcao = (nome, texto = fonte) => texto.match(new RegExp("\\nfunction " + nome + "\\([\\s\\S]*?\\n}\\n"))[0];

function detalhe(hoje, novo) {
  const contexto = vm.createContext({
    linhas: () => [{hoje, novo}], foto: () => "", moeda: v => "R$ " + v,
    seguro: v => String(v).replaceAll("<", "&lt;").replaceAll(">", "&gt;"),
    estado: {atual: {itens: []}},
  });
  vm.runInContext(funcao("detalhe"), contexto);
  return contexto.detalhe({fatos: [], agenda: []});
}

const cafe = {nome: "Café coado", unidade: "Xícara", centavos: 500, disponivel: true};

test("mudança de nome e de unidade aparece na aprovação", () => {
  const html = detalhe(cafe, {...cafe, nome: "Café especial", unidade: "Copo"});
  assert.match(html, /Café coado → Café especial/);
  assert.match(html, /Xícara → Copo/);
});

test("item novo mostra a unidade e a disponibilidade que serão gravadas", () => {
  const html = detalhe(null, {...cafe, unidade: "<b>Fatia</b>", disponivel: false});
  assert.match(html, /&lt;b&gt;Fatia&lt;\/b&gt; · R\$ 500 · Esgotado/);
});

test("a publicação da planilha mostra o lembrete que cria e o que encerra", () => {
  const textos = [];
  const criar = (pai, tag, texto) => { textos.push(texto); return {}; };
  const contexto = vm.createContext({
    criar, moeda: v => "R$ " + v, disponibilidade: d => d ? "Disponível" : "Esgotado",
    quando: () => "segunda 08:00", mensagem: () => {}, id: "",
    el: () => ({replaceChildren: () => {}}),
  });
  vm.runInContext(funcao("mostrar", ler("planilha.js")), contexto);
  const item = {id: "CF", ...cafe};
  contexto.mostrar({revisar: "r1", linhas: 1, estado: {atual: {itens: [item]}, pendentes: [{
    id: "r1", entrada: {itens: [{...item, disponivel: false}]},
    fatos: [{produto: "CF", tipo: "esgotou"}, {produto: "CF", tipo: "voltou"}],
    agenda: [{id: "CF", data: "2026-12-28T11:00:00Z"}],
  }]}});
  assert.ok(textos.includes("Criar lembrete de compra · segunda 08:00"));
  assert.ok(textos.includes("Encerrar o lembrete"));
});
