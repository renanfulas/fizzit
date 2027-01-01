"use strict";

const assert = require("node:assert/strict");
const {randomUUID} = require("node:crypto");
const fs = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const vm = require("node:vm");

const fonte = fs.readFileSync(path.join(__dirname, "pedidos.js"), "utf8");

function elemento(tag) {
  return {
    tag, dataset: {}, filhos: [], disabled: false,
    append(filho) { this.filhos.push(filho); },
    replaceChildren() { this.filhos = []; },
  };
}

function descendentes(no) {
  return no.filhos.flatMap(filho => [filho, ...descendentes(filho)]);
}

function fila(estado) {
  const itens = [{nome: "Café coado", qtd: 2}];
  return {
    pedidos: [{numero: "P-001", estado, versao: estado === "aguardando" ? 1 : 2,
      centavos: 1000, itens}],
    semana: {
      inicio: "2026-12-28", fim: "2027-01-03", solicitados: 1,
      aguardando: Number(estado === "aguardando"), aceitos: Number(estado === "aceito"),
      recusados: Number(estado === "recusado"), expirados: Number(estado === "expirado"),
      aceitos_centavos: estado === "aceito" ? 1000 : 0,
      itens_aceitos: estado === "aceito" ? itens : [],
    },
  };
}

// Executa o script da página inteira. Cada resposta vem do roteiro, sem servidor nem rede.
async function abrir(...respostas) {
  const ids = {fila: elemento("div"), semana: elemento("div"),
    atualizar: elemento("button"), mensagem: elemento("p")};
  const botoes = () => descendentes(ids.fila).filter(no => no.tag === "button");
  const chamadas = [];
  const eventos = {};
  const roteiro = [fila("aguardando"), ...respostas];
  await vm.runInNewContext(fonte, {
    crypto: {randomUUID},
    document: {
      getElementById: id => ids[id],
      createElement: elemento,
      querySelectorAll: seletor => seletor.split(",").flatMap(parte => {
        if (parte.trim() === "#fila button") return botoes();
        if (parte.trim() === "#atualizar") return [ids.atualizar];
        throw new Error("Seletor inesperado: " + parte);
      }),
    },
    window: {addEventListener: (tipo, acao) => { eventos[tipo] = acao; }},
    async fetch(url, opcoes = {}) {
      chamadas.push({rota: (opcoes.method ?? "GET") + " " + url,
        corpo: opcoes.body && JSON.parse(opcoes.body)});
      const resposta = roteiro.shift();
      if (resposta instanceof Error) throw resposta;
      return {ok: true, json: async () => resposta};
    },
  });
  assert.deepEqual(botoes().map(b => b.textContent), ["Aceitar", "Recusar"]);
  return {
    ...ids, botoes, eventos, chamadas,
    estado: () => descendentes(ids.fila).find(no => no.dataset.estado).dataset.estado,
    rotas: () => chamadas.map(c => c.rota),
  };
}

const ler = "GET /pedidos/estado";
const decidir = "POST /pedidos/decisao";

function conferirAcoes(tela, bloqueadas) {
  assert.deepEqual(tela.botoes().map(b => [b.textContent, b.disabled]),
    [["Aceitar", bloqueadas], ["Recusar", bloqueadas]]);
  assert.equal(tela.atualizar.disabled, false);
}

for (const [botao, estado] of [["Aceitar", "aceito"], ["Recusar", "recusado"]]) {
  test(botao + " com resposta perdida: atualizar mostra a decisão sem repeti-la", async () => {
    const tela = await abrir(new Error("resposta perdida"), fila(estado));
    const tentativa = tela.botoes().find(b => b.textContent === botao).onclick();
    assert.ok(tela.botoes().every(b => b.disabled));
    await tela.eventos.focus();
    await tentativa;

    assert.deepEqual(tela.rotas(), [ler, decidir]);
    const {evento, ...decisao} = tela.chamadas[1].corpo;
    assert.match(evento, /^[a-f0-9]{32}$/);
    assert.deepEqual(decisao, {aceitar: botao === "Aceitar", pedido: "P-001", versao: 1});
    assert.match(tela.mensagem.textContent, /atualize a fila/i);
    conferirAcoes(tela, true);
    await tela.atualizar.onclick();
    assert.deepEqual(tela.rotas(), [ler, decidir, ler]);
    assert.equal(tela.estado(), estado);
    assert.equal(tela.botoes().length, 0);
    assert.equal(tela.mensagem.textContent, "");
  });
}

test("sem registro da decisão, a releitura mantém o pedido aguardando", async () => {
  const tela = await abrir(new Error("sem conexão"), fila("aguardando"));
  await tela.botoes()[0].onclick();
  conferirAcoes(tela, true);
  await tela.atualizar.onclick();
  assert.deepEqual(tela.rotas(), [ler, decidir, ler]);
  assert.equal(tela.estado(), "aguardando");
  conferirAcoes(tela, false);
});

test("sem decisão anterior, falha ao atualizar bloqueia as ações até a próxima leitura válida", async () => {
  const tela = await abrir(new Error("sem leitura"), fila("aguardando"));
  conferirAcoes(tela, false);
  await tela.atualizar.onclick();
  conferirAcoes(tela, true);
  await tela.eventos.focus();
  assert.deepEqual(tela.rotas(), [ler, ler, ler]);
  conferirAcoes(tela, false);
});

test("se a primeira atualização falha, a próxima pode revelar um pedido expirado", async () => {
  const tela = await abrir(new Error("sem resposta"), new Error("sem leitura"), fila("expirado"));
  await tela.botoes()[0].onclick();
  conferirAcoes(tela, true);
  await tela.atualizar.onclick();
  assert.ok(tela.mensagem.textContent);
  conferirAcoes(tela, true);
  await tela.atualizar.onclick();
  assert.deepEqual(tela.rotas(), [ler, decidir, ler, ler]);
  assert.equal(tela.estado(), "expirado");
  assert.equal(tela.botoes().length, 0);
});

test("se a leitura após o aceite falha, voltar à aba só consulta a fila", async () => {
  const tela = await abrir({pedido: fila("aceito").pedidos[0], repetido: false},
    new Error("leitura interrompida"), fila("aceito"));
  await tela.botoes()[0].onclick();
  assert.deepEqual(tela.rotas(), [ler, decidir, ler]);
  conferirAcoes(tela, true);
  assert.ok(tela.mensagem.textContent);
  await tela.eventos.focus();
  assert.deepEqual(tela.rotas(), [ler, decidir, ler, ler]);
  assert.equal(tela.estado(), "aceito");
  assert.equal(tela.botoes().length, 0);
});
