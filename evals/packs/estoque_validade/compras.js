// Cotações fictícias. Aprovar aqui registra uma previsão local, sem encomendar ou pagar.
const Compras = (() => {
  "use strict";
  const motor = typeof module === "undefined" ? Validade : require("./validade.js");
  const OFERTAS = Object.freeze([
    Object.freeze({
      id:"A", nome:"Fornecedor A", versao:1, cotacaoAte:"2026-12-24", frete:800,
      condicoes:motor.OPCAO
    }),
    Object.freeze({
      id:"B", nome:"Fornecedor B", versao:1, cotacaoAte:"2026-12-23", frete:2200,
      condicoes:Object.freeze({
        ...motor.OPCAO, diasEntrega:1, duracao:8, minimoCaixas:3, custoCaixa:4200
      })
    })
  ]);

  function exigir(ok, mensagem) {
    if (!ok) throw new Error(mensagem);
  }

  function criar(estoque, {hoje=motor.HOJE, ofertas=()=>OFERTAS}={}) {
    const rascunhos = new Map();
    const aprovadas = new Map();
    let chave = 0;
    let ordem = 0;

    function avaliar(oferta, ritmo, cobertura) {
      const totalMinimo = oferta.condicoes.minimoCaixas * oferta.condicoes.custoCaixa;
      const condicoes = oferta.condicoes;
      exigir(Number.isSafeInteger(oferta.frete) && oferta.frete >= 0, "Confira o frete da cotação.");
      if (oferta.cotacaoAte < hoje) return {...oferta, condicoes, totalMinimo:totalMinimo+oferta.frete,
        situacao:"expirada", compra:null};
      const plano = motor.planejar(estoque.saldo(), {hoje, ritmo, cobertura, fornecedor:condicoes});
      const compra = plano.compra ? {...plano.compra, total:plano.compra.custo+oferta.frete} : null;
      return {
        ...oferta, totalMinimo:totalMinimo+oferta.frete, situacao:plano.situacao,
        compra, limite:plano.limite, faltaAntes:plano.antes, falta:plano.falta, depois:plano.depois
      };
    }

    function comparar(ritmo, cobertura) {
      return ofertas().map(oferta=>avaliar(oferta,ritmo,cobertura));
    }

    function selecionada(id, ritmo, cobertura) {
      const oferta=ofertas().find(o=>o.id===id);
      exigir(oferta, "A cotação não está mais disponível.");
      const resultado=avaliar(oferta,ritmo,cobertura);
      exigir(resultado.compra, "Esta cotação não tem volume seguro para aprovar neste cenário.");
      return resultado;
    }

    function revisar(id, ritmo, cobertura) {
      const dados=selecionada(id,ritmo,cobertura);
      const revisao=++chave;
      const rascunho=Object.freeze({
        id:revisao, ritmo, cobertura, versaoEstoque:estoque.versao(),
        oferta:Object.freeze({...dados,condicoes:Object.freeze({...dados.condicoes}),
          compra:Object.freeze({...dados.compra})}),
        leitura:JSON.stringify(dados)
      });
      rascunhos.set(revisao,rascunho);
      return rascunho;
    }

    function aprovar(id, ritmo, cobertura) {
      const anterior=aprovadas.get(id);
      if(anterior) return {...anterior, repetido:true};
      const rascunho=rascunhos.get(id);
      exigir(rascunho, "Abra uma revisão antes de aprovar.");
      exigir(rascunho.versaoEstoque===estoque.versao() && ritmo===rascunho.ritmo
        && cobertura===rascunho.cobertura, "O estoque ou o cenário mudou. Compare e revise de novo.");
      const atual=selecionada(rascunho.oferta.id,ritmo,cobertura);
      exigir(rascunho.leitura===JSON.stringify(atual), "A cotação mudou. Confira os novos termos.");
      const compra=atual.compra;
      let referencia;
      do {
        referencia="CP-"+String(++ordem).padStart(3,"0");
      } while (estoque.referenciaOcupada(referencia));
      estoque.registrarPrevisao({
        referencia,caixas:compra.caixas,custo:compra.custo,chegada:compra.chegada,validade:compra.validade
      },rascunho.versaoEstoque);
      const aprovada=Object.freeze({
        referencia, fornecedor:atual.nome, caixas:compra.caixas, unidades:compra.unidades,
        custo:compra.custo, frete:atual.frete, total:compra.total,
        chegada:compra.chegada, validade:compra.validade
      });
      aprovadas.set(id,aprovada);
      return {...aprovada,repetido:false};
    }

    function historico() {
      return [...aprovadas.values()].map(p=>({...p,pendente:estoque.previsto(p.referencia)}));
    }

    return Object.freeze({comparar,revisar,aprovar,historico});
  }
  return Object.freeze({criar,OFERTAS});
})();
if (typeof module !== "undefined") module.exports = Compras;
