"use strict";

const contas=ContasPagar.abrir();
const el=id=>document.getElementById(id);
const brl=new Intl.NumberFormat("pt-BR",{style:"currency",currency:"BRL"});
const valor=centavos=>brl.format(centavos/100);
const data=iso=>iso.split("-").reverse().join("/");
const nome=c=>ContasPagar.FORNECEDORES[c.fornecedor];
let pendente=null;

function criar(pai,tag,texto) {
  const novo=document.createElement(tag);
  novo.textContent=texto;
  pai.append(novo);
  return novo;
}

function aviso(mensagem,erro=false) {
  el("status-contas").textContent=mensagem;
  el("status-contas").classList.toggle("erro",erro);
}

function botao(pai,texto,acao) {
  const b=criar(pai,"button",texto);
  b.type="button";
  b.onclick=acao;
}

function atualizar() {
  const lista=el("lista-contas"), registros=contas.listar();
  lista.replaceChildren();
  const abertos=registros.filter(c=>!c.operacao);
  const vencidas=abertos.filter(c=>c.dias<0).length;
  const proximas=abertos.filter(c=>c.dias>=0 && c.dias<=7).length;
  el("alertas-contas").textContent="A revisar · "+vencidas+" em atraso · "+proximas+" nos próximos 7 dias.";
  for(const c of registros) {
    const ficha=criar(lista,"article","");
    ficha.className="contas-lista-item";
    criar(ficha,"h3",nome(c)+" · "+c.documento);
    const vence=criar(ficha,"p","Vencimento "+data(c.vencimento)+" · "+
      (c.dias<0 ? "Em atraso" : c.dias===0 ? "Hoje" : "Em "+c.dias+" dias"));
    if(c.dias<0 && !c.operacao) vence.className="contas-alerta";
    if(c.fechamento) criar(ficha,"p","Fechamento da fatura "+data(c.fechamento)+".");
    if(c.operacao) {
      operacao(ficha,c);
      continue;
    }
    criar(ficha,"p","Valor informado "+valor(c.original)+".");
    botao(ficha,"Revisar "+c.documento,()=>revisar(c.id));
  }
}

function revisar(id) {
  try {
    const r=contas.revisar(id);
    pendente=r;
    el("empresa-revisao").textContent=nome(r.conta)+" · "+r.conta.documento;
    const valores=el("valores-revisao");
    valores.replaceChildren();
    for(const [titulo,centavos] of [["Original",r.conta.original],["Encargos",r.encargos],["Total",r.total]]){
      const campo=criar(valores,"div","");
      criar(campo,"dt",titulo);
      criar(campo,"dd",valor(centavos));
    }
    el("destino-revisao").textContent="Beneficiário "+nome(r.conta)+
      " · Destino de teste "+r.destino+".";
    const ajuste=el("ajuste-revisao");
    ajuste.replaceChildren();
    el("revisao-conta").hidden=false;
    if(r.encargos) {
      const opcoes=criar(ajuste,"details","");
      criar(opcoes,"summary","Testar mudança de valor na fonte");
      botao(opcoes,"Simular atualização dos encargos",()=>{
        contas.ajustarEncargos(id);
        aviso("Encargos atualizados na fonte fictícia. A revisão exibida precisa ser refeita.");
      });
    }
    aviso("");
    el("aprovar-conta").focus();
  } catch(erro) {
    pendente=null;
    el("revisao-conta").hidden=true;
    aviso(erro.message,true);
  }
}

function operacao(ficha,c) {
  const {revisao,situacao}=c.operacao;
  const rotulo={agendada:"Agendada na simulação",incerta:"Resultado a conferir",
    liquidada:"Liquidada na simulação",falhou:"Falhou na simulação"};
  const linha=criar(ficha,"p",rotulo[situacao]+" · "+valor(revisao.total)+" · "+revisao.id);
  if(situacao==="incerta") {
    linha.className="contas-alerta";
    criar(ficha,"p","Consulte a fonte para confirmar o resultado. O agendamento já está registrado.");
  }
  if(situacao==="falhou") criar(ficha,"p","Confira a conta e o registro da operação na fonte.");
  if(situacao!=="agendada" && situacao!=="incerta") return;
  const detalhes=criar(ficha,"details","");
  criar(detalhes,"summary","Testar retorno da fonte fictícia");
  const acoes=criar(detalhes,"div","");
  acoes.className="contas-retornos";
  for(const [estado,rotulo] of [["incerta","Simular resultado incerto"],
    ["liquidada","Confirmar liquidação fictícia"],["falhou","Simular falha"]]){
    if(estado===situacao) continue;
    botao(acoes,rotulo,()=>{
      contas.conferirResultado(c.id,estado);
      aviso(estado==="incerta" ? "Resultado pendente de conferência." :
        "Resultado conferido na fonte fictícia.");
      atualizar();
    });
  }
}

for(const [id,fornecedor] of Object.entries(ContasPagar.FORNECEDORES)){
  const opcao=criar(el("fornecedor"),"option",fornecedor);
  opcao.value=id;
}

el("conta-exemplo").onclick=()=>{
  const amostra=ContasPagar.AMOSTRAS[2];
  el("fornecedor").value=amostra.fornecedor;
  el("documento").value=amostra.documento;
  el("vencimento").value=amostra.vencimento;
  el("valor").value=(amostra.original/100).toFixed(2).replace(".",",");
  aviso("");
};

el("registrar-conta").onsubmit=evento=>{
  evento.preventDefault();
  try {
    const c=contas.registrar({
      fornecedor:el("fornecedor").value, documento:el("documento").value,
      vencimento:el("vencimento").value, original:ContasPagar.moeda(el("valor").value)
    });
    aviso(c.repetida ? "Essa conta já aparece na agenda." : "Conta registrada na agenda.");
    atualizar();
  } catch(erro) {
    aviso(erro.message,true);
  }
};

el("aprovar-conta").onclick=()=>{
  if(!pendente) return;
  try {
    const op=contas.aprovar(pendente.conta.id,pendente.id);
    aviso("Agendamento simulado registrado · "+valor(op.revisao.total)+".");
    atualizar();
  } catch(erro) {
    aviso(erro.message,true);
  } finally {
    pendente=null;
    el("revisao-conta").hidden=true;
  }
};

atualizar();
