// Ensaio de revisão. Cada instância guarda somente as decisões do lote que a criou.
const Revisao = (() => {
  "use strict";
  const campos = ["nome", "unidade", "centavos", "disponivel"];

  function exigir(condicao, mensagem) {
    if (!condicao) throw new Error(mensagem);
  }

  function texto(valor) {
    return typeof valor === "string" && valor.length <= 100 && !!valor.trim();
  }

  function identificador(valor) {
    return texto(valor) && /^[A-Za-z0-9_-]+$/.test(valor);
  }

  // Formato da caixa de correção manual. O arquivo de entrada já usa centavos.
  function lerPreco(valor) {
    const partes = /^([0-9]+)(?:,([0-9]{1,2}))?$/.exec(valor.trim());
    exigir(partes, "Informe o valor em reais, como 7,50. Use a vírgula para os centavos.");
    const centavos = Number(partes[1] + (partes[2] || "").padEnd(2, "0"));
    exigir(Number.isSafeInteger(centavos), "O preço informado é grande demais.");
    return centavos;
  }

  function preco(centavos) {
    if (centavos === null) return "Sem preço";
    const digitos = String(centavos).padStart(3, "0");
    return "R$ " + BigInt(digitos.slice(0, -2)).toLocaleString("pt-BR") + "," + digitos.slice(-2);
  }

  function indexar(lista, origem, aceitaCorrecao) {
    exigir(identificador(lista?.conta) && identificador(lista.loja) &&
      identificador(lista.versao), origem + " sem conta, loja ou versão válida.");
    exigir(lista.moeda === "BRL", origem + " precisa declarar a moeda BRL.");
    exigir(Array.isArray(lista.itens) && lista.itens.length <= 1000,
      origem + " deve conter uma lista de até 1.000 produtos.");
    const mapa = new Map();
    lista.itens.forEach((item, i) => {
      const linha = origem + ", item " + (i + 1) + ". ";
      exigir(identificador(item?.id), linha + "Código inválido.");
      exigir(!mapa.has(item.id), linha + "Código repetido.");
      exigir(texto(item.nome) && texto(item.unidade), linha + "Confira o nome e a unidade.");
      exigir(typeof item.disponivel === "boolean", linha + "Confira a disponibilidade.");
      exigir((Number.isSafeInteger(item.centavos) && item.centavos >= 0) ||
        (aceitaCorrecao && item.centavos === null), linha + "Preço inválido.");
      const {id, nome, unidade, centavos, disponivel} = item;
      mapa.set(id, Object.freeze({id, nome, unidade, centavos, disponivel}));
    });
    return mapa;
  }

  function abrir(dados) {
    exigir(dados?.formato === 1, "O arquivo precisa usar o formato 1 do exemplo.");
    const {atual, entrada} = dados;
    const antes = indexar(atual, "Catálogo atual", false);
    const depois = indexar(entrada, "Nova lista", true);
    exigir(antes.size + depois.size > 0, "As duas listas estão vazias.");
    exigir(atual.conta === entrada.conta && atual.loja === entrada.loja,
      "Os dois catálogos precisam ser da mesma conta e loja.");
    const origem = Object.freeze({
      conta: atual.conta, loja: atual.loja, moeda: "BRL",
      versaoAtual: atual.versao, versaoEntrada: entrada.versao,
    });
    const decisoes = new Map();
    const ids = new Set([...depois.keys(), ...antes.keys()]);
    const linhas = Array.from(ids, id => {
      const hoje = antes.get(id) || null;
      const novo = depois.get(id) || null;
      const diferentes = hoje && novo ? campos.filter(k => hoje[k] !== novo[k]) : [];
      const tipo = !hoje ? "novo" : !novo ? "ausente" : diferentes.length ? "alterado" : "igual";
      return Object.freeze({
        id, hoje, novo, tipo, diferentes: Object.freeze(diferentes),
        revisar: tipo === "alterado" || tipo === "novo",
      });
    });
    const porId = new Map(linhas.map(l => [l.id, l]));
    const pendentes = () => linhas.filter(l => l.revisar && !decisoes.has(l.id));
    const decisao = id => decisoes.get(id);

    function confirmar(id, {manter = false, escolhas = {}, correcao = ""} = {}) {
      const linha = porId.get(id);
      exigir(linha?.revisar, "Escolha um produto da revisão.");
      const {hoje, novo, diferentes} = linha;
      exigir(novo.centavos !== null || !manter, "Corrija o preço ausente antes de confirmar.");
      let resultado = hoje;
      if (!manter) {
        const candidato = {...novo};
        for (const campo of diferentes) {
          if (campo === "centavos" && novo.centavos === null) continue;
          const valor = escolhas[campo];
          exigir(valor === "hoje" || valor === "novo", "Escolha um valor para cada mudança.");
          if (valor === "hoje") candidato[campo] = hoje[campo];
        }
        if (novo.centavos === null) candidato.centavos = lerPreco(correcao);
        resultado = Object.freeze(candidato);
      }
      const acao = !resultado ? "ignorar" : !hoje ? "incluir" :
        campos.every(c => resultado[c] === hoje[c]) ? "manter" : "alterar";
      decisoes.set(id, Object.freeze({acao, resultado}));
    }

    function relatorio() {
      exigir(pendentes().length === 0, "Ainda há produtos para revisar.");
      return {
        tipo: "revisao-local", ...origem,
        itens: linhas.map(({id, hoje, novo, tipo}) => ({
          id, hoje, entrada: novo,
          ...(decisao(id) || {acao: tipo === "ausente" ? "preservar" : "manter", resultado: hoje}),
        })),
      };
    }
    return Object.freeze({origem, linhas: Object.freeze(linhas), confirmar, pendentes, decisao, relatorio});
  }

  return {abrir, lerPreco, preco};
})();
if (typeof module !== "undefined") module.exports = Revisao;
