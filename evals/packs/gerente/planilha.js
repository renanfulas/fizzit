"use strict";

const el=id=>document.getElementById(id);
const brl=new Intl.NumberFormat("pt-BR",{style:"currency",currency:"BRL"});
let ocupada=false, id="";

function mensagem(texto,erro=false) {
  el("mensagem").textContent=texto;
  el("mensagem").classList.toggle("erro",erro);
}
function criar(pai,tag,texto) {
  const item=document.createElement(tag);
  item.textContent=texto;
  pai.append(item);
  return item;
}
function travar() {
  el("csv").disabled=el("conferir").disabled=ocupada || Boolean(id);
  el("aprovar").disabled=el("recusar").disabled=ocupada || !id;
}
function moeda(centavos) { return brl.format(centavos/100); }
function disponibilidade(disponivel) { return disponivel ? "Disponível" : "Esgotado"; }

function mostrar(dados) {
  const proposta=dados.estado.pendentes.find(p=>p.id===dados.revisar);
  if (!proposta?.entrada) throw new Error("Não encontrei a revisão do arquivo.");
  const atuais=new Map(dados.estado.atual.itens.map(item=>[item.id,item]));
  const mudancas=el("mudancas");
  mudancas.replaceChildren();
  const itens=proposta.entrada.itens;
  const semMudanca=dados.linhas-itens.length;
  el("contagem").textContent=itens.length+" para publicar · "+semMudanca+" sem mudança no arquivo";
  for (const item of itens) {
    const anterior=atuais.get(item.id);
    const ficha=criar(mudancas,"article","");
    criar(ficha,"h3",item.nome+" · "+item.id);
    if (!anterior) {
      criar(ficha,"p","Novo produto · "+moeda(item.centavos)+" por "+item.unidade.toLowerCase());
      criar(ficha,"p",disponibilidade(item.disponivel));
      continue;
    }
    if (anterior.nome!==item.nome) criar(ficha,"p","Nome · "+anterior.nome+" → "+item.nome);
    if (anterior.unidade!==item.unidade) criar(ficha,"p","Unidade · "+anterior.unidade+" → "+item.unidade);
    if (anterior.centavos!==item.centavos) {
      criar(ficha,"p","Preço · "+moeda(anterior.centavos)+" → "+moeda(item.centavos));
    }
    if (anterior.disponivel!==item.disponivel) {
      criar(ficha,"p",disponibilidade(anterior.disponivel)+" → "+disponibilidade(item.disponivel));
    }
  }
  id=dados.revisar;
  el("revisao").hidden=false;
  mensagem("Confira este lote. A loja continua com o cardápio atual.");
}

el("importar").onsubmit=async evento=>{
  evento.preventDefault();
  if (ocupada || id) return;
  const arquivo=el("csv").files[0];
  if (!arquivo) return;
  ocupada=true;
  travar();
  try {
    const r=await fetch("/planilha/revisar",{method:"POST",headers:{"Content-Type":"text/csv"},body:arquivo});
    const dados=await r.json();
    if (!r.ok) return mensagem(dados.erro || "Não consegui ler a planilha.",true);
    mostrar(dados);
  } catch {
    mensagem("Não consegui abrir a revisão. Confira a conexão e tente novamente.",true);
  } finally {
    ocupada=false;
    travar();
  }
};

async function decidir(acao) {
  if (ocupada || !id) return;
  ocupada=true;
  travar();
  try {
    const r=await fetch("/acao",{method:"POST",headers:{"Content-Type":"application/json"},
      body:JSON.stringify({acao,id})});
    const dados=await r.json();
    if (!r.ok) return mensagem(dados.erro || "Confira a versão atual da loja.",true);
    el("revisao").hidden=true;
    id="";
    el("csv").value="";
    mensagem(acao==="aprovar" ? "Cardápio publicado na loja de teste." : "Revisão descartada.");
  } catch {
    mensagem("Não consegui verificar a decisão. Confira as aprovações da loja.",true);
  } finally {
    ocupada=false;
    travar();
  }
}
el("aprovar").onclick=()=>decidir("aprovar");
el("recusar").onclick=()=>decidir("recusar");
