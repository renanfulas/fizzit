# Agenda de contas a pagar

Abra **Contas a pagar** na página inicial do [ensaio integrado](../loja_cliente/README.md).
A data da simulação é 21/12/2026. Os fornecedores, destinos e retornos da fonte são fictícios.
As contas e operações ficam na memória da aba.

1. A agenda inicial tem uma conta em atraso e uma fatura com vencimento em 23/12.
   A fatura também mostra a data de fechamento de 16/12, conforme a fonte simulada.
2. Abra **Revisar FAT-CAFE**. Confira R$ 480,00 originais, R$ 6,40 de encargos e
   o total de R$ 486,40, junto ao fornecedor e ao destino fictício.
3. Em **Testar mudança de valor na fonte**, simule a atualização dos encargos.
   A revisão de R$ 486,40 perde a validade. Abra de novo e confira R$ 487,50.
4. Toque em **Aprovar agendamento simulado**. Em **Testar retorno da fonte fictícia**,
   simule um resultado incerto. A conta fica disponível para conferência, com o
   agendamento original registrado. Confira uma liquidação fictícia para ver o
   recibo final. Um segundo toque na mesma aprovação aponta para a mesma revisão.
5. Use **Usar exemplo** para preencher FAT-COPA e registre a conta. Reenvie a
   mesma referência para conferir que a agenda mantém uma única conta.

Ao registrar outra referência fictícia, a agenda mostra o vencimento. A aprovação
depende de uma cobrança correspondente, com o valor original e a data conferidos
na fonte simulada. A agenda calcula as contas para revisão na data do ensaio.

O fluxo prepara decisões de interface para contas a pagar. A implementação de
produção depende de fontes, permissões e contratos próprios, com autorização
vigente a cada efeito e reconciliação pela fonte do pagamento (ADR-50 e ADR-68).
O ensaio só organiza e compara dados e retornos fictícios. Ele não captura boletos,
cartões, credenciais ou envia pagamentos.

```sh
node --test evals/packs/contas_pagar/contas.test.js
```
