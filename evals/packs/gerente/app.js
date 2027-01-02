"use strict";
const el = id => document.getElementById(id);
const svg = id => '<svg aria-hidden="true"><use href="#' + id + '"/></svg>';
const seguro = valor => String(valor).replaceAll("&","&amp;").replaceAll("<","&lt;")
  .replaceAll(">","&gt;").replaceAll('"',"&quot;");
const moeda = Revisao.preco;
const titulo = {inicio:"O que mudou na loja?", central:"Aprovações", estoque:"Estoque e validade", semana:"Resumo da semana"};
const fontes = {texto:"Texto",audio:"Áudio",agenda:"Reposição",compra:"Compra simulada",planilha:"Planilha"};
const frases = [el("frase").value,"Cadastrar bolo de limão por dezesseis reais.","Acabou o café coado."];
const imagens = {G:"🎂",P:"🍰",CF:"☕",SL:"🍊",PQ:"🥖"};
const quando = a => new Date(a.data).toLocaleString("pt-BR",{timeZone:"America/Sao_Paulo",
  weekday:"short",day:"2-digit",month:"short",hour:"2-digit",minute:"2-digit"});
const motivo = a => a.motivo === "comprar" ? "Comprar" : "Conferir entrega";
let estado, timer, editando = "", origem = "texto", ocupada = false;
let aba = "inicio";
function avisar(texto, focar = false) {
  if (el("dialogo").open) { el("falha").textContent = texto; return; }
  clearTimeout(timer);
  el("aviso").hidden = false;
  el("aviso").textContent = texto;
  if (focar) el("aviso").focus();
  timer = setTimeout(() => {
    if (document.activeElement !== el("aviso")) el("aviso").hidden = true;
  }, 4000);
}
el("aviso").addEventListener("blur", () => {
  clearTimeout(timer);
  el("aviso").hidden = true;
});
function foto(item) {
  return '<span class="miniatura" aria-hidden="true">' +
    (imagens[item.id] || (item.nome.toLowerCase().includes("limão") ? "🍋" : "🍽️")) + '</span>';
}
function mostrar(nome) {
  el("aviso").hidden = true;
  aba = nome;
  for (const k of Object.keys(titulo)) el(k).hidden = k !== nome;
  document.querySelectorAll("nav button").forEach(b =>
    b.setAttribute("aria-current", b.dataset.aba === aba ? "page" : "false"));
  el("titulo").textContent = titulo[nome];
  window.scrollTo(0,0);
}
function catalogo() {
  const itens = estado.atual.itens;
  el("cardapio").innerHTML = `<div class="entre"><h2>Cardápio atual</h2><small>Versão ${estado.atual.versao}</small></div>
    ${itens.map(i => `<div class="linha">${foto(i)}<div class="cresce"><b>${seguro(i.nome)}</b>
    <small>${i.disponivel ? seguro(i.unidade) : '<em>Esgotado</em>'}</small></div>
    <strong>${moeda(i.centavos)}</strong></div>`).join("")}
    <p class="nota">Os preços só mudam após sua confirmação.</p>`;
}
function agenda() {
  el("lembretes").innerHTML = `<h2>${svg("sino")} Lembretes de reposição</h2>` +
    (estado.agenda.length ? estado.agenda.map(a => {
      const comprar = a.motivo === "comprar";
      return `<div class="bloco"><b>${motivo(a)} · ${seguro(a.nome)}</b>
        <p>${quando(a)}</p>${estado.gerente ? `<div class="grupo" data-falta="${a.falta}">
          ${comprar ? '<button class="leve" data-passo="comprou">Comprei</button>' : ''}
          <button class="leve" data-passo="voltou">Recebi</button>
          <button data-passo="${comprar ? 'adiou_compra':'adiou_entrega'}">Lembrar amanhã</button>
          <button data-passo="encerrou">Encerrar</button></div>` : ""}</div>`;
    }).join("") : "<p>Sem pendências. Faltas geram um aviso na segunda às 8h. Para o café, o aviso é imediato.</p>");
}
function linhas(p) {
  return Revisao.abrir({formato:1, atual:estado.atual, entrada:p.entrada}).pendentes();
}
function nome(p) {
  if (p.antiga) return "A loja mudou desde esta revisão";
  if (p.compra) return p.compra.compra + " latas · " + moeda(p.compra.total);
  const nomes = linhas(p).map(l => l.novo.nome);
  if (!nomes.length) nomes.push(estado.atual.itens.find(i=>i.id===p.fatos[0].produto).nome);
  return seguro(nomes.join(", "));
}
function central() {
  el("contador").textContent = estado.pendentes.length || "";
  el("central").innerHTML = `<article class="painel"><h2>Para decidir</h2>` +
    (estado.pendentes.map(p => `<div class="linha"><div class="cresce"><b>${nome(p)}</b>
      <small>${fontes[p.origem]} · Versão ${p.base}</small></div>
      <button data-abrir="${p.id}" class="leve">Revisar ${svg("seta")}</button></div>`).join("") ||
      '<p>Nenhuma decisão pendente. Revise uma mudança na tela inicial ou simule uma compra.</p>') +
    '</article><article class="painel"><h2>Decisões recentes</h2>' +
    (estado.historico.map(h => `<div class="linha"><div class="cresce"><b>${seguro(h.nome)}</b>
     <small>${fontes[h.origem]} · Versão ${h.base}</small></div><span class="selo">${h.aprovado?"Aprovada":"Recusada"}</span></div>`).join("") ||
     '<p>As decisões desta sessão aparecem aqui.</p>') + '</article>';
}
function detalhe(p) {
  if (p.antiga) return '<p>A versão mudou. Descarte esta proposta e revise os valores atuais.</p>';
  if (p.compra) {
    const c = p.compra;
    return `<p>Refrigerante em lata · Fornecedor fictício</p><div class="linha">
      <b>${c.compra/12} caixas de 12</b><strong>${moeda(c.total)}</strong></div>
      <p>${c.compra} latas a R$ 3,20 cada. Chegada em 3 dias. Cenário de ${c.cenario.ritmo} vendas por dia e ${c.cenario.caminho} unidades a caminho.</p>
      <p class="nota">Simulação. Aprovar registra a decisão nesta sessão. Nenhum pedido ou pagamento é enviado.</p>`;
  }
  const produtos = linhas(p).map(({hoje,novo}) => {
    const campos = [];
    if (!hoje) campos.push("Novo item · " + seguro(novo.unidade) + " · " + moeda(novo.centavos) +
      " · " + (novo.disponivel ? "Disponível" : "Esgotado"));
    else {
      if (hoje.nome !== novo.nome) campos.push(seguro(hoje.nome) + " → " + seguro(novo.nome));
      if (hoje.unidade !== novo.unidade) campos.push(seguro(hoje.unidade) + " → " + seguro(novo.unidade));
      if (hoje.centavos !== novo.centavos) campos.push(moeda(hoje.centavos) + " → " + moeda(novo.centavos));
      if (hoje.disponivel !== novo.disponivel) campos.push(novo.disponivel ? "Esgotado → Disponível":"Disponível → Esgotado");
    }
    return `<div class="linha">${foto(novo)}<div><b>${seguro(novo.nome)}</b><p>${campos.join(" · ")}</p></div></div>`;
  }).join("");
  const passos = p.fatos.map(f => {
    const item = estado.atual.itens.find(i=>i.id===f.produto);
    const rotulo = {comprou:"Compra registrada · continua esgotado",encerrou:"Encerrar lembrete · continua esgotado",
      voltou:"Encerrar lembrete",adiou_compra:"Mudar data da compra",adiou_entrega:"Mudar data da conferência",esgotou:"Lembrar de comprar"}[f.tipo];
    const a = p.agenda.find(a=>a.id===f.produto);
    return `<div class="nota"><b>${rotulo} · ${seguro(item.nome)}</b>
      ${a ? '<p>'+motivo(a)+' · '+quando(a)+'</p>' : ''}</div>`;
  }).join("");
  return produtos + passos;
}
function abrir(id,transcricao) {
  el("aviso").hidden = true;
  const p = estado.pendentes.find(p=>p.id===id);
  if (!p) return avisar("A proposta já foi encerrada.");
  el("falha").textContent = "";
  el("revisao").innerHTML = `<div class="entre"><p class="kicker">Loja Norte · Versão ${p.base}</p>
    <button id="fechar" aria-label="Fechar">×</button></div>
    <h2 id="cabecalho">${p.antiga ? "Revisão desatualizada" : "Confira antes de aprovar"}</h2>
    ${transcricao ? '<p class="transcricao">“'+seguro(transcricao)+'”</p>' : ''}
    ${detalhe(p)}
    ${p.antiga?"":'<button class="principal" id="aprovar">'+svg("ok")+' Confirmar na simulação</button>'}
    <div class="grupo"><button id="recusar">Descartar</button>
    ${!p.antiga && ["texto","audio"].includes(p.origem) ? '<button id="corrigir">Corrigir</button>' : ''}
    <button id="depois">Decidir depois</button></div>`;
  el("dialogo").showModal();
  el("fechar").onclick = el("depois").onclick = () => el("dialogo").close();
  el("recusar").onclick = () => enviar({acao:"recusar",id});
  if (el("aprovar")) el("aprovar").onclick = () => enviar({acao:"aprovar",id});
  if (el("corrigir")) el("corrigir").onclick = () => {
    const texto = linhas(p).map(({hoje,novo}) => {
      if (!hoje) return "Cadastrar "+novo.nome+" por "+moeda(novo.centavos).replaceAll(".","");
      if (hoje.disponivel!==novo.disponivel) return (novo.disponivel?"Voltou ":"Acabou ")+novo.nome;
      return novo.nome+" custa "+moeda(novo.centavos).replaceAll(".","");
    }).join(". ");
    el("dialogo").close();
    mostrar("inicio");
    preencher(texto,"texto",id);
  };
}
function preencher(texto,via="texto",id="") {
  el("esclarecer").hidden=true;
  editando = id;
  origem = via;
  el("frase").value = texto;
  el("legenda").textContent = via==="audio" ? "Confira a transcrição" : id ? "Corrija a proposta pendente" : "Ou escreva aqui";
  if(via==="texto") el("frase").focus();
}

