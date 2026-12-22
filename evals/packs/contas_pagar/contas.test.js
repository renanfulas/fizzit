"use strict";

const test=require("node:test");
const assert=require("node:assert/strict");
const Contas=require("./contas.js");

const CAFÉ="cafe:FAT-CAFE";

test("agenda distingue vencimento atrasado e fechamento de fatura",()=>{
  const agenda=Contas.abrir().listar();
  assert.deepEqual(agenda.map(c=>[c.documento,c.dias,c.fechamento]),[
    ["FAT-CAFE",-3,""],["FAT-EMBALAGENS",2,"2026-12-16"]
  ]);
});

test("valor em reais vira centavos sem arredondamento e inválidos são recusados",()=>{
  assert.equal(Contas.moeda("83,50"),8350);
  assert.equal(Contas.moeda("5,9"),590);
  for(const v of ["0","NaN","1.000,00","15,004","-4","6e2"]){
    assert.throws(()=>Contas.moeda(v),/reais|maior que zero/);
  }
});

test("documento duplicado tem uma entrada e divergência não substitui a primeira",()=>{
  const contas=Contas.abrir(), exemplo=Contas.AMOSTRAS[2];
  const conta=contas.registrar(exemplo);
  assert.equal(conta.repetida,false);
  assert.equal(contas.registrar({...exemplo,documento:"  fat-copa "}).repetida,true);
  assert.throws(()=>contas.registrar({...exemplo,original:8400}),/outros dados/);
  assert.equal(contas.listar().length,3);
  assert.equal(contas.revisar(conta.id).total,8350);
});

test("agenda pode registrar sem fonte de teste e não aprova sem conferência",()=>{
  const contas=Contas.abrir(), exemplo=Contas.AMOSTRAS[2];
  const conta=contas.registrar({...exemplo,documento:"FAT-EXEMPLO"});
  assert.throws(()=>contas.revisar(conta.id),/Falta conferir/);
  assert.throws(()=>contas.aprovar(conta.id,"REV-1"),/revisão vigente/);
  const divergente=contas.registrar({...exemplo,vencimento:"2026-12-28"});
  assert.throws(()=>contas.revisar(divergente.id),/divergem da fonte/);
  assert.throws(()=>contas.registrar({...exemplo,vencimento:"2026-02-30"}),/vencimento válido/);
});

test("novo valor na fonte obriga nova aprovação e o agendamento preserva o total revisto",()=>{
  const contas=Contas.abrir();
  const anterior=contas.revisar(CAFÉ);
  assert.equal(anterior.total,48640);
  assert.equal(anterior.destino,"DESTINO-CAFE");
  contas.ajustarEncargos(CAFÉ);
  assert.throws(()=>contas.aprovar(CAFÉ,anterior.id),/total mudou/);
  const nova=contas.revisar(CAFÉ);
  assert.throws(()=>contas.aprovar(CAFÉ,anterior.id),/revisão vigente/);
  assert.equal(nova.total,48750);
  const operacao=contas.aprovar(CAFÉ,nova.id);
  assert.equal(operacao.situacao,"agendada");
  assert.equal(operacao.revisao.total,48750);
  assert.equal(contas.aprovar(CAFÉ,nova.id),operacao);
  assert.throws(()=>contas.aprovar(CAFÉ,anterior.id),/operação para acompanhar/);
});

test("resultado incerto mantém a mesma operação até a conferência de liquidação",()=>{
  const contas=Contas.abrir(), revisao=contas.revisar(CAFÉ);
  contas.aprovar(CAFÉ,revisao.id);
  const incerta=contas.conferirResultado(CAFÉ,"incerta");
  assert.equal(incerta.situacao,"incerta");
  assert.equal(contas.aprovar(CAFÉ,revisao.id),incerta);
  assert.throws(()=>contas.revisar(CAFÉ),/operação para acompanhar/);
  const conferida=contas.conferirResultado(CAFÉ,"liquidada");
  assert.equal(conferida.revisao,revisao);
  assert.equal(contas.conferirResultado(CAFÉ,"liquidada"),conferida);
  assert.throws(()=>contas.conferirResultado(CAFÉ,"falhou"),/resultado final/);
  assert.equal(contas.listar().filter(c=>c.operacao).length,1);
});

test("falha final permanece registrada e não agenda outra vez",()=>{
  const contas=Contas.abrir(), revisao=contas.revisar(CAFÉ);
  assert.throws(()=>contas.conferirResultado(CAFÉ,"liquidada"),/ainda não tem/);
  contas.aprovar(CAFÉ,revisao.id);
  assert.throws(()=>contas.conferirResultado(CAFÉ,"desconhecido"),/resultados da fonte/);
  const falha=contas.conferirResultado(CAFÉ,"falhou");
  assert.equal(contas.aprovar(CAFÉ,revisao.id),falha);
  assert.throws(()=>contas.conferirResultado(CAFÉ,"liquidada"),/resultado final/);
});
