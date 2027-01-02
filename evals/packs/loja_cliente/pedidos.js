"use strict";

const el=id=>document.getElementById(id);
const rotulos={
  aguardando:"Aguardando aceite", aceito:"Aceito na simulação",
  recusado:"Recusado", expirado:"Prazo encerrado"
};
const brl=new Intl.NumberFormat("pt-BR",{style:"currency",currency:"BRL"});
const tempoLimiteMs=10_000;
let ocupada=false;
let filaDesatualizada=false;

function criar(pai,tag,texto,classe) {
  const no=document.createElement(tag);
  no.textContent=texto;
  if (classe) no.className=classe;
  pai.append(no);
  return no;
}

function botao(pai,texto,acao,classe) {
  const b=criar(pai,"button",texto,classe);
  b.type="button";
  b.onclick=acao;
}

function exibir({pedidos,semana}) {
  const fila=el("fila"), resumo=el("semana");
  fila.replaceChildren();
  resumo.replaceChildren();
  if (!pedidos.length) criar(fila,"article","Os pedidos do cliente aparecem aqui após a confirmação.");
  for (const pedido of pedidos) {
    const ficha=criar(fila,"article","");
    ficha.dataset.pedido=pedido.numero;
    criar(ficha,"h3",pedido.numero);
    criar(ficha,"p",rotulos[pedido.estado],"status").dataset.estado=pedido.estado;
    const lista=criar(ficha,"ul","");
    for (const item of pedido.itens) criar(lista,"li",item.qtd+" × "+item.nome);
    criar(ficha,"p",brl.format(pedido.centavos/100),"total");
    if (pedido.estado==="aguardando") {
      const acoes=criar(ficha,"div","","acoes");
      for (const [aceitar,label] of [[true,"Aceitar"],[false,"Recusar"]]) {
        const decisao={aceitar,pedido:pedido.numero,versao:pedido.versao,
          evento:crypto.randomUUID().replaceAll("-","")};
        botao(acoes,label,()=>decidir(decisao),aceitar?"primario":"");
      }
    }
  }
  const data=iso=>iso.slice(8,10)+"/"+iso.slice(5,7);
  criar(resumo,"p",data(semana.inicio)+" a "+data(semana.fim)+" · Semana da simulação");
  const numeros=criar(resumo,"dl","");
  for (const [label,valor] of [
    ["Solicitados",semana.solicitados],["Aguardando",semana.aguardando],
    ["Aceitos",semana.aceitos],["Recusados",semana.recusados],["Prazo encerrado",semana.expirados],
    ["Valor dos aceitos",brl.format(semana.aceitos_centavos/100)]
  ]) {
    criar(numeros,"dt",label);
    criar(numeros,"dd",String(valor));
  }
  if (semana.itens_aceitos.length) {
    criar(resumo,"h3","Itens em pedidos aceitos");
    const lista=criar(resumo,"ul","");
    for (const item of semana.itens_aceitos) criar(lista,"li",item.qtd+" × "+item.nome);
  }
  criar(resumo,"p","Os valores são dos pedidos, sem registro de recebimento.");
}

function travar(valor) {
  document.querySelectorAll("#fila button").forEach(b=>b.disabled=valor || filaDesatualizada);
  el("atualizar").disabled=valor;
}
async function carregar() {
  const {r,dados,leituraFalhou}=await requisitar("/pedidos/estado");
  if (!r.ok) throw new Error("Não consegui carregar os pedidos.");
  if (leituraFalhou) throw new Error("Não consegui ler os pedidos.");
  exibir(dados);
}
function focarMensagem() {
  const mensagem=el("mensagem");
  if (typeof mensagem.focus==="function") mensagem.focus();
}
async function requisitar(url,opcoes={}) {
  const controle=new AbortController();
  const limite=setTimeout(()=>controle.abort(),tempoLimiteMs);
  try {
    const r=await fetch(url,{...opcoes,signal:controle.signal});
    try {
      return {r,dados:await r.json(),leituraFalhou:false};
    } catch {
      return {r,dados:undefined,leituraFalhou:true};
    }
  } finally {
    clearTimeout(limite);
  }
}
async function atualizar() {
  if (ocupada) return;
  ocupada=true;
  travar(true);
  try {
    await carregar();
    filaDesatualizada=false;
    el("mensagem").textContent="";
  } catch {
    filaDesatualizada=true;
    el("mensagem").textContent="Não consegui atualizar a fila. Tente Atualizar de novo antes de decidir.";
  } finally {
    ocupada=false;
    travar(false);
  }
}
async function decidir(decisao) {
  if (ocupada) return;
  ocupada=true;
  travar(true);
  try {
    const {r,dados,leituraFalhou}=await requisitar("/pedidos/decisao",{method:"POST",headers:{"Content-Type":"application/json"},
      body:JSON.stringify(decisao)});
    const mensagem=r.ok ? "Decisão registrada." : r.status >= 500
      ? "Não consegui confirmar se a decisão foi registrada. Atualize a fila."
      : leituraFalhou
        ? "O servidor recusou a decisão, mas não consegui ler o motivo. Atualize a fila."
        : dados?.erro ?? "O servidor recusou a decisão.";
    el("mensagem").textContent=mensagem;
    try {
      await carregar();
      filaDesatualizada=false;
    } catch {
      filaDesatualizada=true;
      el("mensagem").textContent=mensagem+" Não consegui atualizar a fila. Use Atualizar antes de decidir de novo.";
    }
    focarMensagem();
  } catch {
    filaDesatualizada=true;
    el("mensagem").textContent="Não consegui confirmar se a decisão foi registrada. Atualize a fila antes de decidir novamente.";
    focarMensagem();
  } finally {
    ocupada=false;
    travar(false);
  }
}
el("atualizar").onclick=atualizar;
window.addEventListener("focus",atualizar);
atualizar();
