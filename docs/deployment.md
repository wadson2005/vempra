# Deploy em produção

Guia de referência para colocar o projeto no ar em uma VPS Linux. Ajuste caminhos, usuário e domínio para o seu ambiente — os valores usados aqui (`/opt/whatsapp-saas`, usuário `deploy`, `your-domain.example.com`) são placeholders.

## Visão geral da infraestrutura

```
Internet → Caddy (proxy reverso, TLS automático) → bot-app (Docker, porta 8000)
                                                          │
                                              PostgreSQL + Redis + Evolution API
                                              (evolution/docker-compose.yml)
```

- `evolution/docker-compose.yml` sobe PostgreSQL 16 (`127.0.0.1:5432`), Redis 7 (`127.0.0.1:6379`) e a Evolution API (`127.0.0.1:8080`) — nenhum desses serviços fica exposto publicamente.
- `bot-app/docker-compose.yml` sobe o container da aplicação em modo `network_mode: host`, escutando só em `127.0.0.1:8000` — o acesso público é exclusivamente pelo Caddy (HTTPS).
- O [Caddyfile](../Caddyfile) encaminha o domínio público para o bot (`localhost:8000`) — é por ele que chegam o webhook da Evolution API (`PUBLIC_BASE_URL/webhook`), o painel e o onboarding. A Evolution API continua só em `127.0.0.1:8080`, acessada pelo bot via localhost.
- Todos os containers usam `restart: always`: quem garante que tudo volta depois de um reboot é o **serviço do Docker habilitado no boot** (passo 3). [bot-app.service](../bot-app.service) é um template opcional de unit file systemd — não é necessário com essa configuração.

## Pré-requisitos no servidor

- Docker + Docker Compose, com o serviço `docker` habilitado no boot
- Um domínio apontando para o IP do servidor (para o Caddy emitir certificado TLS automaticamente)

## Passo a passo

### 1. Subir a infraestrutura de apoio

```bash
cd evolution
cp .env.example .env   # preencha POSTGRES_USER, POSTGRES_PASSWORD, EVOLUTION_API_KEY, etc.
docker compose up -d
```

### 2. Configurar e subir o bot

```bash
cd bot-app
cp .env.example .env
# preencha DATABASE_URL, REDIS_URL, EVOLUTION_API_KEY, PUBLIC_BASE_URL, WEBHOOK_SECRET, ADMIN_PASSWORD e SESSION_SECRET_KEY

docker compose up --build -d   # o schema é criado/atualizado sozinho na inicialização
```

O healthcheck do container (`/readyz`) só considera o serviço saudável depois de validar a conexão com PostgreSQL e Redis.

`PUBLIC_BASE_URL` precisa ser o domínio público real (o mesmo do Caddy, passo 4) — é ela que a aplicação usa para dizer à Evolution API para onde mandar o webhook ao criar uma instância, seja pelo cadastro de empresa self-service (`/admin/empresas/cadastrar`) ou pelo painel (`/admin/empresas/nova`, `/admin/empresas/{id}/conectar`). Se o domínio ainda não estiver resolvendo/com TLS válido quando alguém cadastrar a empresa, a instância é criada mas as mensagens não chegam até o domínio ficar no ar.

### 3. Garantir que tudo volta depois de um reboot

```bash
sudo systemctl enable --now docker.socket docker
systemctl is-enabled docker   # precisa responder "enabled"
```

Sem isso, um reboot do servidor (ex.: atualização de kernel) deixa o Docker parado e, com ele, bot, Evolution API, PostgreSQL e Redis — os containers só voltam quando o daemon sobe.

### 4. Configurar o proxy reverso

```bash
sudo cp Caddyfile /etc/caddy/Caddyfile
# troque your-domain.example.com pelo domínio real
sudo systemctl reload caddy
```

## Variáveis obrigatórias

Ver a lista completa em [bot-app/.env.example](../bot-app/.env.example) e na seção "Variáveis de ambiente" do [README](../README.md). As que impedem a aplicação de subir se ausentes ou fracas: `DATABASE_URL`, `REDIS_URL`, `EVOLUTION_API_KEY`, `PUBLIC_BASE_URL`, `WEBHOOK_SECRET`, `ADMIN_PASSWORD`, `SESSION_SECRET_KEY`. As credenciais da Meta (`META_TOKEN`, `META_PHONE_NUMBER_ID`) são opcionais — o envio de mensagens é feito pela Evolution API.

