"use strict";

const test=require("node:test");
const assert=require("node:assert/strict");
const Validade=require("./validade.js");
const Compras=require("./compras.js");

function receber(estoque, referencia, caixas=2, custoCaixa="50,00") {
  return estoque.preparar({
    referencia, embalagem:12, custoCaixa, linhas:[{codigo:"NE",caixas,validade:"2027-01-01"}]
  });
}

test("preço menor por caixa e mínimo maior podem tornar a oferta inelegível",()=>{
  const c=Compras.criar(Validade.montarEstoque());
  const [a,b]=c.comparar(6,true);
  assert.equal(a.compra.total,10800);
  assert.equal(a.compra.unidades,24);
  assert.equal(a.depois,12);
  assert.equal(b.condicoes.custoCaixa,4200);
  assert.equal(b.limite,2);
  assert.equal(b.totalMinimo,14800);
  assert.equal(b.situacao,"negociar");
  assert.throws(()=>c.revisar("B",6,true),/volume seguro/);
});

test("ritmo mais alto permite comparar ambas as ofertas com frete",()=>{
  const c=Compras.criar(Validade.montarEstoque());
  const [a,b]=c.comparar(9,true);
  assert.equal(a.compra.total,25800);
  assert.equal(b.compra.total,23200);
  assert.equal(a.depois,b.depois);
});

test("revisão não mexe no saldo e aprovação repetida registra uma previsão só",()=>{
  const e=Validade.montarEstoque(), c=Compras.criar(e);
  const r=c.revisar("A",6,true);
  assert.equal(e.saldo().length,3);
  const aprovado=c.aprovar(r.id,6,true);
  assert.equal(aprovado.referencia,"CP-001");
  assert.equal(aprovado.chegada,"2026-12-24");
  assert.equal(e.saldo().find(l=>l.codigo==="PREV-CP-001").unidades,24);
  assert.equal(c.aprovar(r.id,6,true).repetido,true);
  assert.equal(e.saldo().length,4);
});

test("alterar estoque, cobertura ou ritmo invalida a revisão",()=>{
  const e=Validade.montarEstoque(), c=Compras.criar(e);
  const r=c.revisar("A",6,true);
  assert.throws(()=>c.aprovar(r.id,5,true),/cenário mudou/);
  assert.throws(()=>c.aprovar(r.id,6,false),/cenário mudou/);
  assert.throws(()=>c.revisar("A",6,false),/volume seguro/);
  e.confirmar(receber(e,"OUTRA").id);
  assert.throws(()=>c.aprovar(r.id,6,true),/estoque ou o cenário mudou/);
  assert.equal(c.historico().length,0);
});

test("frete alterado ou cotação vencida bloqueiam a revisão anterior",()=>{
  const e=Validade.montarEstoque();
  let atuais=Compras.OFERTAS;
  const c=Compras.criar(e,{ofertas:()=>atuais});
  const r=c.revisar("A",6,true);
  atuais=[{...atuais[0],frete:900},atuais[1]];
  assert.throws(()=>c.aprovar(r.id,6,true),/cotação mudou/);
  atuais=[{...atuais[0],cotacaoAte:"2026-12-20"},atuais[1]];
  assert.equal(c.comparar(6,true)[0].situacao,"expirada");
  assert.throws(()=>c.revisar("A",6,true),/volume seguro/);
});

test("entrada conferida substitui o pedido a caminho uma vez",()=>{
  const e=Validade.montarEstoque(), c=Compras.criar(e);
  const r=c.revisar("A",6,true);
  const pedido=c.aprovar(r.id,6,true);
  const entrega=receber(e,pedido.referencia);
  assert.equal(entrega.prevista,true);
  assert.equal(c.historico()[0].pendente,true);
  e.confirmar(entrega.id);
  assert.equal(e.saldo().length,4);
  assert.equal(e.saldo().find(l=>l.codigo==="NE").unidades,24);
  assert.ok(!e.saldo().find(l=>l.codigo==="PREV-CP-001"));
  assert.equal(c.historico()[0].pendente,false);
  assert.equal(e.confirmar(entrega.id).repetido,true);
});

test("recebimento divergente preserva a previsão e o saldo anterior",()=>{
  const e=Validade.montarEstoque(), c=Compras.criar(e);
  const r=c.revisar("A",6,true);
  const pedido=c.aprovar(r.id,6,true);
  assert.throws(()=>receber(e,pedido.referencia,1),/divergem do pedido previsto/);
  assert.throws(()=>receber(e,pedido.referencia,2,"49,90"),/divergem do pedido previsto/);
  assert.equal(c.historico()[0].pendente,true);
  assert.equal(e.saldo().length,4);
});

test("validade mais curta aparece na revisão antes de substituir a previsão",()=>{
  const e=Validade.montarEstoque(), c=Compras.criar(e);
  const r=c.revisar("A",6,true);
  const pedido=c.aprovar(r.id,6,true);
  const p=e.preparar({
    referencia:pedido.referencia, embalagem:12, custoCaixa:"50,00",
    linhas:[{codigo:"NE",caixas:2,validade:"2026-12-28"}]
  });
  assert.equal(p.validadeMenor,true);
  assert.equal(c.historico()[0].pendente,true);
});
