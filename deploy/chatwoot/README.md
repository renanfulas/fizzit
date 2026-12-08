# Chatwoot de desenvolvimento

Ambiente local da release `v4.20.3` do Chatwoot. PostgreSQL e Redis usam volumes locais; a interface
fica acessível apenas em `http://localhost:3000`.

## Iniciar

Pré-requisito: Docker Desktop com Docker Compose v2 em execução. Na pasta `deploy/chatwoot`, execute:

```powershell
.\start.ps1
```

O script cria `.env` na primeira execução com valores aleatórios para a chave Rails e as senhas locais,
prepara o banco e inicia os serviços. Isso só ocorre se ainda não houver um volume PostgreSQL desta
instalação. Se o volume existir e `.env` estiver ausente, o script para: restaure o `.env` original
para reutilizar os dados. `.env` não deve ser versionado. Crie a primeira conta pelo formulário de
cadastro local; depois, defina `ENABLE_ACCOUNT_SIGNUP=false` em `.env` e recrie Rails e Sidekiq com
`docker compose up -d --force-recreate rails sidekiq` para fechar o cadastro público. Para parar os serviços, use `docker compose down`; os volumes e a conta continuam
guardados. Para apagar também os dados locais, use `docker compose down --volumes` somente quando
quiser descartar deliberadamente essa instalação.

As imagens do Chatwoot, PostgreSQL e Redis estão fixadas por tag e digest. Rails e Sidekiq têm saída
de rede para a instalação local e serviços externos; Postgres e Redis ficam somente na rede interna
de dados. Os três serviços usam `no-new-privileges`; Rails expõe a porta apenas no loopback do host.

As variáveis e seus placeholders ficam em `.env.example`; credenciais reais de provedor nunca entram
neste repositório. Não copie o exemplo diretamente para `.env`: o script rejeita os placeholders e
gera valores aleatórios quando `.env` e o volume PostgreSQL ainda não existem. Se editar `.env`
manualmente, substitua os valores de exemplo antes de iniciar.

## Inbox WhatsApp de teste

Não há inbox nem número configurados. X0.1 iniciou esta instalação local v4.20.3 e concluiu o
onboarding. A API Inbox foi testada com dados sintéticos; a API aceitou mensagens, nota privada,
anexo e atribuição. Não havia sandbox/conta de teste Meta e a entrega de callback não foi verificada.
Quando o acesso for fornecido, crie uma inbox pelo assistente de configuração de WhatsApp no Chatwoot
e use as credenciais de teste da Meta. Mantenha tokens e segredos apenas na instalação local. Não
conecte um número de cliente nem use este ambiente para tráfego real. Veja os resultados e limites
em [`docs/spikes/chatwoot.md`](../../docs/spikes/chatwoot.md).

Versão fixada por escolha para este ambiente: `v4.20.3`, release oficial consultada em 08/12/2026.
Essa versão não foi ensaiada com uma inbox ou número de teste.
