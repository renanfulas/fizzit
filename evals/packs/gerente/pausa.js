"use strict";

const textosDaPausa = {
  pausar: {titulo:"Agora pause em cada aplicativo", fazer:"Já pausei", feito:"Pausado, marcado por você"},
  reativar: {titulo:"Agora reative em cada aplicativo", fazer:"Já reativei", feito:"Reativado, marcado por você"}
};

async function copiarBusca(texto, aviso) {
  try {
    await navigator.clipboard.writeText(texto);
    aviso.textContent = "“" + texto + "” copiado. Cole na busca do aplicativo.";
  } catch {
    aviso.textContent = "Busque por “" + texto + "” no aplicativo.";
  }
}

async function marcarPausa(lista, app, feito, aviso) {
  try {
    const r = await fetch("/pausas", {
      method:"POST", headers:{"Content-Type":"application/json"},
      body:JSON.stringify({lista, app, feito})
    });
    const dados = await r.json();
    if (r.ok) return mostrarPausas(dados);
    aviso.textContent = dados.erro || "Não consegui marcar. Tente de novo.";
  } catch {
    aviso.textContent = "Não consegui marcar. Tente de novo.";
  }
}

function cartaoDePausa(lista) {
  const textos = textosDaPausa[lista.acao];
  const cartao = document.createElement("article");
  cartao.className = "pausas";
  cartao.dataset.lista = lista.id;
  adicionar(cartao, "h2", textos.titulo);
  const nomes = adicionar(cartao, "ul");
  for (const nome of lista.itens) adicionar(nomes, "li", nome);
  const aviso = document.createElement("p");
  aviso.className = "aviso";
  aviso.setAttribute("role", "status");
  aviso.textContent = "Ao abrir, copio “" + lista.busca + "” para você colar na busca.";
  for (const app of lista.apps) {
    const linha = adicionar(cartao, "div", null, app.feito ? "app feito" : "app");
    adicionar(linha, "b", app.feito ? app.nome + " · " + textos.feito : app.nome);
    const link = adicionar(linha, "a", "Abrir " + app.nome);
    link.href = app.link;
    link.target = "_blank";
    link.rel = "noopener noreferrer";
    link.onclick = () => { copiarBusca(lista.busca, aviso); };
    const botao = adicionar(linha, "button", app.feito ? "Desfazer" : textos.fazer);
    botao.setAttribute("aria-label", botao.textContent + " · " + app.nome);
    botao.onclick = () => marcarPausa(lista.id, app.id, !app.feito, aviso);
  }
  cartao.append(aviso);
  return cartao;
}

function mostrarPausas({listas, faltam}) {
  const ids = new Set(listas.map(l => l.id));
  let novo = null;
  for (const antigo of chat.querySelectorAll(".pausas")) {
    if (!ids.has(antigo.dataset.lista)) antigo.remove();
  }
  for (const lista of listas) {
    const cartao = cartaoDePausa(lista);
    const atual = chat.querySelector('[data-lista="' + lista.id + '"]');
    if (atual) atual.replaceWith(cartao);
    else { chat.append(cartao); novo = cartao; }
  }
  const faixa = campo("faltam");
  faixa.hidden = !faltam;
  faixa.textContent = faltam === 1 ? "Falta 1 aplicativo. Ver lista" : "Faltam " + faltam + " marcações nos aplicativos. Ver lista";
  faixa.onclick = () => {
    const aberta = listas.find(l => l.apps.some(a => !a.feito));
    if (aberta) chat.querySelector('[data-lista="' + aberta.id + '"]').scrollIntoView({block:"center"});
  };
  if (novo) novo.scrollIntoView({block:"end"});
}

async function carregarPausas() {
  const r = await fetch("/pausas");
  if (r.ok) mostrarPausas(await r.json());
}