function cenario() {
  return {ritmo:el("ritmo").valueAsNumber,caminho:el("caminho").valueAsNumber,
    cobertura:el("cobertura").checked};
}
function projecao(c) {
  const obter = c.compra === null ? "Conferir o saldo" : c.compra ?
    "Sugerir " + c.compra/12 + " caixas" : "Adiar a compra";
  el("projecao").innerHTML = `<p class="kicker">Risco estimado a custo</p><h2 class="valor">${moeda(c.custo)}</h2>
    ${c.lotes.map(l=>`<div class="linha"><div class="cresce"><b>Lote ${l.codigo} · ${l.livres} livres</b>
    <small>${l.dias} dias até vencer</small></div><strong>${l.sobra} em risco</strong></div>`).join("")}
    ${c.sobra_caminho ? "<p>Também podem sobrar "+c.sobra_caminho+" das unidades a caminho.</p>" : ""}
    <div class="nota"><b>${obter}</b><p>${c.compra===null?"Registros parciais. Confirme uma contagem antes de comprar.":
      c.compra ? c.compra+" unidades · "+moeda(c.total) : c.sem_caixa?"Negocie uma caixa menor.":
      c.custo?"Priorize o lote que vence primeiro. Teste um combo antes de repor.":"Saldo suficiente para este cenário."}</p></div>
    ${c.antes ? '<p>Podem faltar '+c.antes+' unidades antes da entrega.</p>' : ''}
    ${estado.comprado ? '<p>Já aprovou uma compra simulada de '+estado.comprado+' unidades nesta sessão.</p>' :
      c.compra ? '<button id="pedir" class="principal">Revisar compra '+svg("seta")+'</button>' : ''}
    <p>Caixas de 12 · R$ 3,20 por lata · Entrega em 3 dias · Revisão em 30 dias · 1 dia de segurança. Projeção com vendas constantes.</p>`;
  if (el("pedir")) el("pedir").onclick = () => enviar({acao:"compra",cenario:c.cenario});
}
function semana() {
  const s=estado.semana, f=s.financeiro;
  const parados = s.itens.filter(i => !i.qtd && i.dias === 7).map(i=>i.nome);
  const ausentes = s.itens.filter(i => !i.dias).map(i=>i.nome);
  const leituras = [];
  if (parados.length) leituras.push("Disponível sem vendas · " + parados.join(", ") + ". Reveja a oferta.");
  if (ausentes.length) leituras.push("Sem estoque · " + ausentes.join(", ") + ". As vendas não revelam a procura.");
  if (!leituras.length) leituras.push("Nenhum item ficou parado ou esgotado durante os sete dias.");
  const rotina = estado.agenda.map(a=>motivo(a)+" · "+a.nome+" · "+quando(a));
  if (estado.gerente) rotina.push("Decisões pendentes · " + estado.pendentes.length);
  if (estado.comprado) rotina.push("Compra simulada · "+estado.comprado+" latas");
  const dias=["Seg","Ter","Qua","Qui","Sex","Sáb","Dom"];
  el("semana").innerHTML = `<article class="painel">
    <p class="kicker">7 a 13 de dezembro · Loja Norte</p>
    <h2 class="valor">${f?moeda(f.atual):s.unidades+" unidades"}</h2>
    <p>${f ? "Vendas registradas · "+moeda(f.anterior)+" na semana anterior." : "Vendas registradas no período."}</p>
    <div class="grafico">${s.por_dia.map((q,i)=>`<div><b>${q}</b><svg viewBox="0 0 20 100" preserveAspectRatio="none"><rect x="0" y="${100-95*q/Math.max(...s.por_dia)}" rx="4" width="20" height="100"/></svg><small>${dias[i]}</small></div>`).join("")}</div>
    <h3>${s.unidades} unidades vendidas</h3><p>Semana fechada. Apenas vendas do exemplo, sem dados de balcão.</p>
    <button id="relatorio" class="principal">Baixar resumo da semana</button></article>
    <article class="painel"><h2>Giro dos produtos</h2>
    ${s.itens.map(i=>`<div class="linha"><div class="cresce"><b>${seguro(i.nome)}</b><small>${i.dias?i.dias+" dias em oferta":"Esgotado a semana toda"}</small></div>
    <strong>${i.dias ? i.qtd+" un." : "—"}</strong></div>`).join("")}
    <div class="nota"><b>O que vale conferir</b><p>${seguro(leituras.join(" "))}</p></div>
    ${rotina.length ? '<div class="nota"><b>Hoje · 18 de dezembro</b>'+rotina.map(i=>'<p>'+seguro(i)+'</p>').join("")+'</div>' : ''}</article>`;
  el("relatorio").onclick = () => {
    const texto = ["Loja Norte · 7 a 13 de dezembro de 2026 · Simulação", "Somente vendas registradas, sem balcão.",
      f ? moeda(f.atual)+" nesta semana · "+moeda(f.anterior)+" na anterior" : "",
      s.unidades+" unidades", ...s.itens.map(i=>i.nome+" · "+i.qtd+" vendas em unidades · "+i.dias+" dias em oferta"),
      ...leituras, ...(rotina.length ? ["Hoje · 18 de dezembro",...rotina] : [])].join("\n");
    const a=document.createElement("a");
    a.href=URL.createObjectURL(new Blob([texto],{type:"text/plain;charset=utf-8"}));
    a.download="semana-loja-norte.txt";
    a.click();
    setTimeout(()=>URL.revokeObjectURL(a.href),1000);
  };
}
function pintar() {
  catalogo(); agenda(); central(); semana();
}
function esclarecer(d, pedido, status) {
  el("aviso").hidden=true;
  const caixa = el("esclarecer");
  caixa.replaceChildren();
  caixa.hidden = false;
  const pergunta = document.createElement("b");
  pergunta.textContent = d.erro;
  caixa.append(pergunta);
  const grupo = document.createElement("div");
  grupo.className = "grupo";
  caixa.append(grupo);
  const botao = (label,acao) => {
    const b=document.createElement("button");
    b.textContent=label;
    b.type="button";
    b.onclick=acao;
    grupo.append(b);
  };
  const ajustar=texto=>{
    preencher(texto,"texto",pedido.id);
    el("frase").blur();
    enviar({...pedido,origem:"texto",texto});
  };
  const mensagem=pedido.texto.trim().split(/\s+/).join(" ");
  const indice=mensagem.toLowerCase().indexOf(d.trecho?.toLowerCase());
  if (status===503) {
    botao("Usar modo simples",()=>enviar({...pedido,simples:true}));
  } else if (d.opcoes?.length && d.trecho && indice>=0) {
    for (const nome of d.opcoes) {
      botao(nome,()=>ajustar(mensagem.slice(0,indice)+nome+mensagem.slice(indice+d.trecho.length)));
    }
  } else if (d.preco) {
    const campo=document.createElement("input");
    campo.setAttribute("aria-label","Preço final em reais");
    campo.inputMode="decimal";
    campo.placeholder="Ex. 12,50";
    campo.maxLength=7;
    grupo.append(campo);
    const responder=()=>{
      const preco=campo.value.trim().replace(".",",");
      if (!/^\d{1,4}(,\d{1,2})?$/.test(preco) || !/[1-9]/.test(preco)) {
        pergunta.textContent="Digite o preço em reais, como 12,50.";
        campo.focus();
        return;
      }
      ajustar(mensagem.replace(/[.!]+$/,"")+". Preço final de "+preco+".");
    };
    campo.onkeydown=e=>{if(e.key==="Enter"){e.preventDefault();responder();}};
    botao("Conferir",responder);
    if(estado.voz) {
      const dica=document.createElement("p");
      dica.textContent="Se preferir, toque no microfone e diga só o preço.";
      caixa.append(dica);
    }
  } else {
    botao("Editar mensagem",()=>el("frase").focus());
  }
  caixa.scrollIntoView({block:"nearest"});
}
async function enviar(pedido) {
  if (ocupada) return;
  ocupada=true;
  const leitura=pedido.acao==="revisar";
  const controles=Array.from(document.querySelectorAll("#comando button, #frase, nav button")).filter(b=>!b.disabled);
  if (leitura) {
    el("esclarecer").hidden=true;
    el("processo").hidden=false;
    el("comando").setAttribute("aria-busy","true");
    controles.forEach(b=>b.disabled=true);
  }
  try {
    const r=await fetch("/acao",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(pedido)});
    const d=await r.json();
    if (!r.ok) {
      if (leitura && [422,503].includes(r.status)) return esclarecer(d,pedido,r.status);
      if(r.status===409) {
        estado=await (await fetch("/estado")).json();
        pintar();
        if(el("dialogo").open && pedido.id) {
          el("dialogo").close();
          mostrar("central");
        }
      }
      return avisar(d.erro||"Tente novamente.", r.status===409 && Boolean(pedido.id));
    }
    estado=d.estado;
    pintar();
    if (d.projecao) projecao(d.projecao);
    if (d.revisar) {
      editando="";
      abrir(d.revisar, pedido.origem === "audio" ? pedido.texto : "");
    }
    if (d.recibo) {
      el("dialogo").close();
      if (editando===pedido.id) editando="";
      if (d.recibo.origem==="compra" && aba==="estoque") el("projecao").textContent="Calcule novamente para comparar cenários.";
      avisar(d.recibo.aprovado ? "Decisão registrada na simulação." : "Proposta descartada. Nada mudou.", true);
    }
  } catch { avisar("Sem resposta. Recarregue para conferir o estado antes de repetir."); }
  finally {
    if (leitura) {
      el("processo").hidden=true;
      el("comando").removeAttribute("aria-busy");
      controles.forEach(b=>b.disabled=false);
    }
    ocupada=false;
  }
}
async function iniciar() {
  estado=await (await fetch("/estado")).json();
  if (estado.gerente) {
    if (estado.livre) {
      const selo=document.createElement("p");
      selo.id="livre";
      selo.textContent="IA neste computador · Você confere antes de mudar";
      el("comando").append(selo);
      frases[0]="Ó, o cafezinho agora vai sair por sete e cinquenta. E o suco de laranja já era, acabou tudo.";
      frases[1]="Ah, coloca aí no cardápio também um bolo de limão por dezesseis reais, por favor.";
      el("frase").value=frases[0];
      const duvida=document.createElement("button");
      duvida.type="button";
      duvida.textContent="Torta sem tamanho";
      duvida.dataset.frase=String(frases.push("Põe a torta por quinze reais, por gentileza.")-1);
      el("comando").querySelector(".exemplos").append(duvida);
    }
    configurarVoz(estado,async (transcricao,exemplo)=>{
      const complementar = !exemplo && !el("esclarecer").hidden &&
        el("esclarecer").querySelector("input");
      const texto = complementar ?
        el("frase").value.trim().replace(/[.!]+$/,"")+". Preço final de "+transcricao : transcricao;
      if (texto.length>360) return avisar("A fala ficou longa. Encurte a mensagem antes de revisar.");
      preencher(texto,"audio");
      await enviar({acao:"revisar",texto,origem:"audio",id:editando});
    },avisar);
    el("revisar").onsubmit = e => {
      e.preventDefault();
      if(!el("esclarecer").hidden && el("esclarecer").querySelector("input")?.value) {
        el("esclarecer").querySelector("button").click();
        return;
      }
      enviar({acao:"revisar",origem,texto:el("frase").value,id:editando});
    };
    el("frase").oninput = () => {origem="texto";el("esclarecer").hidden=true;};
    el("simular").onsubmit=e=>{e.preventDefault();enviar({acao:"projetar",cenario:cenario()});};
    el("simular").oninput=()=>{
      el("media").value=el("ritmo").value;
      el("projecao").textContent="Calcule de novo para conferir o cenário ajustado.";
    };
  } else {
    el("comando").hidden=true;
    document.querySelectorAll('[data-aba="central"],[data-aba="estoque"]').forEach(b=>b.hidden=true);
    titulo.inicio="Consulta da equipe";
  }
  document.body.addEventListener("click",e=>{
    const b=e.target.closest("button");
    if (!b) return;
    const {aba:destino,frase,passo,abrir:id}=b.dataset;
    if(destino) {
      mostrar(destino);
      if(destino==="estoque" && el("simular").reportValidity()) enviar({acao:"projetar",cenario:cenario()});
    }
    if(frase!==undefined) preencher(frases[Number(frase)]);
    if(passo) enviar({acao:"agenda",passo,falta:b.closest("[data-falta]").dataset.falta});
    if(id) abrir(id);
  });
  pintar();
  mostrar("inicio");
}
iniciar().catch(()=>avisar("Não foi possível abrir o ensaio local. Confira o servidor."));
