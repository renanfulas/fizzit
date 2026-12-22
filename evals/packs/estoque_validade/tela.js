"use strict";

const el=id=>document.getElementById(id);
const estoque=Validade.montarEstoque();
const brl=new Intl.NumberFormat("pt-BR",{style:"currency",currency:"BRL"});
const moeda=n=>brl.format(n/100);
const data=iso=>iso.slice(8,10)+"/"+iso.slice(5,7)+"/"+iso.slice(0,4);
let pendente=null;

function criar(pai,tag,texto) {
  const no=document.createElement(tag);
  no.textContent=texto;
  pai.append(no);
  return no;
}

function aviso(texto,erro=false) {
  el("mensagem").textContent=texto;
  el("mensagem").classList.toggle("erro",erro);
}

function mostrarSaldo(lotes) {
  const painel=el("saldo");
  painel.replaceChildren();
  let disponivel=0, reservado=0, previsto=0;
  for (const l of lotes) {
    if(l.chegada>Validade.HOJE) previsto+=l.unidades;
    else if(l.vence>=Validade.HOJE) {
      disponivel+=l.unidades-l.reservas;
      reservado+=l.reservas;
    }
  }
  for(const [titulo,valor] of [["Livres hoje",disponivel],["Reservadas",reservado],["A caminho",previsto]]) {
    criar(painel,"dt",titulo);
    criar(painel,"dd",String(valor)+" latas");
  }
}

function projetar() {
  const lotes=estoque.saldo();
  mostrarSaldo(lotes);
  const plano=Validade.planejar(lotes,{ritmo:Number(el("ritmo").value),cobertura:el("cobertura").checked});
  const quadro=el("decisao"), riscos=el("riscos");
  quadro.replaceChildren();
  riscos.replaceChildren();
  quadro.classList.toggle("atencao",plano.situacao==="incompleto" || plano.perda>0);
  if(plano.situacao==="incompleto") {
    criar(quadro,"strong","Confira as saídas antes de decidir");
    criar(quadro,"p","O histórico parcial impede estimar perdas e recomendar uma compra.");
    for(const l of lotes) {
      criar(riscos,"p","Lote "+l.codigo+" · Vence em "+data(l.vence));
    }
    return;
  }
  const textos={
    repor:"Compra sugerida · "+(plano.compra?.caixas || 0)+" caixas",
    negociar:"Negociar quantidade menor",
    esperar:"Aguardar antes de comprar"
  };
  criar(quadro,"strong",textos[plano.situacao]);
  if(plano.compra) {
    criar(quadro,"p",plano.compra.unidades+" latas · "+moeda(plano.compra.custo));
    criar(quadro,"p","Entrega em "+Validade.OPCAO.diasEntrega+" dias · "+
      Validade.OPCAO.duracao+" dias para venda após a chegada.");
    criar(quadro,"p","Falta projetada até a próxima revisão · "+plano.falta+" → "+plano.depois+" latas.");
  } else if(plano.situacao==="negociar") {
    criar(quadro,"p","A demanda comporta "+plano.limite+" caixa(s). O fornecedor exige "+plano.minimo+".");
  } else {
    criar(quadro,"p",plano.falta ?
      "Neste cenário, comprar não reduz a falta sem elevar a sobra." :
      "O saldo previsto cobre as saídas até a próxima revisão.");
  }
  if(plano.antes) criar(quadro,"p","Podem faltar "+plano.antes+" latas antes de chegar uma compra nova.");
  if(plano.perda) criar(quadro,"p","Custo da sobra em risco · "+moeda(plano.perda)+".");
  for (const l of plano.risco) {
    const linha=criar(riscos,"div","");
    linha.className="risco";
    criar(linha,"strong","Lote "+l.codigo+" · "+(l.vencido?"Vencido":"Vence em "+data(l.validade)));
    let texto=l.sobra ? l.sobra+" em risco · "+moeda(l.custo) :
      "Sem sobra projetada nas unidades livres";
    if(l.chegada>Validade.HOJE) texto+=" · Previsto para "+data(l.chegada);
    if(l.reservadas) texto+=" · "+l.reservadas+" reservadas";
    criar(linha,"p",texto);
  }
}

