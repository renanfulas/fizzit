// Dados fictícios do ensaio. O mesmo objeto pode ser baixado para editar as duas listas.
const exemplo = (() => {
  const escopo = {conta: "empresa-aaaa", loja: "norte", moeda: "BRL"};
  const item = (id, nome, unidade, centavos, disponivel = true) =>
    ({id, nome, unidade, centavos, disponivel});
  const cafe = item("CF", "Café coado", "Xícara", 500);
  return {
    formato: 1,
    atual: {...escopo, versao: "18", itens: [
      item("P", "Torta pequena", "Unidade", 1250, false),
      item("G", "Torta grande", "Unidade", 2200),
      item("SL", "Suco de laranja", "Copo", 750),
      cafe, item("PQ", "Pão de queijo", "Pacote de 6", 650),
    ]},
    entrada: {...escopo, versao: "19", itens: [
      item("P", "Torta pequena", "Unidade", 1350),
      item("G", "Torta grande", "Unidade", 2450),
      item("BL", "Bolo de limão", "Fatia", 1600),
      item("SL", "Suco de laranja", "Copo", null),
      cafe,
    ]},
  };
})();
if (typeof module !== "undefined") module.exports = exemplo;
