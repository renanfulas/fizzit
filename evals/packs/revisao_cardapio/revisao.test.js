"use strict";
const {test} = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const {abrir, lerPreco, preco} = require("./revisao.js");
const exemplo = require("./lote.js");

function alterar(mutacao) {
  const copia = structuredClone(exemplo);
  mutacao(copia);
  return copia;
}

function completar(lote) {
  lote.confirmar("P", {escolhas: {centavos:"novo", disponivel:"hoje"}});
  lote.confirmar("G", {escolhas: {centavos:"novo"}});
  lote.confirmar("BL");
  lote.confirmar("SL", {correcao:"8,50"});
}

test("compara por código, inclusive com listas reordenadas", () => {
  const lote = abrir(alterar(d => d.atual.itens.reverse()));
  assert.deepEqual(lote.pendentes().map(l => l.id), ["P", "G", "BL", "SL"]);
  assert.deepEqual(lote.linhas[0].diferentes, ["centavos", "disponivel"]);
  assert.deepEqual(lote.linhas.map(l => l.tipo), ["alterado", "alterado", "novo", "alterado", "igual", "ausente"]);
});

test("não exporta parcialmente nem libera estoque sem escolha explícita", () => {
  const lote = abrir(exemplo);
  assert.throws(() => lote.relatorio(), /revisar/);
  assert.throws(() => lote.confirmar("P", {escolhas:{centavos:"novo"}}), /cada mudança/);
  assert.equal(lote.pendentes().length, 4);
  assert.throws(() => lote.confirmar("SL", {manter:true}), /ausente/);
  assert.throws(() => lote.confirmar("SL", {correcao:"8.50"}), /vírgula/);
  assert.equal(lote.decisao("SL"), undefined);
});

test("muda o preço e mantém esgotado sem perder itens ausentes", () => {
  const lote = abrir(exemplo);
  completar(lote);
  const relatorio = lote.relatorio();
  const [p, g, bolo, suco, cafe, pao] = relatorio.itens;
  assert.deepEqual([relatorio.versaoAtual,relatorio.versaoEntrada,relatorio.moeda], ["18","19","BRL"]);
  assert.equal(p.resultado.centavos, 1350);
  assert.equal(p.resultado.disponivel, false);
  assert.equal(g.resultado.centavos, 2450);
  assert.equal(bolo.acao, "incluir");
  assert.equal(suco.resultado.centavos, 850);
  assert.equal(suco.entrada.centavos, null);
  assert.equal(cafe.acao, "manter");
  assert.equal(pao.acao, "preservar");
  assert.deepEqual(pao.resultado, pao.hoje);
  assert.deepEqual(relatorio, lote.relatorio());
});

test("reeditar não duplica itens nem altera o relatório já produzido", () => {
  const lote = abrir(exemplo);
  completar(lote);
  const primeiro = lote.relatorio();
  lote.confirmar("P", {manter:true});
  lote.confirmar("BL", {manter:true});
  const segundo = lote.relatorio();
  assert.equal(segundo.itens.length, primeiro.itens.length);
  assert.equal(primeiro.itens[0].resultado.centavos, 1350);
  assert.equal(segundo.itens[0].resultado.centavos, 1250);
  assert.equal(segundo.itens[2].acao, "ignorar");
  assert.equal(segundo.itens[2].resultado, null);
  assert.throws(() => lote.confirmar("PQ"), /revisão/);
});

test("trocar de lote não reaproveita decisões nem referências mutáveis", () => {
  const dados = structuredClone(exemplo);
  const lote = abrir(dados);
  completar(lote);
  dados.atual.itens[0].nome = "Outro nome";
  dados.entrada.versao = "20";
  assert.equal(lote.relatorio().versaoEntrada, "19");
  assert.equal(lote.relatorio().itens[0].hoje.nome, "Torta pequena");
  assert.equal(abrir(dados).pendentes().length, 4);
});

test("nome e unidade podem ser revisados separadamente", () => {
  const lote = abrir(alterar(d => Object.assign(d.entrada.itens[1], {nome:"Torta", unidade:"Fatia"})));
  lote.confirmar("G", {escolhas:{nome:"novo", unidade:"hoje", centavos:"hoje"}});
  assert.equal(lote.decisao("G").resultado.unidade, "Unidade");
  assert.equal(lote.decisao("G").resultado.nome, "Torta");
});

test("não aceita preço fracionário em centavos, moeda implícita ou separador ambíguo", () => {
  assert.equal(lerPreco("0"), 0);
  assert.equal(lerPreco("12,5"), 1250);
  assert.equal(lerPreco(" 12,01 "), 1201);
  assert.equal(preco(123450), "R$ 1.234,50");
  for (const valor of ["", "-1", "1.234,50", "2,503", "1e5", "NaN", "0x10", "9".repeat(25)]) {
    assert.throws(() => lerPreco(valor));
  }
});

for (const [nome, mutacao] of [
  ["conta diferente", d => d.atual.conta = "empresa-bbbb"],
  ["loja diferente", d => d.entrada.loja = "sul"],
  ["versão desconhecida", d => d.formato = 2],
  ["código repetido no fim", d => d.entrada.itens.push(d.entrada.itens[0])],
  ["código repetido no início", d => d.atual.itens.unshift(d.atual.itens.at(-1))],
  ["moeda diferente", d => d.entrada.moeda = "USD"],
  ["preço ausente na base", d => d.atual.itens[0].centavos = null],
  ["preço em texto", d => d.entrada.itens.at(-1).centavos = "a combinar"],
  ["centavos fracionários", d => d.entrada.itens[0].centavos = 1.2],
  ["estoque indefinido", d => delete d.entrada.itens[0].disponivel],
  ["unidade ausente", d => delete d.atual.itens[1].unidade],
  ["listas vazias", d => { d.entrada.itens = []; d.atual.itens = []; }],
]) test("rejeita o lote inteiro com " + nome, () => assert.throws(() => abrir(alterar(mutacao))));

const estilos = fs.readFileSync(path.join(__dirname, "estilos.css"), "utf8");
test("títulos que recebem foco têm um indicador visual", () => {
  const regra = estilos.match(/h2:focus\s*\{([^}]*)\}/);
  assert.ok(regra);
  assert.match(regra[1], /outline:\s*3px solid var\(--foco\)/);
  assert.match(regra[1], /outline-offset:\s*4px/);
});
