"use strict";

const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const vm = require("node:vm");

const fonte = fs.readFileSync(path.join(__dirname, "vendas.js"), "utf8");

function elemento(tag) {
  return {
    tag, filhos: [], dataset: {}, classList: {add() {}},
    append(filho) { this.filhos.push(filho); },
    replaceChildren() { this.filhos = []; },
    querySelectorAll() { return []; },
    setAttribute() {},
  };
}

function linhas(no) {
  return no.className === "linhaItem" ? [no] : no.filhos.flatMap(linhas);
}

for (const fim of ["", "confirmado"]) {
  test("resumo do pedido " + (fim || "aberto") + " mostra a unidade de cada item da revisão", async () => {
    const itens = [
      {id: "CF", nome: "Café coado", descricao: "Xícara de 150 ml", valor: "R$ 5,00"},
      {id: "PQ", nome: "Pão de queijo", descricao: "Pacote com 6", valor: "R$ 6,50"},
      {id: "BL", nome: "Bolo de limão", descricao: "Fatia", valor: "R$ 16,00"},
    ].map(item => ({...item, qtd: 1, disponivel: true}));
    // A loja já mudou a unidade do café, mas o pedido ainda usa a revisão anterior.
    const cardapio = itens.map(({id, nome, descricao, valor, disponivel}) =>
      ({id, nome, descricao, preco: valor, disponivel}));
    cardapio[0].descricao = "Copo";
    const chat = elemento("main");
    const tela = {
      document: {
        body: elemento("body"),
        getElementById: id => id === "chat" ? chat : elemento("div"),
        createElement: elemento,
        createElementNS: (_, tag) => elemento(tag),
        querySelectorAll: () => [],
      },
      window: {addEventListener() {}},
      configurarVoz() {},
      fetch: async () => Response.json({cardapio}),
    };
    await vm.runInNewContext(fonte, tela);
    tela.responder({itens, cardapio, fim, total: "R$ 27,50", confirmar: fim ? "" : "revisao"});

    const nomes = linhas(chat).map(linha => linha.filhos[0]);
    assert.deepEqual(nomes.map(no => [no.textContent, ...no.filhos.map(f => f.textContent)]), [
      ["Café coado", "Xícara de 150 ml"],
      ["Pão de queijo", "Pacote com 6"],
      ["Bolo de limão", "Fatia"],
    ]);
  });
}


function buscarElementos(no, seletor) {
  const achados = [];
  for (const filho of no.filhos) {
    if (typeof filho !== "object") continue;
    const corresponde = seletor === "button" ? filho.tagName === "BUTTON" :
      seletor.startsWith(".") && filho.className.split(/\s+/).includes(seletor.slice(1));
    if (corresponde) achados.push(filho);
    achados.push(...buscarElementos(filho, seletor));
  }
  return achados;
}

function elementoDeInteracao(tag, documento) {
  const no = {
    tagName: String(tag).toUpperCase(), namespaceURI: "http://www.w3.org/2000/svg",
    filhos: [], dataset: {}, className: "", textContent: "", hidden: false,
    disabled: false, open: false, selectedIndex: 0,
    classList: {add(nome) {
      const classes = new Set(no.className.split(/\s+/).filter(Boolean));
      classes.add(nome);
      no.className = [...classes].join(" ");
    }},
    append(filho) {
      const parte = typeof filho === "string" ?
        {tagName: "#TEXT", textContent: filho, filhos: [], parentElement: no} : filho;
      parte.parentElement = no;
      no.filhos.push(parte);
    },
    replaceChildren() { no.filhos = []; },
    querySelectorAll(seletor) { return buscarElementos(no, seletor); },
    querySelector(seletor) { return buscarElementos(no, seletor)[0] || null; },
    setAttribute(nome, valor) { no[nome] = valor; },
    focus() { if (!no.disabled) documento.activeElement = no; },
    remove() {
      if (no.parentElement) no.parentElement.filhos = no.parentElement.filhos.filter(f => f !== no);
    },
    replaceWith(outro) {
      if (!no.parentElement) return;
      const pai = no.parentElement, indice = pai.filhos.indexOf(no);
      outro.parentElement = pai;
      pai.filhos.splice(indice, 1, outro);
      no.parentElement = null;
    },
  };
  Object.defineProperty(no, "lastChild", {get: () => no.filhos[no.filhos.length - 1] || null});
  return no;
}

