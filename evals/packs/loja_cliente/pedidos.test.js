"use strict";

const assert = require("node:assert/strict");
const {randomUUID} = require("node:crypto");
const fs = require("node:fs");
const path = require("node:path");
const registrarTeste = require("node:test");
const vm = require("node:vm");

const fonte = fs.readFileSync(path.join(__dirname, "pedidos.js"), "utf8");

function test(nome, acao) {
  registrarTeste(nome, {timeout: 5_000}, acao);
}

function elemento(tag) {
  return {
    tag, dataset: {}, filhos: [], disabled: false, chamadasDeFoco: 0,
    append(filho) { this.filhos.push(filho); },
    replaceChildren() { this.filhos = []; },
    focus() { this.chamadasDeFoco += 1; },
  };
}

function descendentes(no) {
  return no.filhos.flatMap(filho => [filho, ...descendentes(filho)]);
}

function fila(estado, versao = estado === "aguardando" ? 1 : 2) {
  const itens = [{nome: "Café coado", qtd: 2}];
  return {
    pedidos: [{numero: "P-001", estado, versao,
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

function corpoParado(status = 200) {
  return {corpoParado: true, status};
}

// Executa o script da página inteira. Cada resposta vem do roteiro, sem servidor nem rede.
async function abrir(...respostas) {
  const ids = {fila: elemento("div"), semana: elemento("div"),
    atualizar: elemento("button"), mensagem: elemento("p")};
  const botoes = () => descendentes(ids.fila).filter(no => no.tag === "button");
  const chamadas = [];
  const eventos = {};
  const temporizadores = new Map();
  let proximoTemporizador = 0;
  const roteiro = [fila("aguardando"), ...respostas];
  await vm.runInNewContext(fonte, {
    crypto: {randomUUID},
    AbortController,
    setTimeout(acao, milissegundos) {
      const id = ++proximoTemporizador;
      temporizadores.set(id, {acao, milissegundos});
      return id;
    },
    clearTimeout(id) { temporizadores.delete(id); },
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
        corpo: opcoes.body && JSON.parse(opcoes.body), sinal: opcoes.signal});
      const resposta = roteiro.shift();
      if (resposta instanceof Error) throw resposta;
      if (resposta?.corpoParado) {
        return {
          ok: resposta.status >= 200 && resposta.status < 300,
          status: resposta.status,
          json() {
            return new Promise((_, rejeitar) => {
              const cancelar = () => rejeitar(new Error("leitura interrompida"));
              if (opcoes.signal?.aborted) cancelar();
              else opcoes.signal?.addEventListener("abort", cancelar, {once: true});
            });
          },
        };
      }
      if (resposta?.pendente) {
        return new Promise((_, rejeitar) => {
          const cancelar = () => rejeitar(new Error("requisição interrompida"));
          if (opcoes.signal?.aborted) cancelar();
          else opcoes.signal?.addEventListener("abort", cancelar, {once: true});
        });
      }
      return resposta instanceof Response ? resposta : Response.json(resposta);
    },
  });
  await new Promise(resolve => setImmediate(resolve));
  assert.deepEqual(botoes().map(b => b.textContent), ["Aceitar", "Recusar"]);
  return {
    ...ids, botoes, eventos, chamadas,
    temporizadores: () => [...temporizadores.values()],
    async expirar() {
      const entrada = temporizadores.entries().next().value;
      assert.ok(entrada, "a requisição precisa ter um tempo-limite ativo");
      const [id, temporizador] = entrada;
      temporizadores.delete(id);
      temporizador.acao();
      await Promise.resolve();
    },
    estado: () => descendentes(ids.fila).find(no => no.dataset.estado).dataset.estado,
    rotas: () => chamadas.map(c => c.rota),
  };
}

const ler = "GET /pedidos/estado";
const decidir = "POST /pedidos/decisao";

function conferirBotoes(tela, bloqueados) {
  assert.deepEqual(tela.botoes().map(b => [b.textContent, b.disabled]),
    [["Aceitar", bloqueados], ["Recusar", bloqueados]]);
}

function conferirAcoes(tela, bloqueadas) {
  conferirBotoes(tela, bloqueadas);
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
    assert.equal(tela.mensagem.chamadasDeFoco, 1);
    conferirAcoes(tela, true);
    await tela.atualizar.onclick();
    assert.deepEqual(tela.rotas(), [ler, decidir, ler]);
    assert.equal(tela.estado(), estado);
    assert.equal(tela.botoes().length, 0);
    assert.equal(tela.mensagem.textContent, "");
    assert.equal(tela.mensagem.chamadasDeFoco, 1);
  });
}

