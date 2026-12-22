// Único ponto de montagem que conhece o arquivo, o exemplo e o download.
function baixarJSON(nome, dados) {
  const blob = new Blob([JSON.stringify(dados, null, 2)], {type: "application/json"});
  const link = document.createElement("a");
  link.href = URL.createObjectURL(blob);
  link.download = nome;
  link.click();
  setTimeout(() => URL.revokeObjectURL(link.href), 1000);
}

montarTela({
  exemplo,
  rotuloSalvar: "Baixar revisão",
  arquivos(abrir) {
    const entrada = document.getElementById("arquivo");
    document.getElementById("baixarExemplo").onclick = () => baixarJSON("exemplo-cardapio.json", exemplo);
    document.getElementById("abrirArquivo").onclick = () => entrada.click();
    entrada.onchange = () => {
      const [arquivo] = entrada.files;
      entrada.value = "";
      if (arquivo) abrir(arquivo);
    };
  },
  async carregar(arquivo) {
    if (!arquivo) return exemplo;
    if (arquivo.size > 1024 * 1024) throw new Error("O lote deve ter até 1 MB.");
    const dados = await arquivo.text();
    try { return JSON.parse(dados); }
    catch { throw new Error("Arquivo inválido. Baixe o exemplo e confira o formato JSON."); }
  },
  async salvar(relatorio) {
    baixarJSON("revisao-cardapio.json", relatorio);
  },
});
