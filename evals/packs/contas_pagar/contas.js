// Ensaio local. Todas as cobranças, os destinos e os estados do provedor são fictícios.
const ContasPagar = (() => {
  "use strict";

  const HOJE="2026-12-21";
  const FORNECEDORES=Object.freeze({
    cafe:"Fornecedor de café", embalagens:"Fornecedor de embalagens", copa:"Fornecedor da copa"
  });
  const AMOSTRAS=Object.freeze([
    Object.freeze({fornecedor:"cafe", documento:"FAT-CAFE", vencimento:"2026-12-18",
      original:48000, encargos:640, destino:"DESTINO-CAFE"}),
    Object.freeze({fornecedor:"embalagens", documento:"FAT-EMBALAGENS", vencimento:"2026-12-23",
      fechamento:"2026-12-16", original:16250, encargos:0, destino:"DESTINO-EMBALAGENS"}),
    Object.freeze({fornecedor:"copa", documento:"FAT-COPA", vencimento:"2026-12-26",
      original:8350, encargos:0, destino:"DESTINO-COPA"})
  ]);

  function exigir(ok,mensagem) {
    if(!ok) throw new Error(mensagem);
  }

  function moeda(valor) {
    const partes=/^(\d{1,5})(?:[,.](\d{1,2}))?$/.exec(valor.trim());
    exigir(partes,"Informe em reais, como 83,50.");
    const centavos=Number(partes[1])*100+Number((partes[2] ?? "").padEnd(2,"0"));
    exigir(centavos>0,"O valor informado deve ser maior que zero.");
    return centavos;
  }

  function dia(texto) {
    exigir(/^\d{4}-\d{2}-\d{2}$/.test(texto),"Informe um vencimento válido.");
    const data=new Date(texto+"T00:00:00Z");
    exigir(Number.isFinite(data.valueOf()) && data.toISOString().slice(0,10)===texto,
      "Informe um vencimento válido.");
    return data.valueOf()/86400000;
  }

  function chave({fornecedor,documento}) {
    return fornecedor+":"+documento;
  }

  function abrir() {
    const fonte=new Map(AMOSTRAS.map(a=>[chave(a),Object.freeze({...a,versao:1})]));
    const contas=new Map(), revisoes=new Map(), operacoes=new Map();
    let numero=1;

    function registrar({fornecedor,documento,vencimento,original}) {
      exigir(Object.hasOwn(FORNECEDORES,fornecedor),"Selecione um fornecedor fictício.");
      documento=documento.trim().toUpperCase();
      exigir(/^[A-Z][A-Z0-9-]{2,23}$/.test(documento),"Use uma referência fictícia como FAT-COPA.");
      dia(vencimento);
      exigir(Number.isSafeInteger(original) && original>0 && original<=9999999,
        "Confira o valor original da conta.");
      const id=chave({fornecedor,documento});
      const anterior=contas.get(id);
      if(anterior) {
        exigir(anterior.original===original && anterior.vencimento===vencimento,
          "Essa referência já existe com outros dados. Confira o documento da conta existente.");
        return {...anterior, repetida:true};
      }
      const conta=Object.freeze({id,fornecedor,documento,vencimento,original,moeda:"BRL"});
      contas.set(id,conta);
      return {...conta,repetida:false};
    }

    for(const amostra of AMOSTRAS.slice(0,2)) registrar(amostra);

    function listar() {
      return Array.from(contas.values(),conta=>({
        ...conta, fechamento:fonte.get(conta.id)?.fechamento ?? "",
        dias:dia(conta.vencimento)-dia(HOJE), operacao:operacoes.get(conta.id)
      })).sort((a,b)=>a.vencimento.localeCompare(b.vencimento));
    }

    function revisar(id) {
      const conta=contas.get(id), atual=fonte.get(id);
      exigir(conta,"Conta não registrada.");
      exigir(!operacoes.has(id),"Essa conta já tem uma operação para acompanhar.");
      exigir(atual,"A conta está na agenda. Falta conferir a cobrança na fonte antes de aprovar.");
      exigir(atual.original===conta.original && atual.vencimento===conta.vencimento,
        "O saldo original ou a data divergem da fonte. Confira o documento antes de aprovar.");
      const revisao=Object.freeze({
        id:"REV-"+numero++, conta, versao:atual.versao, destino:atual.destino,
        encargos:atual.encargos, total:atual.original+atual.encargos, moeda:"BRL"
      });
      revisoes.set(id,revisao);
      return revisao;
    }

    function aprovar(id, revisaoId) {
      const operacao=operacoes.get(id);
      if(operacao) {
        exigir(operacao.revisao.id===revisaoId,"Essa conta já tem uma operação para acompanhar.");
        return operacao;
      }
      const revisao=revisoes.get(id);
      exigir(revisao && revisao.id===revisaoId,"Abra a revisão vigente antes de aprovar.");
      exigir(fonte.get(id)?.versao===revisao.versao,
        "O total mudou na fonte. Abra outra revisão antes de aprovar.");
      const nova=Object.freeze({revisao, situacao:"agendada"});
      operacoes.set(id,nova);
      return nova;
    }

    function ajustarEncargos(id) {
      const atual=fonte.get(id);
      exigir(atual && atual.encargos>0 && !operacoes.has(id),
        "A simulação de encargos está disponível para a conta vencida antes do agendamento.");
      fonte.set(id,Object.freeze({...atual, encargos:atual.encargos+110, versao:atual.versao+1}));
    }

    function conferirResultado(id,situacao) {
      const operacao=operacoes.get(id);
      exigir(operacao,"A conta ainda não tem um agendamento.");
      exigir(["incerta","liquidada","falhou"].includes(situacao),
        "Selecione um dos resultados da fonte de teste.");
      if(operacao.situacao===situacao) return operacao;
      exigir(operacao.situacao==="agendada" || operacao.situacao==="incerta",
        "A operação tem um resultado final. Consulte o recibo.");
      const nova=Object.freeze({...operacao,situacao});
      operacoes.set(id,nova);
      return nova;
    }

    return Object.freeze({registrar,listar,revisar,aprovar,ajustarEncargos,conferirResultado});
  }

  return Object.freeze({HOJE,FORNECEDORES,AMOSTRAS,moeda,abrir});
})();
if(typeof module!=="undefined") module.exports=ContasPagar;