test("ao receber 409, a fila mostra a recusa e só envia outra decisão por novo clique", async () => {
  const erro = "Há um item indisponível. Confira o estoque ou recuse o pedido.";
  const recusado = fila("recusado", 5);
  const tela = await abrir(Response.json({erro}, {status: 409}), fila("aguardando", 4),
    {pedido: recusado.pedidos[0], repetido: false}, recusado);

  await tela.botoes()[0].onclick();
  assert.deepEqual(tela.rotas(), [ler, decidir, ler]);
  assert.equal(tela.mensagem.textContent, erro);
  assert.equal(tela.estado(), "aguardando");
  assert.equal(tela.mensagem.chamadasDeFoco, 1);
  conferirAcoes(tela, false);

  await tela.botoes()[1].onclick();
  assert.deepEqual(tela.rotas(), [ler, decidir, ler, decidir, ler]);
  const primeira = tela.chamadas[1].corpo;
  const segunda = tela.chamadas[3].corpo;
  assert.deepEqual([primeira.aceitar, primeira.versao], [true, 1]);
  assert.deepEqual([segunda.pedido, segunda.aceitar, segunda.versao], ["P-001", false, 4]);
  assert.match(segunda.evento, /^[a-f0-9]{32}$/);
  assert.notEqual(segunda.evento, primeira.evento);
  assert.equal(tela.mensagem.textContent, "Decisão registrada.");
  assert.equal(tela.estado(), "recusado");
  assert.equal(tela.botoes().length, 0);
  assert.equal(tela.mensagem.chamadasDeFoco, 2);
});

test("erro 500 na decisão não confirma o aceite nem repete o envio", async () => {
  const erro = "Falha ao registrar a decisão.";
  const tela = await abrir(Response.json({erro}, {status: 500}), fila("aguardando"));
  await tela.botoes()[0].onclick();
  assert.deepEqual(tela.rotas(), [ler, decidir, ler]);
  assert.match(tela.mensagem.textContent, /não consegui confirmar se a decisão foi registrada/i);
  assert.notEqual(tela.mensagem.textContent, erro);
  assert.doesNotMatch(tela.mensagem.textContent, /recusou a decisão/i);
  assert.equal(tela.estado(), "aguardando");
  conferirAcoes(tela, false);
});

test("corpo ilegível de 500 mantém a decisão incerta, sem chamar de recusa", async () => {
  const tela = await abrir(new Response("resposta ilegível", {status: 500}), fila("aguardando"));
  await tela.botoes()[0].onclick();

  assert.deepEqual(tela.rotas(), [ler, decidir, ler]);
  assert.match(tela.mensagem.textContent, /não consegui confirmar se a decisão foi registrada/i);
  assert.doesNotMatch(tela.mensagem.textContent, /recusou a decisão/i);
  assert.equal(tela.estado(), "aguardando");
  assert.equal(tela.mensagem.chamadasDeFoco, 1);
  conferirAcoes(tela, false);
});

test("consulta com status 500 não substitui a fila mesmo se o corpo parecer válido", async () => {
  const tela = await abrir(Response.json(fila("aceito"), {status: 500}), fila("expirado"));
  await tela.atualizar.onclick();
  assert.equal(tela.estado(), "aguardando");
  conferirAcoes(tela, true);
  await tela.atualizar.onclick();
  assert.deepEqual(tela.rotas(), [ler, ler, ler]);
  assert.equal(tela.estado(), "expirado");
  assert.equal(tela.botoes().length, 0);
});

test("corpo ilegível na leitura bloqueia ações até a próxima resposta válida", async () => {
  const tela = await abrir(new Response("resposta ilegível", {status: 200}), fila("aceito"));
  await tela.atualizar.onclick();

  assert.deepEqual(tela.rotas(), [ler, ler]);
  assert.match(tela.mensagem.textContent, /não consegui atualizar a fila/i);
  assert.equal(tela.estado(), "aguardando");
  conferirAcoes(tela, true);

  await tela.atualizar.onclick();
  assert.equal(tela.estado(), "aceito");
  assert.equal(tela.botoes().length, 0);
});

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
  assert.equal(tela.mensagem.chamadasDeFoco, 1);
  await tela.eventos.focus();
  assert.deepEqual(tela.rotas(), [ler, decidir, ler, ler]);
  assert.equal(tela.estado(), "aceito");
  assert.equal(tela.botoes().length, 0);
});

test("preserva a resposta HTTP 200 quando a releitura falha", async () => {
  const tela = await abrir(Response.json({pedido: fila("aceito").pedidos[0]}),
    new Error("leitura interrompida"));
  await tela.botoes()[0].onclick();

  assert.deepEqual(tela.rotas(), [ler, decidir, ler]);
  assert.match(tela.mensagem.textContent, /Decisão registrada/i);
  assert.doesNotMatch(tela.mensagem.textContent,
    /não consegui confirmar se a decisão foi registrada/i);
  assert.equal(tela.mensagem.chamadasDeFoco, 1);
  conferirAcoes(tela, true);
});

test("preserva a recusa HTTP 409 quando a releitura falha", async () => {
  const erro = "Há um item indisponível. Confira o estoque ou recuse o pedido.";
  const tela = await abrir(Response.json({erro}, {status: 409}), new Error("leitura interrompida"));
  await tela.botoes()[0].onclick();

  assert.deepEqual(tela.rotas(), [ler, decidir, ler]);
  assert.ok(tela.mensagem.textContent.includes(erro));
  assert.doesNotMatch(tela.mensagem.textContent,
    /não consegui confirmar se a decisão foi registrada/i);
  assert.equal(tela.mensagem.chamadasDeFoco, 1);
  conferirAcoes(tela, true);
});

