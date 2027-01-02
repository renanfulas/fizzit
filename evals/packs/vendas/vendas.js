"use strict";

const el = id => document.getElementById(id);
const chat = el("chat");
let dados, versao = 0, enviando = false, terminou = false;
let consultaCardapio = 0;

function criar(pai, tag, texto, classe) {
  const no = document.createElement(tag);
  if (classe) no.className = classe;
  if (texto) no.textContent = texto;
  pai.append(no);
  return no;
}
function icone(pai, nome, classe) {
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  const uso = document.createElementNS(svg.namespaceURI, "use");
  svg.setAttribute("aria-hidden", "true");
  uso.setAttribute("href", "#" + nome);
  svg.append(uso);
  if (classe) svg.setAttribute("class", classe);
  pai.append(svg);
}
function botao(pai, texto, acao, classe) {
  const b = criar(pai, "button", texto, classe);
  b.type = "button";
  b.onclick = acao;
  return b;
}
function ajustar(pai, item, mais, area="pedido") {
  const acao = mais ? "mais" : "menos";
  const b = botao(pai, "", () => {
    if (area !== "menu" && el("gaveta").open) el("gaveta").close();
    enviar({acao, alvo:item.id}, "", false, false, area);
  });
  b.dataset.itemId = item.id;
  b.dataset.acaoQuantidade = acao;
  b.onkeydown = evento => {
    if (evento.key === "Enter" && evento.repeat) evento.preventDefault();
  };
  b.setAttribute("aria-label", (mais ? "Adicionar " : "Remover ") + item.nome);
  icone(b, mais ? "mais" : "menos");
}
function cardapio() {
  el("produtos").replaceChildren();
  for (const item of dados.cardapio) {
    const bloco = criar(el("produtos"), "div", "", "produto" + (item.disponivel ? "" : " esgotado"));
    const ilustracao=["CF","SL","P","G","PQ"].includes(item.id) ? item.id : "sacola";
    icone(bloco,ilustracao,"prato " + ilustracao);
    const info = criar(bloco,"div");
    criar(info,"h3",item.nome);
    criar(info,"p",item.descricao);
    criar(info,"b",item.disponivel ? item.preco : "Indisponível");
    if (item.disponivel) ajustar(bloco,item,true,"menu");
  }
}
function mostrarCardapio(itens) {
  if (JSON.stringify(itens) === JSON.stringify(dados.cardapio)) return;
  dados.cardapio=itens;
  cardapio();
  if (enviando || terminou) travar(true);
}
async function atualizarCardapio() {
  const consulta=++consultaCardapio;
  const resposta=await fetch("/cardapio");
  if (!resposta.ok) throw new Error();
  const r=await resposta.json();
  if (consulta===consultaCardapio) mostrarCardapio(r.cardapio);
}
function fim() { chat.scrollTop = chat.scrollHeight; }
function erro(texto) { criar(chat, "article", texto); fim(); }
function mensagem(texto, audio) {
  const balao = criar(chat,"article","","eu");
  if (audio) {
    const rotulo = criar(balao,"small");
    icone(rotulo,"mic");
    rotulo.append("Áudio transcrito");
  }
  criar(balao,"p",texto);
  fim();
}
function travar(valor) {
  document.querySelectorAll("main button, input, select, #produtos button").forEach(b => b.disabled = valor);
}
function resumo(balao, r) {
  balao.classList.add("resumo");
  const caixa = criar(balao, "div", "", "espelho");
  caixa.dataset.anterior = r.itens.map(i => i.qtd + " × " + i.nome.toLowerCase()).join(", ");
  criar(caixa,"p","Retirada na Loja Norte","etiqueta");
  for (const item of r.itens) {
    const linha = criar(caixa,"div","","linhaItem");
    const nome = criar(linha,"span",item.nome);
    criar(nome,"small",item.descricao);
    if (r.fim) {
      criar(linha,"span","× "+item.qtd);
    } else if (!item.disponivel) {
      criar(nome,"small","Indisponível");
      const remover = botao(linha,"Remover",()=>enviar(
        {acao:"remover",alvo:item.id},"Remover "+item.nome,false,false,"pedido"));
      remover.dataset.itemId = item.id;
      remover.dataset.acaoQuantidade = "remover";
    } else {
      const qtd = criar(linha,"div","","quantidade");
      ajustar(qtd,item,false);
      criar(qtd,"span",String(item.qtd));
      ajustar(qtd,item,true);
    }
    criar(linha,"b",item.valor);
  }
  const total = criar(caixa,"div","","rodape");
  criar(total,"span",r.itens.some(i=>!i.disponivel) ? "Total da revisão" : "Total");
  criar(total,"span",r.total);
  if (r.fim) return;
  if (r.confirmar) {
    botao(caixa,"Confirmar pedido",()=>enviar({acao:"confirmar",alvo:r.confirmar},"Confirmar pedido"),"primario");
  } else if (!r.escolha && r.itens.every(i=>i.disponivel)) {
    botao(caixa,"Revisar de novo",()=>enviar({acao:"revisar"}),"primario");
  }
  const acoes = criar(caixa,"div","","acoes");
  if (el("tipoExemplo").selectedIndex === 1 && !el("amostras").hidden && !r.escolha) {
    const b=botao(acoes,"Testar mudança por áudio",()=>el("testar").click(),"continuar");
    icone(b,"mic");
  }
  botao(acoes,"Esvaziar pedido",()=>enviar({acao:"limpar"},"Esvaziar pedido"));
}
function responder(r) {
  consultaCardapio++;
  mostrarCardapio(r.cardapio);
  for (const grupo of chat.querySelectorAll(".escolha")) grupo.remove();
  for (const caixa of chat.querySelectorAll(".espelho")) {
    const anterior = caixa.parentElement;
    anterior.classList.add("antigo");
    const registro=document.createElement("details");
    criar(registro,"summary","Pedido anterior · "+caixa.querySelector(".rodape").lastChild.textContent,"etiqueta");
    criar(registro,"span",caixa.dataset.anterior);
    caixa.replaceWith(registro);
  }
  versao=r.versao;
  el("saldo").textContent = r.itens.length ? r.total : "Meu pedido";
  el("verPedido").setAttribute("aria-label", r.itens.length
    ? "Meu pedido, total " + r.total : "Meu pedido");
  const balao = criar(chat,"article","","opcoes");
  criar(balao,"p",r.mensagem);
  if (r.escolha) {
    criar(balao,"p",r.escolha.pergunta,"pergunta");
    const grupo = criar(balao,"div","","acoes escolha");
    botao(grupo,r.escolha.rotulo,()=>enviar({acao:"escolher",alvo:r.escolha.chave},r.escolha.rotulo));
    botao(grupo,"Agora não",()=>enviar({acao:"voltar"},"Agora não"));
  }
  if (r.itens.length && r.fim!=="humano") resumo(balao,r);
  if (r.fim) {
    terminou=true;
    document.body.classList.add("terminou");
    el("escrever").hidden = el("status").hidden = el("amostras").hidden = true;
    balao.classList.add("confirmado");
    if (r.pedido) {
      const status=criar(balao,"p","Pedido "+r.pedido+" · Aguardando a loja");
      status.setAttribute("role","status");
      acompanhar(r.pedido,status);
    }
    criar(balao,"a","Começar outro pedido","primario").href="/";
  }
  fim();
}
function acompanhar(numero, status) {
  const rotulos={
    aguardando:"Aguardando a loja",
    aceito:"Aceito pela loja na simulação",
    recusado:"Recusado pela loja",
    expirado:"Prazo de resposta encerrado"
  };
  async function consultar() {
    try {
      const r=await fetch("/meu-pedido",{headers:{"X-Sessao":dados.sessao}});
      if (r.status===403 || r.status===404) {
        status.textContent="Pedido "+numero+" · Acompanhamento encerrado";
        return;
      }
      if (!r.ok) throw new Error();
      const pedido=await r.json();
      const legenda="Pedido "+numero+" · "+rotulos[pedido.estado];
      if (status.textContent!==legenda) status.textContent=legenda;
      if (pedido.estado!=="aguardando") return;
    } catch {
      status.textContent="Pedido "+numero+" · Aguardando conexão para atualizar";
    }
    setTimeout(consultar,2500);
  }
  consultar();
}
function restaurarFocoAjuste(campos, area) {
  if (!["mais", "menos", "remover"].includes(campos.acao)) return;
  const painel = area === "menu" ? el("produtos") : chat;
  const atual = Array.from(painel.querySelectorAll("button")).find(botao =>
    botao.dataset.itemId === campos.alvo &&
    botao.dataset.acaoQuantidade === campos.acao);
  if (atual) {
    atual.focus();
  } else if (area === "menu" && el("gaveta").open) {
    el("fecharMenu").focus();
  } else if (area === "menu") {
    el("abrirMenu").focus();
  } else {
    el("frase").focus();
  }
}
async function recuperarPedido() {
  try {
    const r=await fetch("/meu-pedido",{headers:{"X-Sessao":dados.sessao}});
    if (!r.ok) return false;
    const pedido=await r.json();
    terminou=true;
    const balao=criar(chat,"article","Seu pedido já entrou na fila. Não faça outro.","opcoes");
    const status=criar(balao,"p","Pedido "+pedido.numero);
    status.setAttribute("role","status");
    acompanhar(pedido.numero,status);
    fim();
    return true;
  } catch {
    return false;
  }
}
async function enviar(campos, legenda="", audio=false, exemplo=false, areaFoco=null) {
  if (enviando || terminou) return;
  enviando=true;
  travar(true);
  if (audio) mensagem(legenda,true);
  const espera=criar(chat,"article",campos.acao==="falar" ? "Conferindo seu pedido…" : "Um instante…","espera");
  fim();
  try {
    const resposta = await fetch("/turno",{method:"POST",
      headers:{"Content-Type":"application/json","X-Sessao":dados.sessao},
      body:JSON.stringify({...campos,versao,evento:crypto.randomUUID().replaceAll("-","")})});
    const r=await resposta.json();
    espera.remove();
    if (!resposta.ok) return erro(r.erro || "Não consegui conferir a mensagem.");
    if (legenda && !audio) mensagem(legenda,false);
    if (campos.acao==="falar" && !audio) el("frase").value="";
    if (exemplo && dados.sons.length===2 && r.itens.length) {
      el("tipoExemplo").selectedIndex=1-el("tipoExemplo").selectedIndex;
      el("tipoExemplo").onchange();
    }
    responder(r);
  } catch {
    espera.remove();
    // A confirmação pode ter chegado: olhe a fila antes de mandar recomeçar.
    if (campos.acao!=="confirmar" || !await recuperarPedido())
      erro(campos.acao==="confirmar"
        ? "Perdi a conexão. O pedido pode ter entrado: confira a fila da loja antes de fazer outro."
        : "Perdi a conexão com o teste local. Recomece em Novo pedido.");
  } finally {
    enviando=false;
    travar(terminou);
    if (areaFoco) restaurarFocoAjuste(campos, areaFoco);
  }
}
async function iniciar() {
  travar(true);
  const r = await fetch("/iniciar",{method:"POST",headers:{"Content-Type":"application/json"},body:"{}"});
  dados=await r.json();
  if (!r.ok) return erro(dados.erro || "Teste indisponível.");
  cardapio();
  el("abrirMenu").onclick=async()=>{
    el("gaveta").append(el("menu"));
    el("gaveta").showModal();
    try {
      await atualizarCardapio();
    } catch {
      erro("Não consegui atualizar o cardápio. Confira a conexão.");
    }
  };
  window.addEventListener("focus",()=>atualizarCardapio().catch(()=>{}));
  el("fecharMenu").onclick=()=>el("gaveta").close();
  el("gaveta").onclose=()=>el("lateral").append(el("menu"));
  el("verPedido").onclick=()=>enviar({acao:"ver"},"Conferir meu pedido");
  el("escrever").onsubmit=e=>{
    e.preventDefault();
    const texto=el("frase").value.trim();
    if (texto) enviar({acao:"falar",texto},texto);
  };
  if (!dados.livre) el("ola").textContent="Escolha pelo cardápio ou diga o nome e a quantidade de um item.";
  else if (!dados.voz) el("ola").textContent="Escreva o que vai querer. Se mudar de ideia, é só me falar.";
  configurarVoz(dados,(texto,amostra)=>enviar({acao:"falar",texto},texto,true,amostra),erro,true);
  travar(false);
}
iniciar().catch(()=>erro("Não consegui abrir o atendimento. Confira o servidor local."));
