"use strict";

const el=id=>document.getElementById(id);
const estoque=Validade.montarEstoque();
const compras=Compras.criar(estoque);
const campanhas=CampanhaValidade.criar(estoque);
const brl=new Intl.NumberFormat("pt-BR",{style:"currency",currency:"BRL"});
const moeda=n=>brl.format(n/100);
const data=iso=>iso.slice(8,10)+"/"+iso.slice(5,7)+"/"+iso.slice(0,4);
let pendente=null;
let compraPendente=null;
let campanhaPendente=null;
let retirada=1;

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
function focar(id) {
  const alvo=el(id);
  if(typeof alvo.focus==="function") alvo.focus();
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
  mostrarCotacoes();
  mostrarCampanhas();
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

function avisoCompra(texto,erro=false) {
  el("mensagem-compra").textContent=texto;
  el("mensagem-compra").classList.toggle("erro",erro);
}

function parametros() {
  return [Number(el("ritmo").value),el("cobertura").checked];
}

function avisoCampanha(texto, erro=false) {
  el("mensagem-campanha").textContent=texto;
  el("mensagem-campanha").classList.toggle("erro",erro);
}

function mostrarCampanhas() {
  const ofertas=el("ofertas-validade"), andamento=el("andamento-campanha");
  ofertas.replaceChildren();
  andamento.replaceChildren();
  const historico=campanhas.historico(), [ritmo,cobertura]=parametros();
  const abertas=new Set(historico.filter(c=>!c.encerrada).map(c=>c.oferta.lote));
  const oportunidades=campanhas.oportunidades(ritmo,cobertura);
  const novas=oportunidades.filter(o=>!abertas.has(o.lote));
  if(!novas.length && !abertas.size) {
    criar(ofertas,"p",cobertura ? "Nenhuma sobra elegível projetada para os próximos 30 dias." :
      "Complete o histórico de saídas para avaliar uma campanha.");
  }
  for(const o of novas) {
    const ficha=criar(ofertas,"article","");
    ficha.className="cotacao";
    criar(ficha,"h3","Lote "+o.lote+" · "+o.limite+" latas em risco");
    criar(ficha,"p","Vence em "+data(o.validade)+" · "+moeda(o.riscoCentavos)+" a custo.");
    const botao=criar(ficha,"button","Revisar oferta do lote "+o.lote);
    botao.type="button";
    botao.className="principal";
    botao.onclick=()=>revisarCampanha(o.lote);
  }
  for(const c of historico) {
    const ficha=criar(andamento,"article","");
    ficha.className="pedido-compra";
    criar(ficha,"h3",c.id+" · Lote "+c.oferta.lote+" · "+(c.encerrada?"Encerrada":"Aprovada"));
    criar(ficha,"p",c.unidades+" de "+c.oferta.limite+" latas retiradas · Receita "+
      moeda(c.receita)+" · Margem bruta dos itens "+moeda(c.receita-c.custo)+".");
    if(!c.encerrada) {
      const atual=oportunidades.find(o=>o.lote===c.oferta.lote);
      const limite=Math.min(atual?.limite ?? 0,c.oferta.limite-c.unidades);
      criar(ficha,"p",moeda(c.oferta.precoOferta)+" por lata · Retirada até "+data(c.oferta.retiradaAte)+".");
      if(!atual) criar(ficha,"p",cobertura ? "A projeção atual não libera mais retiradas." :
        "Complete o histórico de saídas antes de registrar a retirada.");
      if(limite) formularioRetirada(ficha,c.id,limite);
      const encerrar=criar(ficha,"button","Encerrar campanha");
      encerrar.type="button";
      encerrar.onclick=()=>{
        campanhas.encerrar(c.id);
        avisoCampanha("Campanha encerrada. As retiradas registradas seguem no histórico.");
        projetar();
      };
    }
  }
}

function formularioRetirada(ficha, id, limite) {
  const form=criar(ficha,"form","");
  form.className="registrar-retirada";
  const rotulo=criar(form,"label","Latas retiradas");
  const campo=criar(rotulo,"input","");
  campo.type="number";
  campo.min="1";
  campo.max=String(limite);
  campo.required=true;
  const botao=criar(form,"button","Registrar retirada simulada");
  botao.className="principal";
  form.onsubmit=evento=>{
    evento.preventDefault();
    try {
      const r=campanhas.registrar(id,"RET-"+retirada,Number(campo.value),...parametros());
      retirada++;
      avisoCampanha(r.unidades+" latas retiradas do estoque · "+moeda(r.receita)+" de receita simulada.");
      projetar();
    } catch(erro) {
      avisoCampanha(erro.message,true);
    }
  };
}

function revisarCampanha(lote) {
  try {
    campanhaPendente=campanhas.revisar(lote,...parametros());
    const o=campanhaPendente.oferta;
    el("resumo-campanha").textContent="Lote "+lote+" · Até "+o.limite+" latas por "+
      moeda(o.precoOferta)+" cada. Preço habitual de "+moeda(o.precoNormal)+".";
    el("prazo-campanha").textContent="Retirada até "+data(o.retiradaAte)+". Validade do lote em "+
      data(o.validade)+". A aprovação registra a oferta só nesta aba.";
    el("revisao-campanha").hidden=false;
    avisoCampanha("");
    focar("titulo-revisao-campanha");
  } catch(erro) {
    avisoCampanha(erro.message,true);
    focar("mensagem-campanha");
  }
}

el("aprovar-campanha").onclick=()=>{
  if(!campanhaPendente) return;
  try {
    campanhas.aprovar(campanhaPendente.id,...parametros());
    avisoCampanha("Oferta aprovada. Registre as retiradas para ver o saldo e a margem.");
    projetar();
  } catch(erro) {
    avisoCampanha(erro.message,true);
  } finally {
    campanhaPendente=null;
    el("revisao-campanha").hidden=true;
    focar("mensagem-campanha");
  }
};

function mostrarCotacoes() {
  const quadro=el("fornecedores"), historico=el("compras-lista");
  quadro.replaceChildren();
  historico.replaceChildren();
  for(const oferta of compras.comparar(...parametros())) {
    const c=oferta.condicoes, ficha=criar(quadro,"article","");
    ficha.className="cotacao";
    criar(ficha,"h3",oferta.nome);
    criar(ficha,"p",moeda(c.custoCaixa)+"/caixa · Frete "+moeda(oferta.frete));
    const condicoes=criar(ficha,"p","Entrega em "+c.diasEntrega+" dia(s) · "+
      c.duracao+" dias de validade na chegada.");
    condicoes.className="dica";
    criar(ficha,"p","Mínimo de "+c.minimoCaixas+" caixas · "+moeda(oferta.totalMinimo)+" com frete.");
    if(oferta.compra) {
      criar(ficha,"p",oferta.compra.caixas+" caixas por "+moeda(oferta.compra.total)+" com frete.");
      const botao=criar(ficha,"button","Revisar compra");
      botao.type="button";
      botao.className="principal";
      botao.onclick=()=>revisarCompra(oferta.id);
    } else {
      const motivos={
        negociar:"O mínimo excede o giro seguro de "+oferta.limite+" caixa(s).",
        esperar:"Não há volume seguro para este cenário.",
        incompleto:"Complete os registros de saídas antes de cotar.",
        expirada:"A cotação venceu."
      };
      criar(ficha,"p",motivos[oferta.situacao]);
    }
  }
  const pedidos=compras.historico();
  el("compras-previstas").hidden=!pedidos.length;
  for(const pedido of pedidos) {
    const ficha=criar(historico,"article","");
    ficha.className="pedido-compra";
    criar(ficha,"strong",pedido.referencia+" · "+pedido.fornecedor);
    criar(ficha,"p",pedido.caixas+" caixas · "+moeda(pedido.total)+" com frete · "+
      (pedido.pendente ? "A caminho" : "Entrada conferida"));
    if(pedido.pendente) criar(ficha,"p","Use a referência "+pedido.referencia+" ao receber a entrega.");
  }
}

function revisarCompra(id) {
  try {
    compraPendente=compras.revisar(id,...parametros());
    const o=compraPendente.oferta, p=o.compra;
    el("resumo-compra").textContent=o.nome+" · "+p.caixas+" caixas ("+p.unidades+" latas) · "+
      moeda(p.custo)+" em mercadoria + "+moeda(o.frete)+" de frete = "+moeda(p.total)+".";
    el("impacto-compra").textContent="Chegada prevista para "+data(p.chegada)+
      ". Falta projetada até a revisão · "+o.falta+" → "+o.depois+" latas.";
    el("revisao-compra").hidden=false;
    avisoCompra("Confira a quantidade e o total da compra fictícia.");
    focar("titulo-revisao-compra");
  } catch(erro) {
    avisoCompra(erro.message,true);
    focar("mensagem-compra");
  }
}

el("aprovar-compra").onclick=()=>{
  if(!compraPendente) return;
  try {
    const p=compras.aprovar(compraPendente.id,...parametros());
    avisoCompra("Pedido "+p.referencia+" registrado. A quantidade entrou apenas como prevista.");
    compraPendente=null;
    el("revisao-compra").hidden=true;
    projetar();
  } catch(erro) {
    compraPendente=null;
    el("revisao-compra").hidden=true;
    avisoCompra(erro.message,true);
  }
  focar("mensagem-compra");
};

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
    if(resultado.prevista) el("recebido").textContent+=". A entrada substitui a previsão deste pedido.";
    const lista=el("lotes-revisados");
    lista.replaceChildren();
    for(const l of resultado.lotes) criar(lista,"li",l.codigo+" · "+l.unidades+" latas · "+data(l.vence));
    el("revisao").hidden=false;
    aviso(resultado.validadeMenor ?
      "Um lote vence antes do previsto na compra. Confira a validade antes de confirmar." :
      "Conferência pronta. A entrega só entra no saldo após a confirmação.");
    focar("titulo-revisao-entrada");
  } catch(erro) {
    aviso(erro.message,true);
    focar("mensagem");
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
  focar("mensagem");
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

