"use strict";

const campo = id => document.getElementById(id);
const chat = campo("historico");
let aguardando = false;

function adicionar(pai, tag, texto, classe) {
  const no = document.createElement(tag);
  if (classe) no.className = classe;
  if (texto) no.textContent = texto;
  pai.append(no);
  return no;
}

function fim() {
  chat.scrollTop = chat.scrollHeight;
}

function minhaMensagem(texto, audio) {
  const balao = adicionar(chat, "article", null, "eu");
  if (audio) {
    const tag = adicionar(balao, "small", "Áudio transcrito");
    tag.prepend(campo("gravar").querySelector("svg").cloneNode(true));
  }
  adicionar(balao, "p", texto);
  fim();
}

function responder({corpo, opcoes}) {
  const balao = adicionar(chat, "article");
  const blocos = corpo.split("\n\n");
  if (opcoes && blocos.length > 1) {
    balao.className = "revisao";
    adicionar(balao, "h2", blocos.shift());
  }
  for (const trecho of blocos) {
    const paragrafo = adicionar(balao, "p");
    const linhas = trecho.split("\n");
    if (linhas.length > 1) adicionar(paragrafo, "b", linhas.shift());
    paragrafo.append(document.createTextNode(linhas.join("\n")));
  }
  if (opcoes) {
    const grupo = adicionar(balao, "div", null, "opcoes");
    for (const opcao of opcoes) {
      const botao = adicionar(grupo, "button", opcao.rotulo);
      botao.onclick = () => enviar({origem:"botao", opcao:opcao.id}, opcao.rotulo);
    }
  }
  fim();
}

function erro(corpo) {
  responder({corpo});
}

function travar(valor) {
  document.querySelectorAll("#escrever button, #frase, #amostras button, select, .opcoes button")
    .forEach(b => b.disabled = valor);
}

async function enviar(entrada, legenda = entrada.texto) {
  if (aguardando) return;
  aguardando = true;
  travar(true);
  const anteriores = chat.querySelectorAll(".opcoes");
  const id = crypto.randomUUID().replaceAll("-", "");
  const audio = entrada.origem === "audio";
  if (audio) minhaMensagem(legenda, true);
  const pendente = adicionar(chat, "article", audio ? "Conferindo com o cardápio…" : "Um instante…", "espera");
  fim();
  try {
    const r = await fetch("/conversa", {
      method:"POST", headers:{"Content-Type":"application/json"},
      body:JSON.stringify({...entrada, evento:id})
    });
    const dados = await r.json();
    pendente.remove();
    if (!r.ok) return erro(dados.erro || "Não consegui ler a mensagem.");
    anteriores.forEach(grupo => grupo.remove());
    if (entrada.origem === "texto") campo("frase").value = "";
    if (!audio) minhaMensagem(legenda, false);
    responder(dados);
    if (entrada.opcao && !dados.opcoes) {
      const atual = await (await fetch("/conversa/atual")).json();
      if (atual.menu) responder(atual.menu);
      await carregarPausas();
    }
  } catch {
    pendente.remove();
    erro("Perdi a conexão. Confira a loja antes de tentar de novo.");
  } finally {
    aguardando = false;
    travar(false);
  }
}

async function iniciar() {
  travar(true);
  const estado = await (await fetch("/conversa/atual")).json();
  if (!estado.gerente) {
    campo("boasVindas").hidden = true;
    campo("escrever").hidden = true;
    campo("acaoVoz").textContent = "Perfil de consulta";
    return erro("O ensaio de conversa está disponível apenas para a gerência.");
  }
  if (!estado.voz) {
    campo("inicio").textContent = "Escreva a mudança e confira antes de confirmar.";
    document.querySelector(".nota").textContent = "Use dados fictícios.";
  }
  campo("pedidos-loja").hidden = !estado.pedidos;
  configurarVoz(estado, texto => enviar({origem:"audio", texto}), erro);
  if (estado.menu) responder(estado.menu);
  await carregarPausas();
  campo("escrever").onsubmit = e => {
    e.preventDefault();
    const texto = campo("frase").value.trim();
    if (texto) enviar({origem:"texto", texto});
  };
  travar(false);
}
iniciar().catch(() => erro("Não consegui abrir esta sessão. Confira o servidor local."));
