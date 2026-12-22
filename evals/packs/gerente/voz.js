// O navegador decodifica o arquivo e envia apenas PCM mono, sem metadados.
async function mono16(arquivo) {
  if (!arquivo.size || arquivo.size > 6000000) throw Error("Use um arquivo de até 6 MB.");
  const contexto = new OfflineAudioContext(1, 1, 16000);
  const som = await contexto.decodeAudioData(await arquivo.arrayBuffer());
  if (som.duration > 30 || som.duration < .25) throw Error("Use um áudio de 1 a 30 segundos.");
  const canais = Array.from({length:som.numberOfChannels}, (_, n) => som.getChannelData(n));
  const pcm = new DataView(new ArrayBuffer(som.length * 2));
  for (let i = 0; i < som.length; i++) {
    const amostra = canais.reduce((soma, canal) => soma + canal[i], 0) / canais.length;
    pcm.setInt16(i * 2, Math.round(Math.min(1, Math.max(-1, amostra)) * 32767), true);
  }
  return pcm.buffer;
}

function configurarVoz({voz, sons, livre}, receber, avisar, cliente=false, podeInteragir=()=>true) {
  const el = id => document.getElementById(id);
  const botao = el("gravar"), titulo = el("acaoVoz"), dica = el("dica");
  if (!voz) {
    botao.hidden = el("arquivo").hidden = true;
    titulo.textContent = cliente ? "Pedir por escrito" : "Atualizar por escrito";
    dica.textContent = livre ? "Escreva do seu jeito. A interpretação é local." :
      "Use o texto ou cole uma transcrição. Modelo de voz desligado.";
    return;
  }
  let gravador, tempo, contador;
  const exemplo = new Audio();
  const travar = ocupado => {
    for (const id of ["gravar","arquivo","enviar","frase","testar","ouvir","tipoExemplo"]) {
      el(id).disabled = ocupado;
    }
    document.querySelectorAll("[data-frase],nav button,#esclarecer button,#esclarecer input,.opcoes button:not(.reconectar)")
      .forEach(b => b.disabled = ocupado);
  };
  function pronto() {
    travar(!podeInteragir());
    botao.classList.remove("ativo");
    botao.setAttribute("aria-label","Gravar áudio");
    titulo.textContent = livre ? "Fale do seu jeito" : cliente ? "Fale seu pedido" : "Gravar uma mudança";
    dica.textContent = livre ? "Toque para falar e de novo para terminar." :
      cliente ? "Diga o produto e a quantidade." : "Fale o nome do produto e o que mudou.";
  }
  async function transcrever(arquivo, amostra=false) {
    exemplo.pause();
    travar(true);
    titulo.textContent = "Transcrevendo…";
    dica.textContent = "O áudio fica neste computador.";
    try {
      const pcm = await mono16(arquivo);
      const r = await fetch("/audio", {method:"POST",body:pcm,
        headers:{"Content-Type":"application/octet-stream"}});
      const dados = await r.json();
      if (!r.ok) throw Error(dados.erro);
      titulo.textContent = "Conferindo a fala…";
      await receber(dados.texto,amostra);
    } catch (e) {
      avisar(e instanceof DOMException ? "Não consegui ler o áudio. Tente WAV ou digite a frase." : e.message);
    } finally { pronto(); }
  }
  el("arquivo").onclick = () => el("anexo").click();
  el("anexo").onchange = e => {
    const arquivo = e.target.files[0];
    e.target.value = "";
    if (arquivo) transcrever(arquivo);
  };
  botao.onclick = async () => {
    if (gravador?.state === "recording") { botao.disabled = true; gravador.stop(); return; }
    exemplo.pause();
    travar(true);
    let fluxo;
    try {
      fluxo = await navigator.mediaDevices.getUserMedia({audio:true});
      gravador = new MediaRecorder(fluxo);
      const partes = [];
      gravador.ondataavailable = e => partes.push(e.data);
      gravador.onstop = () => {
        clearInterval(tempo);
        fluxo.getTracks().forEach(t => t.stop());
        botao.classList.remove("ativo");
        transcrever(new Blob(partes, {type:gravador.mimeType}));
      };
      gravador.start();
      botao.disabled = false;
      botao.classList.add("ativo");
      botao.setAttribute("aria-label","Parar gravação");
      titulo.textContent = "Toque para parar";
      contador = 0;
      dica.textContent = "Gravando…";
      tempo = setInterval(() => {
        dica.textContent = "Gravando · " + (++contador) + " s";
        if (contador >= 29 && gravador.state === "recording") {
          botao.disabled = true;
          gravador.stop();
        }
      },1000);
    } catch {
      fluxo?.getTracks().forEach(t => t.stop());
      pronto();
      avisar("Microfone indisponível. Escolha um arquivo ou digite a frase.");
    }
  };
  pronto();
  if (!sons.length) return;
  el("amostras").hidden = false;
  if (livre && !el("testar").hasAttribute("data-conversa")) el("testar").textContent = "Testar voz";
  el("onda").innerHTML = Array.from({length:45},(_,i) =>
    '<i class="barra' + Math.round(Math.abs(Math.sin(i*1.6)*Math.cos(i*.23))*5) + '"></i>').join("");
  const selecionar = () => { exemplo.src = sons[el("tipoExemplo").selectedIndex]; };
  if (sons.length < 2) el("tipoExemplo").remove(1);
  selecionar();
  el("tipoExemplo").onchange = selecionar;
  el("ouvir").onclick = () => {
    if (exemplo.paused) exemplo.play().catch(() => avisar("Exemplo indisponível."));
    else exemplo.pause();
  };
  exemplo.onplay = () => el("ouvir").querySelector("use").setAttribute("href","#pausa");
  exemplo.onpause = () => el("ouvir").querySelector("use").setAttribute("href","#play");
  el("testar").onclick = async () => {
    travar(true);
    try { await transcrever(await (await fetch(exemplo.src)).blob(),true); }
    catch { pronto(); avisar("Não consegui carregar o exemplo."); }
  };
}