function mostrarSegundo() {
  el("segundo").hidden=el("segundo").disabled=!el("dividir").checked;
}
el("dividir").onchange=mostrarSegundo;

el("recebimento").oninput=()=>{
  if(pendente) {
    pendente=null;
    el("revisao").hidden=true;
    aviso("Os dados mudaram. Revise a entrada novamente.");
  }
};

el("recebimento").onsubmit=evento=>{
  evento.preventDefault();
  pendente=null;
  el("revisao").hidden=true;
  const linha=n=>({codigo:el("codigo-"+n).value,caixas:Number(el("caixas-"+n).value),
    validade:el("validade-"+n).value});
  try {
    const resultado=estoque.preparar({
      referencia:el("ref").value, embalagem:Number(el("embalagem").value),
      custoCaixa:el("custo").value, linhas:el("dividir").checked?[linha(1),linha(2)]:[linha(1)]
    });
    if(resultado.repetido) {
      aviso("Essa entrega já foi registrada. O saldo segue igual.");
      return;
    }
    pendente=resultado;
    el("recebido").textContent=resultado.unidades+" latas · "+moeda(resultado.custo)+" · "+resultado.referencia;
    const lista=el("lotes-revisados");
    lista.replaceChildren();
    for(const l of resultado.lotes) criar(lista,"li",l.codigo+" · "+l.unidades+" latas · "+data(l.vence));
    el("revisao").hidden=false;
    aviso("Conferência pronta. A entrega só entra no saldo após a confirmação.");
  } catch(erro) {
    aviso(erro.message,true);
  }
};

el("confirmar").onclick=()=>{
  if(!pendente) return;
  try {
    const r=estoque.confirmar(pendente.id);
    aviso(r.repetido?"Essa entrega já foi registrada.":"Entrada registrada no estoque da simulação.");
    pendente=null;
    el("revisao").hidden=true;
    projetar();
  } catch(erro) {
    aviso(erro.message,true);
  }
};

function conferirDescricao() {
  pendente=null;
  el("revisao").hidden=true;
  const texto=el("fala").value.trim();
  if(!texto) return aviso("Conte em texto ou anexe um áudio para preencher a entrega.",true);
  try {
    const relato=FalaEntrega.descrever(texto);
    el("ref").value=relato.referencia ?? "";
    el("embalagem").value=relato.embalagem ?? "";
    el("custo").value=relato.custoCaixa ?? "";
    for(let i=1;i<=2;i++){
      const lote=relato.linhas[i-1];
      el("codigo-"+i).value=lote?.codigo ?? "";
      el("caixas-"+i).value=lote?.caixas ?? "";
      el("validade-"+i).value=lote?.validade ?? "";
    }
    el("dividir").checked=relato.linhas.length===2;
    mostrarSegundo();
    el("confirmar-produto").hidden=el("produto-verificado").disabled=relato.produto;
    el("produto-verificado").checked=false;
    el("confirmar-caixas").hidden=el("caixas-verificadas").disabled=!relato.divergente;
    el("caixas-verificadas").checked=false;
    if(relato.pendencias.length){
      aviso("Ainda falta conferir "+relato.pendencias.join(", ") + ".");
    } else {
      el("recebimento").requestSubmit();
    }
  } catch(erro) {
    aviso(erro.message,true);
  }
}
el("interpretar").onclick=conferirDescricao;
el("fala").oninput=()=>{
  if(pendente) {
    pendente=null;
    el("revisao").hidden=true;
    aviso("A descrição mudou. Preencha a revisão novamente.");
  }
};

el("ritmo").onchange=projetar;
el("cobertura").onchange=projetar;
projetar();
