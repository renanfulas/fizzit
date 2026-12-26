# Kit de testes de contrato

`connectors._testing` só deve ser importado por testes de conectores e packs. Produção não usa o
kit.

## Casos do interpretador de eventos

O executor `verificar_contrato` também aceita diretamente os casos publicados por
`contracts.fakes.interpretacao`, sem adapter de tipos nem um segundo monitor de pureza:

```python
from connectors._testing import verificar_contrato
from contracts.fakes.interpretacao import (
    InterpretadorFalso,
    amostras_ficticias,
    casos_de_contrato,
)

verificar_contrato(InterpretadorFalso, casos_de_contrato(amostras_ficticias()))
```

O teste do conector fornece sua própria `AmostrasDoProvedor`: pares de corpo sintético e
`MensagemRecebida` esperada, eventos que devolvem `None`, inválidos com o marcador e corpos
válidos próximos do limite do contrato. As mensagens esperadas são um oráculo escrito pelo
teste; não são calculadas com o mesmo parser que está sendo verificado. Cada caso recebe uma
implementação nova da factory. Os tipos, monitor e limites continuam definidos em `contracts/`.

`tests/test_interpretacao.py` demonstra esse consumo com o fake publicado e outro formato
inteiramente fictício. Também comprova a reprovação, pelo executor compartilhado, de campo
alterado, erro encadeado, tentativa de efeito e tempo persistentemente acima do teto. Os efeitos
são simulados por eventos de auditoria, sem abrir arquivo, socket ou subprocesso; o teste de
lentidão usa relógio determinístico, sem espera real.

Essa suíte demonstra a integração do kit e as amostras exercitadas. Ela não comprova pureza
absoluta, não interrompe parser travado nem libera X0.4, R3, o `bootstrap/` ou a sandbox. As
brechas e a política de medição do monitor estão documentadas em
`contracts/fakes/interpretacao.py`; o conector real ainda precisa fornecer e passar suas amostras.

## Casos de catálogo e nota (F1)

- `contracts.fakes.catalogo.casos_da_fonte()`, para quem implementa `FonteDeCatalogo`. A factory
  devolve um `CenarioDaFonte` com as fontes preparadas no formato do conector
  (`cenario_da_fonte_falsa` é o modelo).
- `contracts.fakes.nota.casos_de_contrato(pedido)`, para quem implementa a nota privada. A factory
  devolve uma `ImplementacaoDeNota`: as duas portas mais os ganchos, armados no cliente falso do
  conector. Quem não busca por chave passa nos casos respondendo `NaoLocalizado(conclusiva=False)`.
- `contracts.fakes.catalogo.casos_de_contrato(escopos)` é de consulta e publicação, que o core
  implementa.

`tests/test_catalogo_contract.py` e `tests/test_nota_contract.py` rodam os casos no fake e mostram
implementações quebradas reprovando. Eles não provam RLS, restauração nem a visibilidade real da
nota no provedor.

## Respostas do provedor nos testes

O kit não grava nem reproduz tráfego HTTP: o cassete saiu pela ADR-112. Teste de conector monta a
resposta do provedor à mão, sintética e com dado fictício (telefone de faixa reservada,
`wamid.ficticio-0001`, e-mail em `example.com`), num cliente falso do próprio conector, sem rede.
Não cole resposta real de sandbox no repositório. Se um ensaio precisar gravar respostas reais
(X0.6), o gravador novo só guarda valor de um vocabulário conhecido e troca o resto por símbolo, e
entra por cartão próprio.

## Suíte reutilizável

O contrato de cada integração fornece seus `VerificacaoContrato` (operação + asserção). Um teste
passa a mesma lista a `verificar_contrato(factory, casos)` para o fake e para cada implementação.
Assim, a implementação quebrada falha pelo mesmo critério. O contrato ChannelTransport v1 já está
publicado em contracts/canal.py; contracts/fakes/canal.py fornece TransporteFalso e
casos_de_contrato(). O teste test_channel_contract.py passa o gancho
`provocar_recusa_transitoria` para exercitar `CASO_DEPOIS_DA_RECUSA` sem rede, além de provar que
uma implementação que ignora a janela de envio falha na mesma suíte. A pasta contracts não
importa o kit: conectores podem passar casos_de_contrato() ao mesmo verificador em seus próprios
testes, usando uma factory da implementação e sem rede.

O contrato `ReconciliadorDeEnvio` v1 também publica `contracts.fakes.reconciliacao.casos_de_contrato`.
O consumidor passa `provocar_falha_de_leitura` ao construir os casos e fornece uma callback que
arma a falha no adaptador sob teste. No fake, use `impl.programar_falha_de_leitura(erro)`; em um
conector, a callback deve armar o cliente falso com o erro de leitura da consulta seguinte. A suíte
exige que a leitura falha resulte em `indeterminado`, sem propagar exceção. O teste
`test_channel_contract.py` exercita essa configuração contra `TransporteReconciliavelFalso`, sem
rede. O conector pode passar os mesmos casos ao `verificar_contrato` com sua própria factory e
cliente falso, garantindo o mesmo aceite para fake e implementação.

Para exercitar o reenvio seguro, também passe `provocar_tempo_esgotado`. A callback arma a
tentativa de envio seguinte para terminar em `ResultadoDesconhecido`; no fake, use
`impl.programar_falha(ResultadoDesconhecido(...), saiu_mesmo_assim=False)`. No conector, arme o
cliente falso com um timeout que representa falha antes de o provedor criar a mensagem. Arme antes
da chamada que envia: ele precisa garantir que o timeout do caso não deixou mensagem no provedor. O executor então lê a situação; só uma leitura confiável e completa que
prove `nao_efetivado` autoriza repetir o mesmo envio com a mesma chave. Timeout ou leitura
`indeterminado` nunca autorizam retry cego. O mesmo teste exige o caso
`reenvia depois de leitura não efetivada` e pode rodar contra o fake e a implementação do conector.