> **Atualizando uma instalação existente:** `PUBLIC_BASE_URL` e `WEBHOOK_SECRET` são variáveis novas — se o processo já estava rodando antes dessa mudança, adicione as duas ao `.env` antes de reiniciar, senão a aplicação não sobe (falha de validação na inicialização, igual às outras variáveis obrigatórias).
>
> **`WEBHOOK_SECRET` especificamente:** `POST /webhook` passou a exigir `?token=<WEBHOOK_SECRET>` na URL (proteção contra qualquer um forjar mensagens de qualquer empresa). Esse token só é embutido na URL do webhook no momento em que a instância é **criada** na Evolution API (onboarding ou "Nova empresa" no painel). Empresas cadastradas **antes** dessa mudança têm o webhook configurado na Evolution API com a URL antiga, sem token — depois do deploy, o bot vai parar de responder para elas (toda mensagem cai em 401) até o webhook dessa instância ser reconfigurado manualmente na Evolution API (Manager UI ou API) apontando para `PUBLIC_BASE_URL/webhook?token=<WEBHOOK_SECRET>`.

> **Trocar o `WEBHOOK_SECRET`** (ex.: suspeita de vazamento): altere o valor no `.env` do bot e recrie o container (`docker compose up -d`). Instâncias já criadas continuam com a URL antiga até terem o webhook reconfigurado na Evolution API (mesmo procedimento do parágrafo acima). O token aparece mascarado (`token=***`) no log de acesso do bot.

## Lembretes de agendamento

Cada empresa ativa em `/admin/configurar-bot/lembretes` se quer lembrete por e-mail — ver [docs/architecture.md](architecture.md#lembretes-de-agendamento-e-mail). Basta configurar `RESEND_API_KEY`/`EMAIL_FROM_ENDERECO` (ver [Resend](https://resend.com)) — não exige nenhum cadastro prévio de template.

> O canal WhatsApp (que exigia um template aprovado no Meta Business Manager) foi removido temporariamente — ver `docs/architecture.md`.

## Comandos úteis

```bash
# Status dos containers de infraestrutura
cd evolution && docker compose ps

# Logs da Evolution API
cd evolution && docker compose logs evolution-api --tail=80

# Logs do bot
cd bot-app && docker compose logs -f

# Atualizar o bot para o código mais recente
git pull --ff-only && cd bot-app && docker compose up -d --build

# Backup do banco do bot (rode a partir de evolution/, que tem o .env com POSTGRES_USER)
set -a && . ./.env && set +a
docker exec stack-postgres pg_dump -U "$POSTGRES_USER" -d botdb | gzip > ~/backups/botdb_$(date +%Y%m%d_%H%M%S).sql.gz

# Pausar ou retomar a empresa de teste (scripts/seed.py)
cd bot-app && python -m scripts.pausar
cd bot-app && python -m scripts.retomar
```

## Checklist antes de ir para produção

- [ ] `ADMIN_PASSWORD`, `SESSION_SECRET_KEY` e `WEBHOOK_SECRET` gerados com valores fortes (não os exemplos do `.env.example`).
- [ ] `PUBLIC_BASE_URL` configurado com o domínio público real e o Caddy já respondendo nele — necessário antes de cadastrar a primeira empresa (`/admin/empresas/cadastrar` ou `/admin/empresas/nova`).
- [ ] `DATABASE_URL` apontando para PostgreSQL (não SQLite) — o schema é compatível com os dois, mas SQLite não é recomendado para múltiplos workers/produção.
- [ ] `RESEND_API_KEY`/`EMAIL_FROM_ENDERECO` configurados, se for usar lembrete por e-mail.
- [ ] Postgres e Redis expostos apenas em `127.0.0.1` (não publicamente).
- [ ] `docker compose up --build` executado após qualquer mudança de código ou de estrutura de pastas — a imagem precisa ser reconstruída.
- [ ] `/readyz` retornando `200` antes de apontar o domínio/tráfego real para o serviço.
- [ ] Backup periódico do PostgreSQL configurado (não incluso neste repositório).

## Bootstrap de schema em bancos já existentes

`core/schema.py` roda automaticamente no startup da aplicação (`ensure_schema()`) e é idempotente: cria tabelas que não existem e adiciona colunas novas em tabelas já existentes, sem exigir um framework de migration. Isso significa que atualizar o código e reiniciar o serviço já aplica mudanças de schema pendentes — não há passo manual de migration a rodar separadamente.
