"use strict";

const el=id=>document.getElementById(id);
const brl=new Intl.NumberFormat("pt-BR",{style:"currency",currency:"BRL"});
const campos={codigo:"Código do produto",nome:"Nome",unidade:"Unidade de venda",
  preco:"Preço",disponivel:"Disponibilidade"};
let ocupada=false, id="", fonte;

function mensagem(texto,erro=false) {
  el("mensagem").textContent=texto;
  el("mensagem").classList.toggle("erro",erro);
}
function focar(id) {
  const alvo=el(id);
  if(typeof alvo.focus==="function") alvo.focus();
}
function criar(pai,tag,texto) {
  const item=document.createElement(tag);
  item.textContent=texto;
  pai.append(item);
  return item;
}
function travar() {
  el("csv").disabled=el("colado").disabled=el("conferir").disabled=ocupada || Boolean(id);
  el("validar-mapeamento").disabled=ocupada || Boolean(id);
  for(const controle of el("campos-mapeamento").querySelectorAll("select")) {
    controle.disabled=ocupada || Boolean(id);
  }
  el("aprovar").disabled=el("recusar").disabled=ocupada || !id;
}
function moeda(centavos) { return brl.format(centavos/100); }
function quando(data) {
  return new Date(data).toLocaleString("pt-BR",{timeZone:"America/Sao_Paulo",
    weekday:"short",day:"2-digit",month:"short",hour:"2-digit",minute:"2-digit"});
}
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
  // Aprovar também cria ou encerra lembretes: mostre cada um antes.
  for (const fato of proposta.fatos) {
    const ficha=criar(mudancas,"article","");
    criar(ficha,"h3","Lembrete de reposição · "+(atuais.get(fato.produto)?.nome ?? fato.produto));
    const lembrete=proposta.agenda.find(a=>a.id===fato.produto);
    if (fato.tipo==="voltou") criar(ficha,"p","Encerrar o lembrete");
    else criar(ficha,"p","Criar lembrete de compra"+(lembrete ? " · "+quando(lembrete.data) : ""));
  }
  id=dados.revisar;
  el("mapear").hidden=true;
  el("revisao").hidden=false;
  mensagem("Confira este lote. A loja continua com o cardápio atual.");
  focar("revisao-titulo");
}

async function lerRota(rota,colunas) {
  const headers={"Content-Type":"text/csv"};
  if(colunas) headers["X-Colunas"]=JSON.stringify(colunas);
  const r=await fetch(rota,{method:"POST",headers,body:fonte});
  const dados=await r.json();
  if(!r.ok) throw new Error(dados.erro || "Não consegui ler a planilha.");
  return dados;
}

function mapear({colunas,sugestoes}) {
  const lista=el("campos-mapeamento");
  lista.replaceChildren();
  for(const [campo,titulo] of Object.entries(campos)) {
    const label=criar(lista,"label",titulo);
    const seletor=criar(label,"select","");
    seletor.name=campo;
    seletor.required=true;
    criar(seletor,"option","Selecione a coluna").value="";
    colunas.forEach((nome,i)=>criar(seletor,"option",nome+" · Coluna "+(i+1)).value=String(i));
    if(Object.hasOwn(sugestoes,campo)) seletor.value=String(sugestoes[campo]);
  }
  el("mapear").hidden=false;
  mensagem("Encontrei os títulos. Confirme as colunas para ler os produtos.");
  focar("mapear-titulo");
}

el("importar").onsubmit=async evento=>{
  evento.preventDefault();
  if (ocupada || id) return;
  const texto=el("colado").value;
  fonte=el("csv").files[0] || (texto.trim() ? new Blob([texto]) : null);
  if(!fonte) return mensagem("Cole as células ou escolha um CSV.",true);
  ocupada=true;
  travar();
  try {
    const leitura=await lerRota("/planilha/colunas");
    if (Object.keys(leitura.sugestoes).length===Object.keys(campos).length) {
      mostrar(await lerRota("/planilha/revisar",leitura.sugestoes));
    } else {
      mapear(leitura);
    }
  } catch(erro) {
    mensagem(erro.message,true);
  } finally {
    ocupada=false;
    travar();
  }
};

el("mapeamento").onsubmit=async evento=>{
  evento.preventDefault();
  if(ocupada || id || !fonte) return;
  const entradas=new FormData(el("mapeamento"));
  const colunas=Object.fromEntries(Array.from(entradas,([campo,indice])=>[campo,Number(indice)]));
  if(new Set(Object.values(colunas)).size!==Object.keys(campos).length) {
    return mensagem("Selecione uma coluna diferente para cada campo.",true);
  }
  ocupada=true;
  travar();
  try {
    mostrar(await lerRota("/planilha/revisar",colunas));
  } catch(erro) {
    mensagem(erro.message,true);
  } finally {
    ocupada=false;
    travar();
  }
};

el("csv").onchange=()=>{
  if(el("csv").files.length) el("colado").value="";
  el("mapear").hidden=true;
  fonte=null;
  mensagem("");
};
el("colado").oninput=()=>{
  if(el("colado").value.trim()) el("csv").value="";
  el("mapear").hidden=true;
  fonte=null;
  mensagem("");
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
    el("colado").value="";
    fonte=null;
    mensagem(acao==="aprovar" ? "Cardápio publicado na loja de teste." : "Revisão descartada.");
  } catch {
    mensagem("Não consegui verificar a decisão. Confira as aprovações da loja.",true);
  } finally {
    ocupada=false;
    travar();
    focar("mensagem");
  }
}
el("aprovar").onclick=()=>decidir("aprovar");
el("recusar").onclick=()=>decidir("recusar");

