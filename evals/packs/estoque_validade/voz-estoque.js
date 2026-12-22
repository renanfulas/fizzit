"use strict";

(async function iniciarVozDosLotes() {
  const id = nome => document.getElementById(nome);
  if (window.location.protocol==="file:") return;
  try {
    const r=await fetch("/estado");
    if(!r.ok || !(await r.json()).voz) return;
  } catch {
    return;
  }

  const gravar=id("gravar-lote"), anexar=id("anexar-lote"), arquivo=id("arquivo-lote");
  const status=id("voz-lote"), texto=id("fala"), preencher=id("interpretar");
  let gravador=null, limite=null, ocupado=false;
  anexar.hidden=false;
  gravar.hidden=!navigator.mediaDevices?.getUserMedia || typeof MediaRecorder==="undefined";

  function bloquear(valor) {
    ocupado=valor;
    anexar.disabled=valor;
    preencher.disabled=valor;
    gravar.disabled=valor;
  }

  async function transcrever(dados) {
    bloquear(true);
    status.textContent="Transcrevendo no computador…";
    try {
      const pcm=await mono16(dados);
      const r=await fetch("/audio",{
        method:"POST",headers:{"Content-Type":"application/octet-stream"},body:pcm
      });
      const saida=await r.json();
      if(!r.ok) throw Error(saida.erro || "Não consegui transcrever esta fala.");
      texto.value=saida.texto;
      bloquear(false);
      preencher.click();
      status.textContent="Áudio transcrito. Confira os campos preenchidos.";
    } catch(erro) {
      status.textContent=erro instanceof DOMException ?
        "Não consegui ler o áudio. Tente um WAV ou digite a descrição." : erro.message;
    } finally {
      bloquear(false);
    }
  }

  anexar.onclick=()=>arquivo.click();
  arquivo.onchange=()=>{
    const escolhido=arquivo.files[0];
    arquivo.value="";
    if(escolhido && !ocupado) transcrever(escolhido);
  };

  gravar.onclick=async()=>{
    if(gravador?.state==="recording") {
      gravador.stop();
      return;
    }
    if(ocupado) return;
    bloquear(true);
    let fluxo;
    try {
      fluxo=await navigator.mediaDevices.getUserMedia({audio:true});
      gravador=new MediaRecorder(fluxo);
      const pedacos=[];
      gravador.ondataavailable=e=>pedacos.push(e.data);
      gravador.onstop=()=>{
        clearTimeout(limite);
        fluxo.getTracks().forEach(pista=>pista.stop());
        gravar.textContent="Gravar entrega";
        transcrever(new Blob(pedacos,{type:gravador.mimeType}));
      };
      gravador.start();
      limite=setTimeout(()=>{if(gravador.state==="recording") gravador.stop();},29000);
      gravar.disabled=false;
      gravar.textContent="Enviar gravação";
      status.textContent="Gravando. Toque novamente para enviar.";
    } catch {
      fluxo?.getTracks().forEach(pista=>pista.stop());
      status.textContent="Não consegui abrir o microfone. Anexe um áudio ou digite a descrição.";
      bloquear(false);
    }
  };
})();
