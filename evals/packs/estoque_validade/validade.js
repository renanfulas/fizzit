// Ensaio local. Nenhuma operação deste arquivo compra, vende ou envia mensagens.
const Validade = (() => {
  "use strict";
  const DIA_MS = 86400000;
  const HOJE = "2026-12-21";
  const CAIXA = 12;
  const OPCAO = Object.freeze({
    diasEntrega: 3, duracao: 9, diasRevisao: 21, minimoCaixas: 2, custoCaixa: 5000
  });

  function exigir(ok, mensagem) {
    if (!ok) throw new Error(mensagem);
  }

  function inteiro(v, minimo, maximo, rotulo) {
    exigir(Number.isSafeInteger(v) && v >= minimo && v <= maximo, rotulo);
    return v;
  }

  function dia(iso) {
    exigir(typeof iso === "string" && /^\d{4}-\d{2}-\d{2}$/.test(iso), "Informe uma data válida.");
    const data = new Date(iso + "T00:00:00Z");
    exigir(!Number.isNaN(data.valueOf()) && data.toISOString().slice(0, 10) === iso,
      "Informe uma data válida.");
    return data.valueOf() / DIA_MS;
  }

  function formato(n) {
    return new Date(n * DIA_MS).toISOString().slice(0, 10);
  }

  function codigo(v, rotulo) {
    exigir(typeof v === "string" && /^[A-Za-z0-9_-]{1,24}$/.test(v), rotulo);
    return v.toUpperCase();
  }

  function centavos(v) {
    exigir(typeof v === "string", "Informe o custo por caixa em reais.");
    const partes = /^(\d{1,4})(?:[,.](\d{1,2}))?$/.exec(v.trim());
    exigir(partes, "Informe o custo por caixa em reais, como 50,00.");
    return inteiro(Number(partes[1]) * 100 + Number((partes[2] || "").padEnd(2, "0")),
      1, 999999, "O custo precisa ser maior que zero.");
  }

  function lote(cod, unidades, reservas, chegada, vence, custo) {
    return Object.freeze({codigo:cod, unidades, reservas, chegada, vence, custo, moeda:"BRL"});
  }

  const INICIAL = Object.freeze([
    lote("A", 48, 0, "2026-12-21", "2027-01-01", 15360),
    lote("B", 24, 6, "2026-12-21", "2027-01-14", 7680),
    lote("TR", 24, 0, "2026-12-25", "2027-01-20", 10000)
  ]);

  function montarEstoque({hoje=HOJE, lotes=INICIAL}={}) {
    const agora = dia(hoje);
    let revisao = 0;
    let proximo = 1;
    let saldo = [...lotes];
    const confirmadas = new Map();
    const rascunhos = new Map();
    const previsoes = new Map();

    function preparar({referencia, embalagem, custoCaixa, linhas}) {
      const ref = codigo(referencia, "Informe a referência da entrega, como NF-EXEMPLO.");
      exigir(inteiro(embalagem, 1, 100, "Informe as unidades por caixa.") === CAIXA,
        "O cadastro deste item tem 12 unidades por caixa. Confira a embalagem recebida.");
      const valor = centavos(custoCaixa);
      exigir(Array.isArray(linhas) && linhas.length >= 1 && linhas.length <= 4,
        "Informe de um a quatro lotes.");
      const usados = new Set();
      const novos = linhas.map(item => {
        const cod = codigo(item.codigo, "Informe o código de cada lote.");
        exigir(!usados.has(cod), "Há um código de lote repetido na entrega.");
        usados.add(cod);
        const caixas = inteiro(item.caixas, 1, 50, "Informe de 1 a 50 caixas em cada lote.");
        const vence = dia(item.validade);
        exigir(vence >= agora && vence <= agora + 365,
          "Confira a validade. Lotes vencidos não entram no saldo de venda.");
        return lote(cod, caixas * CAIXA, 0, hoje, item.validade, caixas * valor);
      }).sort((a,b) => a.codigo.localeCompare(b.codigo));
      const assinatura = JSON.stringify(novos);
      const anterior = confirmadas.get(ref);
      if (anterior) {
        exigir(anterior.assinatura === assinatura, "A referência já entrou com outros dados.");
        return {...anterior.resultado, repetido:true};
      }
      exigir(!saldo.some(i => usados.has(i.codigo)), "Um lote já consta no estoque desta loja.");
      const unidades = novos.reduce((s,i)=>s+i.unidades,0);
      const custo = novos.reduce((s,i)=>s+i.custo,0);
      const prevista = previsoes.get(ref);
      if (prevista) {
        exigir(prevista.unidades === unidades && prevista.custo === custo,
          "As caixas ou o custo da mercadoria divergem do pedido previsto. Confira a entrega.");
      }
      const id = proximo++;
      const resultado = Object.freeze({
        id, referencia:ref, revisao, lotes:Object.freeze(novos),
        unidades, custo, prevista:Boolean(prevista),
        validadeMenor:Boolean(prevista && novos.some(i=>i.vence<prevista.vence))
      });
      rascunhos.set(id, {assinatura, resultado});
      return resultado;
    }

    function confirmar(id) {
      const rascunho = rascunhos.get(id);
      exigir(rascunho, "Confira a revisão da entrega antes de confirmar.");
      const {resultado, assinatura} = rascunho;
      const anterior = confirmadas.get(resultado.referencia);
      if (anterior) {
        exigir(anterior.assinatura === assinatura, "A referência já entrou com outros dados.");
        return {...anterior.resultado, repetido:true};
      }
      exigir(resultado.revisao === revisao, "O estoque mudou. Revise a entrega de novo.");
      const prevista = previsoes.get(resultado.referencia);
      saldo = [...saldo.filter(l=>l.codigo !== prevista?.codigo), ...resultado.lotes];
      previsoes.delete(resultado.referencia);
      confirmadas.set(resultado.referencia, rascunho);
      revisao++;
      return {...resultado, confirmado:true, repetido:false};
    }

    function registrarPrevisao({referencia, caixas, custo, chegada, validade}, esperada) {
      exigir(esperada === revisao, "O estoque mudou. Confira a cotação de novo.");
      const ref = codigo(referencia, "Confira a referência do pedido simulado.");
      exigir(!previsoes.has(ref) && !confirmadas.has(ref), "A referência já foi usada.");
      const unidades = inteiro(caixas, 1, 100, "Confira a quantidade da compra.") * CAIXA;
      inteiro(custo, 1, 100000000, "Confira o valor da mercadoria.");
      exigir(dia(chegada) > agora && dia(chegada) <= dia(validade),
        "Confira a data prevista e a validade da compra.");
      const item = lote("PREV-"+ref, unidades, 0, chegada, validade, custo);
      exigir(!saldo.some(l=>l.codigo===item.codigo), "A referência da previsão já consta no estoque.");
      previsoes.set(ref, item);
      saldo = [...saldo,item];
      revisao++;
    }

    function baixarLote(cod, quantidade, esperada) {
      exigir(esperada === revisao, "O estoque mudou. Confira a retirada novamente.");
      const item = saldo.find(l=>l.codigo===cod);
      exigir(item && item.chegada <= hoje && hoje <= item.vence, "Lote indisponível para retirada.");
      const unidades = inteiro(quantidade, 1, item.unidades-item.reservas,
        "A retirada excede as unidades livres do lote.");
      const custo = custoDaSobra({...item, livre:unidades});
      const restante = lote(cod, item.unidades-unidades, item.reservas,
        item.chegada, item.vence, item.custo-custo);
      saldo = saldo.map(l=>l===item ? restante : l);
      revisao++;
      return Object.freeze({unidades, custo, moeda:"BRL"});
    }

    return Object.freeze({
      preparar, confirmar, registrarPrevisao, baixarLote, versao:()=>revisao,
      previsto:ref=>previsoes.has(ref),
      referenciaOcupada:ref=>previsoes.has(ref) || confirmadas.has(ref),
      saldo:()=>saldo.slice()
    });
  }

  function saldoProjetado(lotes, ritmo, hoje, chegada, revisao, horizonte) {
    const saldos = lotes.map(l => ({...l, livre:l.unidades - l.reservas, chegadaDia:dia(l.chegada),
      venceDia:dia(l.vence)}))
      .sort((a,b) => a.venceDia-b.venceDia || a.chegadaDia-b.chegadaDia || a.codigo.localeCompare(b.codigo));
    let antes = 0, falta = 0;
    for (let atual=hoje; atual<=horizonte; atual++) {
      let demanda = ritmo;
      for (const l of saldos) {
        if (!demanda) break;
        if (atual < l.chegadaDia || atual > l.venceDia) continue;
        const saida = Math.min(l.livre, demanda);
        l.livre -= saida;
        demanda -= saida;
      }
      if (atual < chegada) antes += demanda;
      if (atual < revisao) falta += demanda;
    }
    return {antes, falta, saldos};
  }

  function custoDaSobra(l) {
    const total = BigInt(l.unidades);
    if (!total) return 0;
    const valor = BigInt(l.custo) * BigInt(l.livre);
    // Arredonda centavos por lote depois da proporção, sem preço unitário truncado.
    return Number((valor * 2n + total) / (2n * total));
  }

  function planejar(lotes, {hoje=HOJE, ritmo, cobertura=true, fornecedor=OPCAO}={}) {
    exigir(Array.isArray(lotes), "Informe os lotes do estoque.");
    inteiro(ritmo, 0, 30, "O ritmo deve estar entre 0 e 30 unidades por dia.");
    exigir(typeof cobertura === "boolean", "Informe se o histórico de saídas está completo.");
    const agora = dia(hoje);
    const chegada = agora + inteiro(fornecedor.diasEntrega, 0, 30, "Confira o prazo de entrega.");
    const duracao = inteiro(fornecedor.duracao, 1, 90, "Confira a validade do pedido.");
    const vence = chegada + duracao - 1;
    const revisao = agora + inteiro(fornecedor.diasRevisao, 1, 90, "Confira a próxima revisão.");
    const minimo = inteiro(fornecedor.minimoCaixas, 1, 100, "Confira a compra mínima.");
    const custo = inteiro(fornecedor.custoCaixa, 1, 999999, "Confira o custo do fornecedor.");
    const ids = new Set();
    for (const l of lotes) {
      exigir(!ids.has(l.codigo) && l.codigo !== "@compra", "Lote repetido na projeção.");
      ids.add(l.codigo);
      inteiro(l.unidades, 0, 10000, "Confira o saldo do lote.");
      inteiro(l.reservas, 0, l.unidades, "A reserva não pode passar do saldo do lote.");
      inteiro(l.custo, 0, 100000000, "Confira o custo do lote.");
      exigir(l.moeda === "BRL" && dia(l.chegada) <= dia(l.vence), "Confira o prazo do lote.");
    }

    const horizonte = Math.max(revisao, vence, ...lotes.map(l => dia(l.vence)));
    exigir(horizonte <= agora + 365, "A simulação cobre validades de até um ano.");
    if (!cobertura) return {situacao:"incompleto", perda:null, compra:null};
    const base = saldoProjetado(lotes, ritmo, agora, chegada, revisao, horizonte);
    const sobras = new Map(base.saldos.map(l => [l.codigo, l.livre]));
    let limite = 0;
    let recomendada = 0;
    let melhorFalta = base.falta;
    const tetoCaixas = Math.floor(ritmo * duracao / CAIXA);

    for (let caixas=1; caixas<=tetoCaixas; caixas++) {
      const nova = lote("@compra", caixas * CAIXA, 0, formato(chegada), formato(vence), caixas * custo);
      const sim = saldoProjetado([...lotes,nova], ritmo, agora, chegada, revisao, horizonte);
      if (sim.saldos.some(l => l.livre > (sobras.get(l.codigo) ?? 0))) continue;
      if (sim.falta >= base.falta) continue;
      limite = caixas;
      if (caixas >= minimo && sim.falta < melhorFalta) {
        recomendada = caixas;
        melhorFalta = sim.falta;
      }
    }

    const risco = base.saldos.map(l => ({
      codigo:l.codigo, validade:l.vence, chegada:l.chegada, reservadas:l.reservas,
      sobra:l.livre, custo:custoDaSobra(l), vencido:l.venceDia < agora
    }));
    return {
      situacao:recomendada ? "repor" : limite > 0 ? "negociar" : "esperar",
      risco, perda:risco.reduce((s,l) => s+l.custo,0), antes:base.antes,
      falta:base.falta, depois:melhorFalta, limite, minimo,
      compra:recomendada ? {
        caixas:recomendada, unidades:recomendada*CAIXA, custo:recomendada*custo,
        chegada:formato(chegada), validade:formato(vence)
      } : null
    };
  }

  return Object.freeze({HOJE, CAIXA, OPCAO, INICIAL, montarEstoque, planejar});
})();
if (typeof module !== "undefined") module.exports = Validade;
