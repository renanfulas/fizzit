"use strict";

const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const vm = require("node:vm");

const fonte = fs.readFileSync(path.join(__dirname, "tela.js"), "utf8");

function elemento(id, focados) {
  return {
    id, value: "", checked: false, hidden: false, disabled: false, textContent: "",
    filhos: [], classList: {toggle() {}},
    append(filho) { this.filhos.push(filho); },
    replaceChildren() { this.filhos = []; },
    focus() { focados.push(id); },
  };
}

function abrir() {
  const elementos = new Map();
  const focados = [];
  const el = id => {
    if (!elementos.has(id)) elementos.set(id, elemento(id, focados));
    return elementos.get(id);
  };
  const estoque = {
    saldo: () => [],
    preparar: () => ({id: "ENT-1", unidades: 12, custo: 1000, referencia: "ENT-1",
      prevista: false, validadeMenor: false, lotes: [{codigo: "L1", unidades: 12, vence: "2027-01-10"}]}),
    confirmar: () => ({repetido: false}),
  };
  const compras = {
    comparar: () => [{id: "F1", nome: "Fornecedor fictício", condicoes: {
      custoCaixa: 1000, frete: 500, diasEntrega: 3, duracao: 30,
      minimoCaixas: 1, totalMinimo: 1500,
    }, compra: {caixas: 1, unidades: 12, custo: 1000, total: 1500}}],
    historico: () => [],
    revisar: () => ({id: "PC-1", oferta: {nome: "Fornecedor fictício",
      compra: {caixas: 1, unidades: 12, custo: 1000, total: 1500, chegada: "2027-01-10"},
      frete: 500, falta: 12, depois: 0}}),
    aprovar: () => ({referencia: "PC-1"}),
  };
  const campanhas = {
    historico: () => [],
    oportunidades: () => [{lote: "L1", limite: 6, validade: "2027-01-10", riscoCentavos: 3000}],
    revisar: () => ({id: "CAMP-1", oferta: {limite: 6, precoOferta: 450,
      precoNormal: 500, retiradaAte: "2027-01-09", validade: "2027-01-10"}}),
    aprovar() {},
  };
  const tela = vm.createContext({
    document: {getElementById: el, createElement: tag => elemento(tag, focados)},
    Validade: {HOJE: "2026-12-21", OPCAO: {diasEntrega: 3, duracao: 30},
      montarEstoque: () => estoque, planejar: () => ({situacao: "esperar", risco: []})},
    Compras: {criar: () => compras},
    CampanhaValidade: {criar: () => campanhas},
  });
  el("ritmo").value = "6";
  el("cobertura").checked = true;
  el("dividir").checked = true;
  vm.runInContext(fonte, tela);
  return {el, focados, tela};
}

test("campanha abre a revisão com foco e devolve foco ao resultado após aprovar", () => {
  const tela = abrir();

  tela.tela.revisarCampanha("L1");
  assert.deepEqual(tela.focados, ["titulo-revisao-campanha"]);
  assert.equal(tela.el("revisao-campanha").hidden, false);

  tela.el("aprovar-campanha").onclick();
  assert.equal(tela.el("revisao-campanha").hidden, true);
  assert.deepEqual(tela.focados, ["titulo-revisao-campanha", "mensagem-campanha"]);
});

test("compra abre a revisão com foco e devolve foco ao resultado após aprovar", () => {
  const tela = abrir();

  tela.tela.revisarCompra("F1");
  assert.deepEqual(tela.focados, ["titulo-revisao-compra"]);
  assert.equal(tela.el("revisao-compra").hidden, false);

  tela.el("aprovar-compra").onclick();
  assert.equal(tela.el("revisao-compra").hidden, true);
  assert.deepEqual(tela.focados, ["titulo-revisao-compra", "mensagem-compra"]);
});

test("entrada abre a revisão com foco e devolve foco ao resultado após confirmar", () => {
  const tela = abrir();

  tela.el("recebimento").onsubmit({preventDefault() {}});
  assert.deepEqual(tela.focados, ["titulo-revisao-entrada"]);
  assert.equal(tela.el("revisao").hidden, false);

  tela.el("confirmar").onclick();
  assert.equal(tela.el("revisao").hidden, true);
  assert.deepEqual(tela.focados, ["titulo-revisao-entrada", "mensagem"]);
});

