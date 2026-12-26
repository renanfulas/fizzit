"use strict";

const assert=require("node:assert/strict");
const test=require("node:test");
const {descrever}=require("./fala.js");
const {montarEstoque}=require("./validade.js");

const FALA="Recebi cinco caixas de água com gás com 12 latas por caixa. Nota DEMO. "
  +"Custou cinquenta reais por caixa. Duas caixas do lote C, vence em 30/12/2026. "
  +"Três caixas do lote D com validade 10 de janeiro de 2027.";

test("extrai dois lotes e não altera o saldo antes da revisão",()=>{
  const s=montarEstoque(), r=descrever(FALA);
  assert.deepEqual(r.pendencias,[]);
  assert.deepEqual(r.linhas,[
    {codigo:"C",caixas:2,validade:"2026-12-30"},
    {codigo:"D",caixas:3,validade:"2027-01-10"}
  ]);
  assert.equal(r.custoCaixa,"50,00");
  const cadastro=s.preparar(r);
  assert.equal(cadastro.unidades,60);
  assert.equal(cadastro.custo,25000);
  assert.equal(s.saldo().length,3);
});

test("preenche quando valores vêm antes ou depois do lote",()=>{
  const r=descrever("Água com gás. Cada caixa custou R$ 50,25. Lote C: duas caixas, "
    +"validade: trinta de dezembro de dois mil e vinte e seis. Nota EXP-DEMO.");
  assert.deepEqual(r.pendencias,[]);
  assert.equal(r.referencia,"EXP-DEMO");
  assert.equal(r.custoCaixa,"50,25");
  assert.deepEqual(r.linhas,[{codigo:"C",caixas:2,validade:"2026-12-30"}]);
});

test("não adivinha validade incompleta nem preenche preço total como preço unitário",()=>{
  const r=descrever("Nota DEMO. Lote C são duas caixas. Vence dia 30/12. O total foi 100 reais.");
  assert.equal(r.linhas[0].validade,null);
  assert.equal(r.custoCaixa,null);
  assert.equal(r.produto,false);
  assert.ok(r.pendencias.some(p=>p.includes("com o ano")));
  assert.ok(r.pendencias.some(p=>p.includes("produto")));
});

test("não aceita completar a entrega com total de caixas divergente",()=>{
  const r=descrever(FALA.replace("cinco caixas","seis caixas"));
  assert.ok(r.divergente);
  assert.equal(r.qtdTotal,6);
  assert.ok(r.pendencias.includes("o total falado diverge da soma dos lotes"));
});

test("avisa quando há duas validades no mesmo lote e não escolhe uma",()=>{
  const r=descrever("Água com gás. Lote C: duas caixas, validade 30/12/2026 "
    +"ou vence em 01/01/2027. Nota D. R$ 50 por caixa.");
  assert.equal(r.linhas[0].validade,null);
});

test("embalagem dita diferente não é trocada pela do cadastro",()=>{
  const r=descrever(FALA.replace("com 12 latas por caixa","cada caixa tem 24 latas"));
  assert.equal(r.embalagem,24);
  assert.throws(()=>montarEstoque().preparar(r),/12 unidades/);
});

test("o ensaio não usa uma descrição de outro item nem carrega parte dos lotes",()=>{
  assert.throws(()=>descrever(FALA.replace("água com gás","cerveja")),/apenas água/);
  assert.throws(()=>descrever(FALA+" Lote F uma caixa, vence dia 12/01/2027."),/até dois lotes/);
});

test("mantém o dia em branco quando a transcrição não fornece um número",()=>{
  const r=descrever("Água com gás. Referência demo. Pesso por caixa, 50 reais. Lote, alfa, 2 caixos. "
    +"A validade é tinta de dezembro de 2026. Lote, beta, são 3 caixos. A validade é 10 de janeiro de 2027.");
  assert.deepEqual(r.linhas,[
    {codigo:"ALFA",caixas:2,validade:null}, {codigo:"BETA",caixas:3,validade:"2027-01-10"}
  ]);
  assert.equal(r.custoCaixa,"50,00");
  assert.ok(r.pendencias.includes("validade completa do lote ALFA com o ano"));
});
