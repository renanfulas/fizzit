"use strict";

const assert = require("node:assert/strict");
const test = require("node:test");
const {HOJE, OPCAO, INICIAL, montarEstoque, planejar} = require("./validade.js");

const entrega = {
  referencia:"ENTREGA-DEMO", embalagem:12, custoCaixa:"50,00",
  linhas:[
    {codigo:"C",caixas:2,validade:"2026-12-30"},
    {codigo:"D",caixas:3,validade:"2027-01-10"}
  ]
};

test("cinco caixas em duas validades só entram depois da revisão",()=>{
  const s=montarEstoque();
  const p=s.preparar(entrega);
  assert.equal(p.unidades,60);
  assert.equal(p.custo,25000);
  assert.deepEqual(p.lotes.map(l=>[l.unidades,l.vence]),[[24,"2026-12-30"],[36,"2027-01-10"]]);
  assert.equal(s.saldo().length,3);
  assert.equal(s.confirmar(p.id).confirmado,true);
  assert.equal(s.saldo().length,5);
});

test("reenviar ou confirmar a mesma entrega não duplica os lotes",()=>{
  const s=montarEstoque(), p=s.preparar(entrega);
  s.confirmar(p.id);
  assert.equal(s.confirmar(p.id).repetido,true);
  assert.equal(s.preparar({...entrega,linhas:entrega.linhas.toReversed()}).repetido,true);
  assert.equal(s.saldo().length,5);
  assert.throws(()=>s.preparar({...entrega,custoCaixa:"55,00"}),/já entrou com outros dados/);
});

test("embalagem divergente ou lote vencido bloqueia a entrega inteira",()=>{
  const s=montarEstoque();
  assert.throws(()=>s.preparar({...entrega,embalagem:24}),/12 unidades/);
  const expirado={...entrega.linhas[1],validade:"2026-12-20"};
  assert.throws(()=>s.preparar({...entrega,linhas:[entrega.linhas[0],expirado]}),/vencidos/);
  const diaImpossivel={...expirado,validade:"2027-02-30"};
  assert.throws(()=>s.preparar({...entrega,linhas:[diaImpossivel]}),/data válida/);
  assert.equal(s.saldo().length,3);
});

test("revisão antiga não entra após outra confirmação",()=>{
  const s=montarEstoque(), antes=s.preparar(entrega);
  const diferente=s.preparar({...entrega,referencia:"OUTRA",linhas:[{...entrega.linhas[0],codigo:"E"}]});
  s.confirmar(diferente.id);
  assert.throws(()=>s.confirmar(antes.id),/estoque mudou/);
});

test("reproduz as 60 latas e os R$ 192 a custo da hipótese inicial",()=>{
  const a={codigo:"A",unidades:120,reservas:0,chegada:HOJE,vence:"2027-01-19",custo:38400,moeda:"BRL"};
  const risco=planejar([a],{ritmo:2});
  assert.equal(risco.risco[0].sobra,60);
  assert.equal(risco.perda,19200);
  assert.equal(planejar([a],{ritmo:4}).perda,0);
});

test("desconta as reservas e não usa lote antes de chegar",()=>{
  const a={codigo:"A",unidades:12,reservas:6,chegada:"2026-12-24",vence:"2026-12-24",custo:5000,moeda:"BRL"};
  const r=planejar([a],{ritmo:5});
  assert.equal(r.antes,15);
  assert.equal(r.risco[0].reservadas,6);
  assert.equal(r.risco[0].sobra,1);
  assert.equal(r.risco[0].custo,417);
});

test("a compra é recalculada após entrada confirmada",()=>{
  const s=montarEstoque();
  assert.equal(planejar(s.saldo(),{ritmo:6}).compra.caixas,2);
  s.confirmar(s.preparar(entrega).id);
  assert.equal(planejar(s.saldo(),{ritmo:6}).situacao,"esperar");
  assert.equal(planejar(s.saldo(),{ritmo:3}).perda,19690);
});

test("mínimo do fornecedor acima do giro seguro pede negociação",()=>{
  const r=planejar(INICIAL,{ritmo:5});
  assert.equal(r.situacao,"negociar");
  assert.equal(r.limite,1);
  assert.equal(r.minimo,2);
  assert.equal(r.compra,null);
});

test("recusa comprar um lote que deslocaria perdas para o estoque anterior",()=>{
  const a={codigo:"A",unidades:20,reservas:0,chegada:HOJE,vence:"2026-12-27",custo:6400,moeda:"BRL"};
  const fornecedor={...OPCAO,diasEntrega:1,duracao:3,diasRevisao:7,minimoCaixas:1};
  const r=planejar([a],{ritmo:4,fornecedor});
  assert.equal(r.falta,8);
  assert.equal(r.perda,0);
  assert.equal(r.compra,null);
});

test("histórico parcial suprime projeções em vez de assumir zero",()=>{
  const r=planejar(INICIAL,{ritmo:6,cobertura:false});
  assert.deepEqual(r,{situacao:"incompleto",perda:null,compra:null});
});