async function abrirCompraParaTeste(respostaTurno, opcoes = {}) {
  const documento = {
    activeElement: null, elementos: new Map(),
    getElementById(id) {
      if (!this.elementos.has(id)) {
        const tag = id === "frase" ? "input" :
          ["verPedido", "abrirMenu", "fecharMenu"].includes(id) ? "button" : "div";
        this.elementos.set(id, elementoDeInteracao(tag, this));
      }
      const no = this.elementos.get(id);
      no.id = id;
      if (id === "amostras") no.hidden = true;
      return no;
    },
    createElement(tag) { return elementoDeInteracao(tag, this); },
    createElementNS(_, tag) { return elementoDeInteracao(tag, this); },
    querySelectorAll(seletor) {
      if (seletor !== "main button, input, select, #produtos button") return [];
      const controles = new Set();
      const visitar = no => {
        if (["BUTTON", "INPUT", "SELECT"].includes(no.tagName)) controles.add(no);
        for (const filho of no.filhos) {
          if (filho && typeof filho === "object") visitar(filho);
        }
      };
      for (const no of this.elementos.values()) visitar(no);
      return [...controles];
    },
    querySelector() { return elementoDeInteracao("div", this); },
    body: elementoDeInteracao("body", null),
  };
  const cardapio = opcoes.cardapio ?? [
    {id: "CF", nome: "Café coado", descricao: "Xícara", preco: "R$ 5,00", disponivel: true},
  ];
  const itensIniciais = opcoes.itens ?? [
    {id: "CF", nome: "Café coado", descricao: "Xícara", qtd: 1, disponivel: true, valor: "R$ 5,00"},
  ];
  const estado = {cardapio, sessao: "sessao-ficticia", sons: [], livre: false, voz: false, pedidos: false};
  const retorno = dados => ({ok: true, json: async () => dados});
  const tela = {
    document: documento, window: {addEventListener() {}},
    crypto: {randomUUID: () => "evento-ficticio"},
    configurarVoz() {},
    async fetch(rota) {
      if (rota === "/iniciar") return retorno(estado);
      if (rota === "/turno") {
        if (opcoes.falharTurno) throw new Error("falha fictícia");
        return retorno(respostaTurno);
      }
      throw new Error("Rota inesperada no teste: " + rota);
    },
  };
  documento.getElementById("frase");
  await vm.runInNewContext(fonte, tela);
  await new Promise(resolve => setImmediate(resolve));
  const chat = documento.getElementById("chat");
  tela.responder({
    itens: itensIniciais,
    cardapio, fim: "", total: "R$ 5,00", confirmar: "", escolha: null,
    versao: 1, mensagem: "Pedido atualizado.",
  });
  return {documento, chat, tela};
}

test("ao ajustar a quantidade, mantém o foco no mesmo item entre controles iguais", async () => {
  const cardapio = [
    {id: "CF", nome: "Café coado", descricao: "Xícara", preco: "R$ 5,00", disponivel: true},
    {id: "SL", nome: "Suco de laranja", descricao: "Copo", preco: "R$ 7,00", disponivel: true},
  ];
  const itens = [
    {id: "CF", nome: "Café coado", descricao: "Xícara", qtd: 1, disponivel: true, valor: "R$ 5,00"},
    {id: "SL", nome: "Suco de laranja", descricao: "Copo", qtd: 1, disponivel: true, valor: "R$ 7,00"},
  ];
  const atualizada = {
    itens: [
      {id: "CF", nome: "Café coado", descricao: "Xícara", qtd: 1, disponivel: true, valor: "R$ 5,00"},
      {id: "SL", nome: "Suco de laranja", descricao: "Copo", qtd: 2, disponivel: true, valor: "R$ 14,00"},
    ],
    cardapio, fim: "", total: "R$ 19,00", confirmar: "", escolha: null,
    versao: 2, mensagem: "Quantidade atualizada.",
  };
  const {documento, chat} = await abrirCompraParaTeste(atualizada, {cardapio, itens});
  const anterior = chat.querySelectorAll("button").find(botao =>
    botao.dataset.itemId === "SL" && botao.dataset.acaoQuantidade === "mais");
  assert.ok(anterior);
  documento.activeElement = anterior;
  await anterior.onclick();
  await new Promise(resolve => setImmediate(resolve));
  assert.notEqual(documento.activeElement, anterior);
  assert.equal(documento.activeElement.dataset.itemId, "SL");
  assert.equal(documento.activeElement.dataset.acaoQuantidade, "mais");
});

