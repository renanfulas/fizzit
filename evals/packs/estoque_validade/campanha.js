// Ensaio em memória. Não dispara ofertas nem registra vendas reais.
const CampanhaValidade = ((validade)=>{
  "use strict";

  function exigir(condicao, mensagem) {
    if(!condicao) throw new Error(mensagem);
  }

  function deslocar(data, dias) {
    const instante=new Date(data+"T00:00:00Z");
    instante.setUTCDate(instante.getUTCDate()+dias);
    return instante.toISOString().slice(0,10);
  }

  function criar(estoque, {hoje=validade.HOJE, precoNormal=600, precoOferta=450}={}) {
    exigir(Number.isSafeInteger(precoOferta) && Number.isSafeInteger(precoNormal) &&
      precoOferta>0 && precoOferta<precoNormal && precoNormal<=100000,
    "Confira os valores fictícios da campanha em centavos.");
    const campanhas=new Map(), ativos=new Map(), retiradas=new Map();
    let proxima=1, rascunho;

    function oportunidades(ritmo, cobertura) {
      const lotes=estoque.saldo();
      const projecao=validade.planejar(lotes,{hoje,ritmo,cobertura});
      if(projecao.situacao==="incompleto") return [];
      const porCodigo=new Map(lotes.map(l=>[l.codigo,l]));
      const janela=deslocar(hoje,30);
      return projecao.risco.filter(r=>{
        const l=porCodigo.get(r.codigo);
        return r.sobra>0 && r.chegada<=hoje && r.validade>hoje && r.validade<=janela &&
          precoOferta*l.unidades>=l.custo;
      }).map(r=>Object.freeze({
        lote:r.codigo, validade:r.validade, limite:r.sobra, retiradaAte:deslocar(r.validade,-1),
        precoNormal, precoOferta, riscoCentavos:r.custo, moeda:"BRL"
      }));
    }

    function revisar(lote, ritmo, cobertura) {
      exigir(!ativos.has(lote), "Já existe uma campanha ativa para este lote.");
      const oferta=oportunidades(ritmo,cobertura).find(o=>o.lote===lote);
      exigir(oferta, "Não há sobra elegível neste lote para a oferta.");
      const id="CV-"+String(proxima++).padStart(3,"0");
      rascunho=Object.freeze({id, oferta, ritmo, cobertura, versao:estoque.versao()});
      return rascunho;
    }

    function aprovar(id, ritmo, cobertura) {
      const anterior=campanhas.get(id);
      if(anterior) return anterior.revisao;
      exigir(rascunho && rascunho.id===id, "Abra a revisão da campanha antes de aprovar.");
      const revisao=rascunho;
      exigir(revisao.versao===estoque.versao() && revisao.ritmo===ritmo &&
        revisao.cobertura===cobertura, "O estoque ou o giro mudou. Revise a campanha novamente.");
      campanhas.set(id,{revisao, unidades:0, custo:0, encerrada:false});
      ativos.set(revisao.oferta.lote,id);
      rascunho=undefined;
      return revisao;
    }

    function registrar(id, referencia, unidades, ritmo, cobertura) {
      exigir(typeof referencia==="string" && /^RET-\d{1,8}$/.test(referencia),
        "A retirada precisa de uma referência da simulação.");
      const anterior=retiradas.get(referencia);
      if(anterior) {
        exigir(anterior.id===id && anterior.unidades===unidades,
          "Essa retirada já foi registrada com outros dados.");
        return anterior;
      }
      const c=campanhas.get(id);
      exigir(c && !c.encerrada, "A campanha não está ativa.");
      const oferta=c.revisao.oferta;
      const atual=oportunidades(ritmo,cobertura).find(o=>o.lote===oferta.lote);
      exigir(atual, "A sobra elegível mudou. Confira o estoque antes de seguir.");
      const limite=Math.min(atual.limite,oferta.limite-c.unidades);
      exigir(Number.isSafeInteger(unidades) && unidades>=1 && unidades<=limite,
        "Informe até "+limite+" unidades para esta retirada.");
      const baixa=estoque.baixarLote(oferta.lote,unidades,estoque.versao());
      const recibo=Object.freeze({id, referencia, ...baixa, receita:unidades*oferta.precoOferta});
      retiradas.set(referencia,recibo);
      c.unidades+=unidades;
      c.custo+=baixa.custo;
      if(c.unidades===oferta.limite) encerrar(id);
      return recibo;
    }

    function encerrar(id) {
      const c=campanhas.get(id);
      exigir(c, "Campanha inexistente na simulação.");
      c.encerrada=true;
      if(ativos.get(c.revisao.oferta.lote)===id) ativos.delete(c.revisao.oferta.lote);
    }

    function historico() {
      return Array.from(campanhas.values(),c=>({
        ...c.revisao, unidades:c.unidades, encerrada:c.encerrada, custo:c.custo,
        receita:c.unidades*c.revisao.oferta.precoOferta
      }));
    }

    return Object.freeze({oportunidades,revisar,aprovar,registrar,encerrar,historico});
  }

  return Object.freeze({criar});
})(typeof module==="undefined" ? Validade : require("./validade.js"));
if(typeof module!=="undefined") module.exports=CampanhaValidade;