test("tempo-limite interrompe a leitura da fila e permite atualizar de novo", async () => {
  const tela = await abrir({pendente: true}, fila("aceito"));
  const tentativa = tela.atualizar.onclick();
  assert.equal(tela.atualizar.disabled, true);
  conferirBotoes(tela, true);
  assert.equal(tela.temporizadores()[0]?.milissegundos, 10_000);
  await tela.expirar();
  await tentativa;

  assert.equal(tela.chamadas[1].sinal?.aborted, true);
  assert.match(tela.mensagem.textContent, /não consegui atualizar a fila/i);
  conferirAcoes(tela, true);
  await tela.atualizar.onclick();
  assert.equal(tela.estado(), "aceito");
  assert.equal(tela.botoes().length, 0);
  assert.equal(tela.mensagem.textContent, "");
});

test("tempo-limite na decisão mantém a incerteza até atualizar a fila", async () => {
  const tela = await abrir({pendente: true}, fila("aceito"));
  const tentativa = tela.botoes()[0].onclick();
  assert.equal(tela.atualizar.disabled, true);
  conferirBotoes(tela, true);
  assert.equal(tela.temporizadores()[0]?.milissegundos, 10_000);
  await tela.expirar();
  await tentativa;

  assert.equal(tela.chamadas[1].sinal?.aborted, true);
  assert.deepEqual(tela.rotas(), [ler, decidir]);
  assert.match(tela.mensagem.textContent, /não consegui confirmar se a decisão foi registrada/i);
  assert.equal(tela.mensagem.chamadasDeFoco, 1);
  conferirAcoes(tela, true);
  await tela.atualizar.onclick();
  assert.deepEqual(tela.rotas(), [ler, decidir, ler]);
  assert.equal(tela.estado(), "aceito");
  assert.equal(tela.botoes().length, 0);
});

test("tempo-limite no corpo da leitura mantém a fila bloqueada até consultar de novo", async () => {
  const tela = await abrir(corpoParado(), fila("aceito"));
  const tentativa = tela.atualizar.onclick();
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(tela.chamadas.length, 2);
  assert.equal(tela.atualizar.disabled, true);
  conferirBotoes(tela, true);

  await tela.expirar();
  await tentativa;

  assert.equal(tela.chamadas[1].sinal?.aborted, true);
  assert.match(tela.mensagem.textContent, /não consegui atualizar a fila/i);
  conferirAcoes(tela, true);
  await tela.atualizar.onclick();
  assert.equal(tela.estado(), "aceito");
  assert.equal(tela.botoes().length, 0);
});

test("tempo-limite no corpo HTTP 200 da decisão preserva a resposta conhecida", async () => {
  const aceito = fila("aceito");
  const tela = await abrir(corpoParado(), aceito);
  const tentativa = tela.botoes()[0].onclick();
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(tela.chamadas.length, 2);
  assert.equal(tela.atualizar.disabled, true);
  conferirBotoes(tela, true);

  await tela.expirar();
  await tentativa;

  assert.equal(tela.chamadas[1].sinal?.aborted, true);
  assert.equal(tela.chamadas.length, 3);
  assert.match(tela.mensagem.textContent, /Decisão registrada/i);
  assert.equal(tela.estado(), "aceito");
  assert.equal(tela.botoes().length, 0);
});

test("tempo-limite na releitura preserva a resposta HTTP 200", async () => {
  const tela = await abrir(Response.json({pedido: fila("aceito").pedidos[0]}),
    {pendente: true}, fila("aceito"));
  const tentativa = tela.botoes()[0].onclick();
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(tela.chamadas.length, 3);
  assert.equal(tela.temporizadores()[0]?.milissegundos, 10_000);
  await tela.expirar();
  await tentativa;

  assert.equal(tela.chamadas[2].sinal?.aborted, true);
  assert.match(tela.mensagem.textContent, /Decisão registrada/i);
  assert.equal(tela.mensagem.chamadasDeFoco, 1);
  conferirAcoes(tela, true);
  await tela.atualizar.onclick();
  assert.equal(tela.estado(), "aceito");
  assert.equal(tela.botoes().length, 0);
});

test("tempo-limite na releitura preserva a recusa HTTP 409", async () => {
  const erro = "Há um item indisponível. Confira o estoque ou recuse o pedido.";
  const tela = await abrir(Response.json({erro}, {status: 409}),
    {pendente: true}, fila("aguardando"));
  const tentativa = tela.botoes()[0].onclick();
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(tela.chamadas.length, 3);
  assert.equal(tela.temporizadores()[0]?.milissegundos, 10_000);
  await tela.expirar();
  await tentativa;

  assert.equal(tela.chamadas[2].sinal?.aborted, true);
  assert.ok(tela.mensagem.textContent.includes(erro));
  assert.equal(tela.mensagem.chamadasDeFoco, 1);
  conferirAcoes(tela, true);
  await tela.atualizar.onclick();
  assert.equal(tela.estado(), "aguardando");
  conferirAcoes(tela, false);
  assert.equal(tela.mensagem.textContent, "");
});
