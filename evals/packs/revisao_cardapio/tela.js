// A interface recebe o lote inteiro e entrega um relatório local para conferência.
function montarTela(fonte) {
  const obter = id => document.getElementById(id);
  const mostrar = (id, exibir) => { obter(id).hidden = !exibir; };
  const dizer = texto => { obter("mensagem").textContent = texto; };
  const descricao = {nome: "Nome", unidade: "Unidade de venda", centavos: "Preço", disponivel: "Disponibilidade"};
  const termos = {incluir: "Incluir", ignorar: "Ignorar", manter: "Manter", alterar: "Alterar", preservar: "Preservar"};
  const desenhos = {P:"torta", G:"inteira", BL:"limao", SL:"suco", CF:"cafe", PQ:"pao"};
  let lote, filtro, selecionado, demonstracao, alterado, gravando = false;
  const busca = obter("busca");
  const detalhe = obter("detalhe");
  const explorar = obter("explorar");
  function expandir(aberta) {
    explorar.setAttribute("aria-expanded", String(aberta));
    explorar.textContent = aberta ? "Fechar lista" : "Ver lista";
    document.querySelector(".lista").classList.toggle("expandida", aberta);
  }
  explorar.onclick = () => expandir(explorar.getAttribute("aria-expanded") !== "true");

  function criar(tag, classe, texto) {
    const no = document.createElement(tag);
    if (classe) no.className = classe;
    if (texto !== undefined) no.textContent = texto;
    return no;
  }
  function icone(nome, classe = "icone") {
    const ns = "http://www.w3.org/2000/svg";
    const svg = document.createElementNS(ns, "svg");
    const uso = document.createElementNS(ns, "use");
    svg.setAttribute("aria-hidden", "true");
    svg.setAttribute("class", classe);
    uso.setAttribute("href", "#" + nome);
    svg.append(uso);
    return svg;
  }
  function figura(id) {
    const nome = demonstracao && Object.hasOwn(desenhos, id) ? desenhos[id] : "produto";
    const no = criar("span", "figura " + nome);
    no.append(icone(nome, nome === "produto" ? "icone" : "desenho"));
    return no;
  }
  function botao(texto, classe, executar, simbolo) {
    const b = criar("button", classe, texto);
    b.type = "button";
    if (simbolo) b.append(icone(simbolo));
    b.onclick = executar;
    return b;
  }
  function status(linha) {
    if (lote.decisao(linha.id)) return ["Conferido", "feito"];
    if (linha.novo?.centavos === null) return ["Sem preço", "erro"];
    if (linha.hoje?.disponivel === false && linha.novo?.disponivel) return ["Estoque", "alerta"];
    if (linha.tipo === "alterado") return ["Alterado", "mudou"];
    if (linha.tipo === "novo") return ["Novo", "feito"];
    return [linha.tipo === "igual" ? "Igual" : "Ausente", "neutro"];
  }
  function formatar(campo, valor) {
    if (campo === "centavos") return Revisao.preco(valor);
    if (campo === "disponivel") return valor ? "Disponível" : "Esgotado";
    return valor;
  }
  function aviso(texto, risco = false) {
    const caixa = criar("div", risco ? "nota atencao" : "nota");
    caixa.append(icone(risco ? "risco" : "info"), criar("span", "", texto));
    return caixa;
  }
  function limparFiltro() {
    filtro = "todos";
    busca.value = "";
  }
  function atualizarLista() {
    const total = lote.linhas.filter(l => l.revisar).length;
    const feitos = total - lote.pendentes().length;
    obter("contagem").textContent = total ? feitos + " de " + total + " revisados" : "Sem alterações";
    obter("barra").max = total || 1;
    obter("barra").value = total ? feitos : 1;
    for (const b of obter("filtros").children) {
      b.setAttribute("aria-pressed", String(filtro === b.dataset.filtro));
    }
    const normalizar = s => s.normalize("NFD").replace(/\p{M}/gu, "").toLowerCase();
    const termo = normalizar(busca.value.trim());
    const lista = obter("produtos");
    lista.replaceChildren();
    for (const l of lote.linhas) {
      const decisao = lote.decisao(l.id);
      if (filtro === "pendentes" && (!l.revisar || decisao)) continue;
      if (filtro === "prontos" && !decisao) continue;
      if (!normalizar([l.id, l.hoje?.nome, l.novo?.nome].join(" ")).includes(termo)) continue;
      const item = l.novo || l.hoje;
      const [rotulo, classe] = status(l);
      const b = botao("", "item", () => selecionar(l));
      const texto = criar("span", "identidade");
      texto.append(criar("strong", "", item.nome), criar("small", "", l.id + " · " + item.unidade));
      b.setAttribute("aria-current", String(l.id === selecionado?.id));
      const selo = criar("span", "selo " + classe, rotulo);
      if (decisao) selo.prepend(icone("ok"));
      b.append(figura(l.id), texto, selo);
      lista.append(b);
    }
    if (!lista.childElementCount) lista.append(criar("p", "vazio", "Nenhum produto neste filtro."));
  }

  function selecionar(linha, focar = true) {
    selecionado = linha;
    expandir(false);
    mostrar("resumo", false);
    mostrar("edicao", true);
    atualizarLista();
    detalhe.replaceChildren();
    const {id, hoje, novo, diferentes} = linha;
    const item = novo || hoje;
    const salvo = lote.decisao(id);
    const topo = criar("div", "produto-topo");
    const nome = criar("div");
    const titulo = criar("h2", "", item.nome);
    titulo.tabIndex = -1;
    nome.append(titulo, criar("p", "", "Código " + id + "  ·  " + item.unidade));
    topo.append(figura(id), nome);
    detalhe.append(topo);
    if (focar) {
      titulo.focus({preventScroll:true});
      if (matchMedia("(max-width: 800px)").matches) obter("edicao").scrollIntoView({block:"start"});
    }

    const form = criar("form", "campos");
    detalhe.append(form);
    const corrigir = novo?.centavos === null;
    const risco = hoje?.disponivel === false && novo?.disponivel;
    if (risco) form.append(aviso("A nova lista recoloca um produto esgotado à venda. Confirme o estoque antes de liberar.", true));
    if (corrigir) form.append(aviso("A lista chegou sem preço. Preencha o valor para poder concluir a revisão.", true));
    if (!linha.revisar) {
      form.append(aviso(novo ? "Os dados são iguais nas duas listas." :
        "Este produto não veio na nova lista. Ele será preservado no cardápio."));
    }
    if (!hoje) form.append(aviso("Produto novo. Confira os dados antes de incluí-lo na revisão."));

    const pares = criar("div", "pares");
    const colunas = criar("div", "comparacao titulos");
    colunas.append(criar("span", "", "Hoje na loja"), criar("span", "", "Nova lista"));
    if (hoje && novo) pares.append(colunas);
    const campos = [...new Set([...diferentes, "centavos", "disponivel"])];
    for (const campo of campos) {
      const grupo = criar("fieldset");
      grupo.append(criar("legend", "", descricao[campo]));
      const par = criar("div", hoje && novo ? "comparacao" : "unico");
      for (const [lado, dados] of [["hoje", hoje], ["novo", novo]]) {
        if (!dados) continue;
        if (campo === "centavos" && dados.centavos === null) {
          const entrada = criar("input", "preco");
          entrada.inputMode = "decimal";
          entrada.name = "correcao";
          entrada.placeholder = "Preço em R$";
          entrada.setAttribute("aria-label", "Corrigir preço em reais");
          if (salvo?.resultado) entrada.value = Revisao.preco(salvo.resultado.centavos).slice(3).replaceAll(".", "");
          par.append(entrada);
          continue;
        }
        const valor = formatar(campo, dados[campo]);
        if (!diferentes.includes(campo) || (corrigir && campo === "centavos")) {
          par.append(criar("div", "valor", valor));
        } else {
          const opcao = criar("label", "opcao");
          const radio = criar("input");
          radio.type = "radio";
          radio.name = campo;
          radio.value = lado;
          radio.setAttribute("aria-label", (lado === "hoje" ? "Hoje na loja, " : "Nova lista, ") + valor);
          radio.checked = salvo ? salvo.resultado[campo] === dados[campo] :
            campo !== "disponivel" && lado === "novo";
          opcao.append(radio, criar("span", "", valor));
          par.append(opcao);
        }
      }
      grupo.append(par);
      pares.append(grupo);
    }
    form.append(pares);

    const erro = criar("div", "erro-form");
    erro.setAttribute("role", "alert");
    const acoes = criar("div", "acoes");
    const concluir = manter => {
      const valores = Object.fromEntries(new FormData(form));
      try {
        lote.confirmar(id, {manter, escolhas: valores, correcao: valores.correcao});
      } catch (e) {
        erro.textContent = e.message;
        form.querySelector(".preco, input[name=disponivel]")?.focus();
        return;
      }
      alterado = true;
      dizer(item.nome + " conferido.");
      avancar();
    };
    const avancar = () => {
      const [proximo] = lote.pendentes();
      limparFiltro();
      if (proximo) selecionar(proximo);
      else resumo();
    };
    if (linha.revisar) {
      if (!corrigir) acoes.append(botao(hoje ? "Manter atual" : "Não incluir", "", () => concluir(true)));
      const confirmar = botao(!hoje ? "Incluir produto" : "Confirmar escolhas", "principal", null, "seta");
      confirmar.type = "submit";
      acoes.append(confirmar);
      form.onsubmit = e => { e.preventDefault(); concluir(false); };
      form.oninput = () => { erro.textContent = ""; };
    } else acoes.append(botao(lote.pendentes().length ? "Próxima pendência" : "Ver resumo", "principal", avancar, "seta"));
    if (linha.revisar && !lote.pendentes().length) acoes.prepend(botao("Ver resumo", "leve", resumo));
    form.append(erro, acoes);
  }

  function resumo() {
    const relatorio = lote.relatorio();
    mostrar("edicao", false);
    mostrar("resumo", true);
    const tela = obter("resumo");
    const titulo = criar("h2", "", "Resumo da revisão");
    titulo.tabIndex = -1;
    tela.replaceChildren(titulo, criar("p", "", "Confira os valores finais. O arquivo guarda as decisões deste lote para revisão."));
    for (const registro of relatorio.itens) {
      const {id, acao, resultado, entrada} = registro;
      const linha = criar("div", "resumo-item");
      const texto = criar("div", "identidade");
      texto.append(criar("strong", "", (resultado || entrada).nome),
        criar("small", "", resultado ? [resultado.unidade, Revisao.preco(resultado.centavos),
          formatar("disponivel", resultado.disponivel)].join(" · ") : "Fora da revisão"));
      linha.append(figura(id), texto, criar("span", "selo neutro", termos[acao]));
      if (lote.decisao(id)) {
        const editar = botao("Editar", "leve", () => selecionar(lote.linhas.find(l => l.id === id)));
        editar.setAttribute("aria-label", "Editar " + (resultado || entrada).nome);
        linha.append(editar);
      }
      tela.append(linha);
    }
    const acoes = criar("div", "acoes");
    const baixar = botao(fonte.rotuloSalvar, "principal", async () => {
      if (gravando) return;
      gravando = true;
      falha("");
      tela.inert = true;
      obter("abrirArquivo").disabled = true;
      try {
        await fonte.salvar(relatorio);
        alterado = false;
        dizer("Revisão salva.");
      } catch { falha("Não foi possível salvar a revisão. Tente novamente."); }
      finally {
        tela.inert = false;
        obter("abrirArquivo").disabled = false;
        gravando = false;
      }
    }, "baixar");
    acoes.append(botao("Voltar aos produtos", "", () => selecionar(selecionado)), baixar);
    tela.append(acoes);
    titulo.focus();
  }

  function falha(mensagem) {
    obter("aviso").textContent = mensagem;
    mostrar("aviso", !!mensagem);
  }
  async function abrir(arquivo) {
    if (gravando) return;
    const abrirArquivo = obter("abrirArquivo");
    abrirArquivo.disabled = true;
    try {
      const dados = await fonte.carregar(arquivo);
      const novo = Revisao.abrir(dados);
      if (alterado && !confirm("Abrir outro lote descarta as escolhas atuais. Continuar?")) return;
      lote = novo;
      alterado = false;
      demonstracao = dados === fonte.exemplo;
      limparFiltro();
      falha("");
      const {loja, versaoAtual, versaoEntrada} = lote.origem;
      obter("filial").textContent = "Loja " + loja[0].toUpperCase() + loja.slice(1);
      obter("contexto").textContent = (demonstracao ? "Exemplo fictício" : "Lote de revisão") +
        "  ·  Atual v" + versaoAtual + "  →  Lista v" + versaoEntrada;
      selecionar(lote.pendentes()[0] || lote.linhas[0], false);
    } catch (e) {
      const motivo = e instanceof Error && fonte.exemplo ? e.message : "Falha ao carregar o lote.";
      falha(motivo + (lote ? " A revisão anterior continua aberta." : ""));
    }
    finally { abrirArquivo.disabled = false; }
  }
  for (const b of obter("filtros").children) {
    b.onclick = () => { filtro = b.dataset.filtro; atualizarLista(); };
  }
  busca.oninput = atualizarLista;
  if (fonte.arquivos) {
    mostrar("arquivos", true);
    fonte.arquivos(abrir);
  }
  mostrar("edicao", false);
  return abrir();
}
