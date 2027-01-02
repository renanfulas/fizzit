"use strict";
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const vm = require("node:vm");

const fonte = fs.readFileSync(path.join(__dirname, "app.js"), "utf8");
const html = fs.readFileSync(path.join(__dirname, "index.html"), "utf8");
const estilos = fs.readFileSync(path.join(__dirname, "estilos.css"), "utf8");

function resposta(dados, ok = true, status = 200) {
  return {ok, status, json: async () => dados};
}

function estado() {
  return {
    atual: {versao: "1", itens: []},
    pendentes: [], historico: [], agenda: [], gerente: true, voz: false, livre: false,
    semana: {financeiro: null, por_dia: [1, 2, 3, 4, 5, 6, 7], unidades: 0, itens: []},
  };
}

async function abrir(respostaAcao) {
  const elementos = new Map();
  let expirarAviso;
  const documento = {
    activeElement: null,
    getElementById(id) {
      if (!elementos.has(id)) {
        elementos.set(id, {
          id, value: "", hidden: false, open: false, innerHTML: "", textContent: "",
          filhos: [], dataset: {}, disabled: false, classList: {toggle() {}},
          append(filho) { this.filhos.push(filho); },
          replaceChildren() { this.filhos = []; },
          setAttribute() {}, removeAttribute() {},
          eventos: {},
          addEventListener(nome, callback) { this.eventos[nome] = callback; },
          showModal() { this.open = true; },
          close() { this.open = false; },
          focus() { documento.activeElement = this; },
        });
      }
      return elementos.get(id);
    },
    createElement() { return this.getElementById("novo-" + elementos.size); },
    querySelectorAll() { return []; },
    body: {addEventListener() {}},
  };
  const atual = estado();
  const tela = {
    document: documento,
    window: {scrollTo() {}},
    Revisao: {preco: () => "R$ 0,00"},
    configurarVoz() {},
    clearTimeout() {},
    setTimeout: callback => { expirarAviso = callback; return 1; },
    async fetch(url) {
      if (url === "/estado") return resposta(atual);
      if (url === "/acao") return respostaAcao;
      throw new Error("Rota inesperada: " + url);
    },
  };
  await vm.runInNewContext(fonte, tela);
  await new Promise(resolve => setImmediate(resolve));
  return {documento, tela, expirarAviso: () => expirarAviso?.()};
}

test("depois de confirmar ou descartar, foca a mensagem do resultado", async () => {
  const {documento, tela} = await abrir(resposta({
    estado: estado(),
    recibo: {aprovado: true, origem: "texto"},
  }));
  documento.getElementById("dialogo").open = true;

  await tela.enviar({acao: "aprovar", id: "r1"});

  assert.equal(documento.activeElement, documento.getElementById("aviso"));
  assert.equal(documento.activeElement.textContent, "Decisão registrada na simulação.");
});

test("quando a proposta venceu, fecha a revisão e foca a mensagem de conflito", async () => {
  const conflito = resposta({erro: "A proposta ficou desatualizada."}, false, 409);
  const {documento, tela} = await abrir(conflito);
  documento.getElementById("dialogo").open = true;

  await tela.enviar({acao: "aprovar", id: "r1"});

  assert.equal(documento.getElementById("dialogo").open, false);
  assert.equal(documento.activeElement, documento.getElementById("aviso"));
  assert.equal(documento.activeElement.textContent, "A proposta ficou desatualizada.");
});

test("o aviso de resultado é focável e exibe um contorno visível", () => {
  assert.match(html, /id="aviso" role="status" tabindex="-1"/);
  const regra = estilos.match(/#aviso:focus\s*\{([^}]*)\}/);
  assert.ok(regra);
  assert.match(regra[1], /outline:\s*3px solid #fff/);
  assert.match(regra[1], /outline-offset:\s*3px/);
});

test("revisões longas rolam dentro do diálogo na altura disponível", () => {
  const regra = estilos.match(/(?:^|\n)dialog\{([^}]*)\}/);
  assert.ok(regra);
  assert.match(regra[1], /max-height:\s*calc\(100vh - 32px\)/);
  assert.match(regra[1], /overflow-y:[ \t]*auto/);
  assert.match(regra[1], /overscroll-behavior:\s*contain/);
  assert.match(estilos, /@supports \(height:100dvh\)\{dialog\{max-height:calc\(100dvh - 32px\)\}\}/);
});


test("o aviso fica visível enquanto está focado e some ao sair", async () => {
  const {documento, tela, expirarAviso} = await abrir(resposta({}));
  tela.avisar("Decisão registrada.", true);

  const aviso = documento.getElementById("aviso");
  assert.equal(documento.activeElement, aviso);
  expirarAviso();
  assert.equal(aviso.hidden, false);

  aviso.eventos.blur();
  assert.equal(aviso.hidden, true);
});

test("o aviso sem foco some ao terminar o prazo", async () => {
  const {documento, tela, expirarAviso} = await abrir(resposta({}));
  tela.avisar("Estado atualizado.");

  const aviso = documento.getElementById("aviso");
  assert.equal(aviso.hidden, false);
  expirarAviso();
  assert.equal(aviso.hidden, true);
});
