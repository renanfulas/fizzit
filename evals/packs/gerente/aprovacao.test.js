"use strict";
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const vm = require("node:vm");

const fonte = fs.readFileSync(path.join(__dirname, "app.js"), "utf-8");
const funcao = nome => fonte.match(new RegExp("\\nfunction " + nome + "\\([\\s\\S]*?\\n}\\n"))[0];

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