test("quando o ajuste remove o item, devolve o foco ao campo de mensagem", async () => {
  const cardapio = [{id: "CF", nome: "Café coado", descricao: "Xícara", preco: "R$ 5,00", disponivel: true}];
  const atualizada = {itens: [], cardapio, fim: "", total: "", confirmar: "", escolha: null,
    versao: 2, mensagem: "O pedido ficou vazio."};
  const {documento, chat} = await abrirCompraParaTeste(atualizada);
  const anterior = chat.querySelectorAll("button").find(botao =>
    botao.dataset.itemId === "CF" && botao.dataset.acaoQuantidade === "menos");
  assert.ok(anterior);
  documento.activeElement = anterior;
  await anterior.onclick();
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(documento.activeElement.id, "frase");
});


test("botão do pedido mantém nome acessível quando mostra o total", async () => {
  const {documento, tela} = await abrirCompraParaTeste({});
  const botao = documento.getElementById("verPedido");

  assert.equal(documento.getElementById("saldo").textContent, "R$ 5,00");
  assert.equal(botao["aria-label"], "Meu pedido, total R$ 5,00");

  tela.responder({
    itens: [], cardapio: [], fim: "", total: "", confirmar: "", escolha: null,
    versao: 2, mensagem: "Pedido vazio.",
  });

  assert.equal(documento.getElementById("saldo").textContent, "Meu pedido");
  assert.equal(botao["aria-label"], "Meu pedido");
});


test("Enter pressionado repetidamente não ativa novos ajustes", async () => {
  const {chat} = await abrirCompraParaTeste({});
  const botao = chat.querySelectorAll("button").find(item =>
    item.dataset.itemId === "CF" && item.dataset.acaoQuantidade === "mais");
  assert.ok(botao);
  let prevenido = false;
  botao.onkeydown({
    key: "Enter",
    repeat: true,
    preventDefault() { prevenido = true; },
  });
  assert.equal(prevenido, true);
});

test("ajustar pelo cardápio mantém o foco no menu aberto", async () => {
  const cardapio = [
    {id: "CF", nome: "Café coado", descricao: "Xícara", preco: "R$ 5,00", disponivel: true},
  ];
  const atualizada = {
    itens: [{id: "CF", nome: "Café coado", descricao: "Xícara", qtd: 2, disponivel: true, valor: "R$ 10,00"}],
    cardapio, fim: "", total: "R$ 10,00", confirmar: "", escolha: null,
    versao: 2, mensagem: "Quantidade atualizada.",
  };
  const {documento} = await abrirCompraParaTeste(atualizada, {cardapio});
  const gaveta = documento.getElementById("gaveta");
  gaveta.open = true;
  const botao = documento.getElementById("produtos").querySelectorAll("button").find(item =>
    item.dataset.itemId === "CF" && item.dataset.acaoQuantidade === "mais");
  assert.ok(botao);
  documento.activeElement = botao;
  await botao.onclick();
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(gaveta.open, true);
  assert.equal(documento.activeElement.dataset.itemId, "CF");
  assert.equal(documento.activeElement.dataset.acaoQuantidade, "mais");
});

test("ao remover item indisponível, o foco volta ao campo de mensagem", async () => {
  const cardapio = [
    {id: "CF", nome: "Café coado", descricao: "Xícara", preco: "R$ 5,00", disponivel: false},
  ];
  const itens = [
    {id: "CF", nome: "Café coado", descricao: "Xícara", qtd: 1, disponivel: false, valor: "R$ 5,00"},
  ];
  const atualizado = {
    itens: [], cardapio, fim: "", total: "", confirmar: "", escolha: null,
    versao: 2, mensagem: "Item removido.",
  };
  const {documento, chat} = await abrirCompraParaTeste(atualizado, {cardapio, itens});
  const remover = chat.querySelectorAll("button").find(item =>
    item.dataset.itemId === "CF" && item.dataset.acaoQuantidade === "remover");
  assert.ok(remover);
  documento.activeElement = remover;
  await remover.onclick();
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(documento.activeElement.id, "frase");
});

test("ao perder conexão durante ajuste, o foco volta ao controle ativo", async () => {
  const {documento, chat} = await abrirCompraParaTeste({}, {falharTurno: true});
  const botao = chat.querySelectorAll("button").find(item =>
    item.dataset.itemId === "CF" && item.dataset.acaoQuantidade === "mais");
  assert.ok(botao);
  documento.activeElement = botao;
  await botao.onclick();
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(documento.activeElement, botao);
});
