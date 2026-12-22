"use strict";

const test=require("node:test");
const assert=require("node:assert/strict");
const Validade=require("./validade.js");
const Campanha=require("./campanha.js");

function preparar(ritmo=3) {
  const estoque=Validade.montarEstoque();
  const campanhas=Campanha.criar(estoque);
  const revisao=campanhas.revisar("A",ritmo,true);
  return {estoque,campanhas,revisao};
}

test("propõe só a sobra de lotes recebidos, vendáveis e próximos da validade",()=>{
  const estoque=Validade.montarEstoque();
  const campanhas=Campanha.criar(estoque);
  assert.deepEqual(campanhas.oportunidades(3,true),[{
    lote:"A", validade:"2027-01-01", retiradaAte:"2026-12-31", limite:12,
    precoNormal:600,precoOferta:450,riscoCentavos:3840,moeda:"BRL"
  }]);
  const ritmoMuitoLento=campanhas.oportunidades(1,true);
  assert.deepEqual(ritmoMuitoLento.map(o=>[o.lote,o.limite]),[["A",36],["B",5]]);
  assert.deepEqual(campanhas.oportunidades(6,true),[]);
  assert.deepEqual(campanhas.oportunidades(3,false),[]);
});

test("lote vencendo hoje, lote distante e preço abaixo do custo não recebem campanha",()=>{
  const lote=(codigo,vence,custo)=>({
    codigo, unidades:12, reservas:0, chegada:Validade.HOJE, vence, custo, moeda:"BRL"
  });
  const estoque=Validade.montarEstoque({lotes:[
    lote("HOJE",Validade.HOJE,1200),
    lote("DISTANTE","2027-02-02",1200),
    lote("CARO","2026-12-30",6000)
  ]});
  assert.deepEqual(Campanha.criar(estoque).oportunidades(0,true),[]);
  assert.throws(()=>Campanha.criar(estoque,{precoOferta:0}),/valores fictícios/);
});

test("aprovar não baixa ou reserva estoque e repetir a aprovação preserva o recibo",()=>{
  const {estoque,campanhas,revisao}=preparar();
  const saldo=estoque.saldo();
  const aprovada=campanhas.aprovar(revisao.id,3,true);
  assert.equal(campanhas.aprovar(revisao.id,3,true),aprovada);
  assert.deepEqual(estoque.saldo(),saldo);
  assert.equal(estoque.versao(),0);
  assert.throws(()=>campanhas.revisar("A",3,true),/campanha ativa/);
});

test("mudança de ritmo, cobertura ou versão do estoque invalida revisão de campanha",()=>{
  const {estoque,campanhas,revisao}=preparar();
  assert.throws(()=>campanhas.aprovar(revisao.id,1,true),/giro mudou/);
  assert.throws(()=>campanhas.aprovar(revisao.id,3,false),/giro mudou/);
  estoque.baixarLote("A",1,0);
  assert.throws(()=>campanhas.aprovar(revisao.id,3,true),/estoque ou o giro mudou/);
  assert.deepEqual(campanhas.historico(),[]);
});

test("registrar retirada reduz o estoque, recalcula a sobra e apura margem uma vez",()=>{
  const {estoque,campanhas,revisao}=preparar();
  campanhas.aprovar(revisao.id,3,true);
  const recibo=campanhas.registrar(revisao.id,"RET-1",4,3,true);
  assert.deepEqual(recibo,{
    id:revisao.id, referencia:"RET-1", unidades:4, custo:1280, receita:1800, moeda:"BRL"
  });
  assert.equal(campanhas.registrar(revisao.id,"RET-1",4,9,false),recibo);
  assert.throws(()=>campanhas.registrar(revisao.id,"RET-1",5,3,true),/outros dados/);
  assert.equal(estoque.saldo().find(l=>l.codigo==="A").unidades,44);
  assert.equal(estoque.saldo().find(l=>l.codigo==="A").custo,14080);
  assert.equal(campanhas.oportunidades(3,true)[0].limite,8);
  assert.equal(campanhas.historico()[0].receita-campanhas.historico()[0].custo,520);
  assert.equal(estoque.versao(),1);
});

test("retirada posterior respeita a sobra atual e o teto aprovado mesmo se o giro cair",()=>{
  const {estoque,campanhas,revisao}=preparar();
  campanhas.aprovar(revisao.id,3,true);
  assert.throws(()=>campanhas.registrar(revisao.id,"RET-1",1,6,true),/sobra elegível/);
  assert.throws(()=>campanhas.registrar(revisao.id,"RET-1",1,3,false),/sobra elegível/);
  assert.throws(()=>campanhas.registrar(revisao.id,"RET-1",13,1,true),/até 12/);
  assert.equal(estoque.versao(),0);
  campanhas.registrar(revisao.id,"RET-1",12,1,true);
  assert.equal(campanhas.historico()[0].encerrada,true);
  assert.throws(()=>campanhas.registrar(revisao.id,"RET-2",1,1,true),/não está ativa/);
});

test("encerrar a campanha libera nova revisão sem perder o histórico",()=>{
  const {campanhas,revisao}=preparar();
  campanhas.aprovar(revisao.id,3,true);
  campanhas.registrar(revisao.id,"RET-1",4,3,true);
  campanhas.encerrar(revisao.id);
  const nova=campanhas.revisar("A",3,true);
  campanhas.aprovar(nova.id,3,true);
  campanhas.encerrar(revisao.id);
  assert.throws(()=>campanhas.revisar("A",3,true),/campanha ativa/);
  assert.equal(nova.oferta.limite,8);
  assert.equal(campanhas.historico()[0].unidades,4);
});

test("baixa parcial preserva reserva e custo em centavos e bloqueia trânsito",()=>{
  const lote={codigo:"RES",unidades:3,reservas:1,chegada:Validade.HOJE,
    vence:"2026-12-29",custo:1000,moeda:"BRL"};
  const estoque=Validade.montarEstoque({lotes:[lote,Validade.INICIAL[2]]});
  assert.throws(()=>estoque.baixarLote("TR",1,0),/indisponível/);
  assert.throws(()=>estoque.baixarLote("RES",3,0),/unidades livres/);
  const a=estoque.baixarLote("RES",1,0);
  assert.throws(()=>estoque.baixarLote("RES",1,0),/estoque mudou/);
  const b=estoque.baixarLote("RES",1,1);
  const restou=estoque.saldo()[0];
  assert.equal(restou.unidades,1);
  assert.equal(restou.reservas,1);
  assert.equal(a.custo+b.custo+restou.custo,1000);
});
