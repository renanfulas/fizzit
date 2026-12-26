# evals/packs

Casos de eval dos packs, um diretório por segmento (`restaurante/`).

As demais pastas são um **ensaio local com telas** (loja do cliente, gerente, estoque, campanha e
relatório), aceito como protótipo descartável para demonstração. Vale para elas:

- dados fictícios, só em `127.0.0.1`, sem efeito real: nada de pedido, pagamento ou envio de verdade;
- nenhum código de produção importa daqui, e nada daqui vira base do kernel, de um pack ou do
  console sem cartão próprio;
- as telas de aprovação mostram tudo o que será aplicado;
- os testes Python rodam no CI; os de Node, só à mão: `node --test evals/packs/*/*.test.js`.

Comando principal: `python -m evals.packs.loja_cliente`. Detalhe no `README.md` de cada pasta.
