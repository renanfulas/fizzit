// Extração local para conferência. Os campos em falta permanecem vazios.
const FalaEntrega = (() => {
  "use strict";
  const NUMEROS = {
    zero:0, um:1, uma:1, dois:2, duas:2, tres:3, quatro:4, cinco:5, seis:6, sete:7, oito:8, nove:9,
    dez:10, onze:11, doze:12, treze:13, catorze:14, quatorze:14, quinze:15, dezesseis:16,
    dezessete:17, dezoito:18, dezenove:19, vinte:20, trinta:30, quarenta:40, cinquenta:50,
    sessenta:60, setenta:70, oitenta:80, noventa:90, cem:100, cento:100, duzentos:200,
    trezentos:300, quatrocentos:400, quinhentos:500
  };
  const palavra = "(?:" + Object.keys(NUMEROS).sort((a,b)=>b.length-a.length).join("|") + ")";
  const numero = "(?:[0-9]{1,4}|"+palavra+"(?: e "+palavra+"){0,2})";
  const caixas = new RegExp("\\b("+numero+")\\s+caix[ao]s?\\b", "g");
  const meses = ["janeiro","fevereiro","marco","abril","maio","junho","julho","agosto",
    "setembro","outubro","novembro","dezembro"];
  const dinheiro = "(?:r\\$\\s*[0-9]{1,4}(?:[.,][0-9]{1,2})?(?![0-9]|[.,][0-9])|"
    +"[0-9]{1,4}[.,][0-9]{1,2}(?: reais)?(?![0-9]|[.,][0-9])|"
    +numero+" (?:real|reais)(?: e "+numero+" centavos?)?)";
  const valorAntes = new RegExp("("+dinheiro+")\\s+(?:por caixa|a caixa|cada caixa)", "g");
  const valorDepois = new RegExp("(?:por caixa|cada caixa)[ ,:]+(?:custou |custa |saiu por |a )?("
    +dinheiro+")", "g");

  function inteiro(valor) {
    if (/^[0-9]{1,4}$/.test(valor)) return Number(valor);
    const partes = valor.split(" e ").map(p=>NUMEROS[p]);
    if (partes.some((v,i)=>v===undefined || (i>0 && (partes[i-1]%10!==0 || partes[i-1]<=v)))) {
      return null;
    }
    return partes.reduce((s,v)=>s+v,0);
  }

  function unico(valores) {
    const distintos = [...new Set(valores.filter(v=>v!==null && v!==undefined))];
    return distintos.length===1 ? distintos[0] : null;
  }

  function moeda(valor) {
    const decimal = /^(?:r\$\s*)?(\d{1,4})(?:[.,](\d{1,2}))?(?: reais?)?$/.exec(valor);
    if(decimal) return Number(decimal[1])+","+(decimal[2]||"").padEnd(2,"0");
    const porExtenso = /^(.+?) (?:real|reais)(?: e (.+?) centavos?)?$/.exec(valor);
    if(!porExtenso) return null;
    const reais=inteiro(porExtenso[1]), fracao=porExtenso[2] ? inteiro(porExtenso[2]) : 0;
    if(reais===null || fracao===null || fracao>99) return null;
    return reais+","+String(fracao).padStart(2,"0");
  }

  function dataValida(d,m,a) {
    if(a<2000 || a>2099 || m<1 || m>12 || d<1 || d>31) return null;
    const iso = a+"-"+String(m).padStart(2,"0")+"-"+String(d).padStart(2,"0");
    const data = new Date(iso+"T00:00:00Z");
    if(Number.isNaN(data.valueOf()) || data.toISOString().slice(0,10)!==iso) return null;
    return iso;
  }

  function validade(trecho) {
    const marcas = [...trecho.matchAll(
      /\b(?:validade|vencimento|vence|vencem)\b(?:\s+(?:em|e|no|dia|de|ate)\b)*\s*/g
    )];
    const datas=[];
    for (const marca of marcas) {
      const resto=trecho.slice(marca.index+marca[0].length).replace(/^[ ,:]+/,"");
      const barra=/^(\d{1,2})[/-](\d{1,2})[/-](\d{4})(?!\d)/.exec(resto);
      if(barra) {
        datas.push(dataValida(Number(barra[1]),Number(barra[2]),Number(barra[3])));
        continue;
      }
      const partes=new RegExp("^("+numero+") de ("+meses.join("|")+") de (\\d{4}|dois mil e "+numero+")\\b").exec(resto);
      if(!partes) {
        datas.push(null);
        continue;
      }
      const ano=partes[3].startsWith("dois mil e ") ? 2000+(inteiro(partes[3].slice(11)) ?? 100) : Number(partes[3]);
      const d=inteiro(partes[1]);
      datas.push(d===null ? null : dataValida(d,meses.indexOf(partes[2])+1,ano));
    }
    return datas.includes(null) ? null : unico(datas);
  }

  function descrever(texto) {
    if (typeof texto!=="string" || texto.length>800) throw new Error("Use uma descrição de até 800 caracteres.");
    const frase=texto.normalize("NFD").replace(/[\u0300-\u036f]/g,"").toLowerCase()
      .replace(/\s+/g," ").trim();
    const produto=/\bagua (?:mineral )?com gas\b/.test(frase);
    if (/\b(?:cerveja|refrigerante|suco|energetico|agua sem gas)\b/.test(frase)) {
      throw new Error("Este ensaio recebe apenas água com gás em lata. Confira o produto.");
    }
    const ignorar=new Set(["de","da","do","das","dos","em","sem","para","foi","veio","chegou","com","lote"]);
    const refs=frase.matchAll(/\b(?:nota fiscal|nota|referencia|entrega numero)\s+(?:numero\s+|codigo\s+)?([a-z0-9_-]{1,24})\b/g);
    const referencia=unico([...refs].map(m=>ignorar.has(m[1])?null:m[1].toUpperCase()));

    const duasFormas=[
      new RegExp("\\b("+numero+")\\s+(?:latas?|unidades?)\\s+(?:por|em cada) caixa", "g"),
      new RegExp("\\bcaixas?\\s+com\\s+("+numero+")\\s+(?:latas?|unidades?)\\b", "g"),
      new RegExp("\\bcada caixa\\s+(?:tem|vem com|traz)\\s+("+numero+")\\s+(?:latas?|unidades?)\\b", "g")
    ];
    const embalagens=duasFormas.flatMap(p=>[...frase.matchAll(p)].map(m=>inteiro(m[1])));
    const falaDeEmbalagem=/\b(?:caixas? com|cada caixa (?:tem|vem com|traz))\b/.test(frase);
    const embalagem=embalagens.length || falaDeEmbalagem ? unico(embalagens) : 12;
    const valores=[...frase.matchAll(valorAntes),...frase.matchAll(valorDepois)].map(m=>moeda(m[1]));
    const custoCaixa=unico(valores);
    const marcas=[...frase.matchAll(new RegExp("\\blote[ ,:]+("+numero+"|[a-z0-9_-]{1,24})\\b","g"))];
    if(marcas.length>2) throw new Error("Divida a conferência. A tela aceita até dois lotes por entrega.");
    const identificados=marcas.map((marca,i)=>{
      const anterior=i===0?0:marcas[i-1].index+marcas[i-1][0].length;
      const prefixo=frase.slice(anterior,marca.index);
      const antes=new RegExp("\\b("+numero+")\\s+caix[ao]s?\\s*(?:do |de |no )?$").exec(prefixo);
      return {marca, antes:antes?inteiro(antes[1]):null, inicio:antes?anterior+antes.index:marca.index};
    });

    const linhas=identificados.map(({marca,antes},i)=>{
      const resto=frase.slice(marca.index+marca[0].length,identificados[i+1]?.inicio);
      const quantidades=[...resto.matchAll(caixas)].map(m=>inteiro(m[1]));
      const codigo=marca[1].includes(" ") ? String(inteiro(marca[1]) ?? "") : marca[1].toUpperCase();
      return {
        codigo,
        caixas:unico([antes,...quantidades]),
        validade:validade(resto)
      };
    });
    const fraseAntes=frase.slice(0,identificados[0]?.inicio ?? frase.length);
    const qtdTotal=unico([...fraseAntes.matchAll(caixas)].map(m=>inteiro(m[1])));
    const pendencias=[];
    if(!produto) pendencias.push("confirme que o produto é água com gás em lata");
    if(!referencia) pendencias.push("referência da entrega");
    if(embalagem===null) pendencias.push("unidades por caixa");
    if(!custoCaixa) pendencias.push("custo por caixa");
    if(!linhas.length) pendencias.push("código, caixas e validade de cada lote");
    for(const l of linhas) {
      if(!l.codigo) pendencias.push("código de um dos lotes");
      if(l.caixas===null) pendencias.push("caixas do lote "+l.codigo);
      if(!l.validade) pendencias.push("validade completa do lote "+l.codigo+" com o ano");
    }
    const soma=linhas.reduce((s,l)=>s+(l.caixas||0),0);
    // Uma divergência no total é informação adicional, não uma quantidade por lote.
    const divergente=qtdTotal!==null && linhas.length>0 && linhas.every(l=>l.caixas!==null) && qtdTotal!==soma;
    if(divergente) pendencias.push("o total falado diverge da soma dos lotes");
    return {referencia, embalagem, custoCaixa, linhas, pendencias, produto, qtdTotal, divergente};
  }

  return Object.freeze({descrever});
})();
if (typeof module !== "undefined") module.exports = FalaEntrega;
