# Vempra — agenda online para pequenos negócios

O Vempra dá a barbearias, salões, clínicas e estúdios uma **página de agendamento** própria
(`/agendar/<seu-negocio>`) onde o cliente escolhe serviço, profissional, dia e horário e marca sozinho,
e um **painel** onde o dono e a equipe acompanham a agenda, lançam agendamentos feitos por telefone ou no
balcão e configuram serviços, horários e equipe. Um atendimento automático pelo WhatsApp (Evolution API)
continua disponível como canal opcional.

- Produção: https://vempra.177-153-203-15.sslip.io (demonstração: `/agendar/demonstracao`)
- Implantação e manutenção: [docs/deployment.md](docs/deployment.md)
- Arquitetura e decisões: [docs/architecture.md](docs/architecture.md)

[![CI](https://github.com/wadson2005/whatsapp-saas/actions/workflows/ci.yml/badge.svg)](https://github.com/wadson2005/whatsapp-saas/actions/workflows/ci.yml)

## O que o sistema faz

**Para o cliente final** (sem conta, sem aplicativo)
- Escolhe serviço (com duração e preço), profissional ou "sem preferência", dia e horário. Só aparecem horários
  realmente livres: expediente, almoço, folgas, intervalo entre atendimentos e agenda de cada profissional.
- Recebe um link pessoal para **remarcar ou cancelar** sozinho (assinado com HMAC, sem senha). Com e-mail
  informado e o envio configurado, recebe confirmação e lembrete.

**Para o dono e a equipe** (painel em `/admin`)
- Cadastro guiado: conta → estabelecimento → serviços → horários → abrir agenda (exige ao menos um serviço).
  Link da página para copiar ou compartilhar no WhatsApp.
- Agenda por dia (hoje, próximos, anteriores), filtros, mudança de situação, **novo agendamento** e
  **remarcação** pelo painel com as mesmas regras de conflito.
- Serviços, profissionais (cada um atende um cliente por vez), horários com almoço e folgas por data, clientes,
  usuários do painel com papéis `admin` e `operador`, métricas, insights e clientes inativos.
- Pausar a agenda online a qualquer momento.

**Plataforma**
- Multiempresa com isolamento por `empresa_id` em todas as consultas; usuários do painel só veem a própria empresa.
- Conflitos de horário verificados duas vezes, com trava por empresa na gravação (dois clientes clicando no
  mesmo horário: um recebe "esse horário acabou de ficar indisponível").
- Opcionais: WhatsApp (Evolution API), Redis, e-mail (Resend), camada de IA (OpenAI).

## Tecnologias

| Camada | Tecnologia |
|---|---|
| Aplicação | Python 3.12, FastAPI, Uvicorn, SQLAlchemy 2.0 |
| Interface | Jinja2 renderizado no servidor + Bootstrap 5 (sem build de frontend) |
| Banco | PostgreSQL 16 (produção), SQLite (testes) |
| Opcionais | Redis, Evolution API (WhatsApp), Resend (e-mail), OpenAI |
| Produção | nginx + systemd + Let's Encrypt numa VPS Ubuntu 24.04 |
| Qualidade | pytest, ruff, GitHub Actions |

## Estrutura

```
bot-app/
├── main.py           # app FastAPI: landing, onboarding, health checks, webhook do WhatsApp
├── publico.py        # página pública de agendamento e link de autoatendimento do cliente
├── admin.py          # painel administrativo
├── conversa.py       # fluxo de conversa do WhatsApp
├── core/             # configuração, banco, modelos, schema, cache, segurança
├── services/         # regras de negócio (agenda, notificações, lembretes, métricas...)
├── integrations/     # Evolution API, Resend, Meta
├── ai/               # interpretação de linguagem natural (opcional)
├── scripts/          # criar_tabelas, seed (página de demonstração)
├── templates/ static/
└── tests/
deploy/               # unit systemd, site nginx, preparação do servidor e publicação
docs/                 # arquitetura e implantação
evolution/            # docker-compose da Evolution API (só se for usar WhatsApp)
```

## Executar localmente

Requer Python 3.12+. PostgreSQL é opcional localmente (SQLite funciona).

```bash
cd bot-app
python -m venv .venv && source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env    # preencha DATABASE_URL, PUBLIC_BASE_URL, ADMIN_PASSWORD e SESSION_SECRET_KEY
python -m scripts.criar_tabelas
python -m scripts.seed  # opcional: cria /agendar/demonstracao
uvicorn main:app --reload
```

Abra `http://localhost:8000`. Exemplo de `.env` mínimo com SQLite:

```
DATABASE_URL=sqlite:///./vempra.db
PUBLIC_BASE_URL=http://localhost:8000
ADMIN_PASSWORD=<gere com: openssl rand -base64 18>
SESSION_SECRET_KEY=<gere com: openssl rand -hex 32>
```

O cookie de sessão é `Secure`: o login do painel exige HTTPS fora do `localhost`.

### Variáveis de ambiente

Todas estão comentadas em [bot-app/.env.example](bot-app/.env.example).

| Variável | Obrigatória | Para quê |
|---|---|---|
| `DATABASE_URL` | sim | `postgresql://...` ou `sqlite:///...` |
| `PUBLIC_BASE_URL` | sim | Endereço público, usado nos links enviados a clientes |
| `ADMIN_USERNAME` / `ADMIN_PASSWORD` | sim | Superadmin da plataforma (senha fraca é recusada na inicialização) |
| `SESSION_SECRET_KEY` | sim | Assina sessões e os links de autoatendimento; trocar invalida ambos |
| `REDIS_URL` | não | Sem ele, o estado fica na memória do processo (use um único worker) |
| `EVOLUTION_API_KEY` + `WEBHOOK_SECRET` | não | Os dois juntos ligam o canal WhatsApp |
| `RESEND_API_KEY`, `EMAIL_FROM_*` | não | E-mails de confirmação, lembrete e recuperação de senha |
| `AI_ENABLED`, `AI_*` | não | Camada de IA da conversa no WhatsApp |

### Banco e migrations

Não há ferramenta de migration: `core/schema.py` (`ensure_schema`) roda a cada inicialização e de forma
idempotente cria tabelas, acrescenta colunas novas e cria índices. Para mudar o schema, altere o modelo em
`core/models.py` e acrescente a coluna em `ensure_schema`. `python -m scripts.criar_tabelas` roda o mesmo
processo sem subir o servidor.

### Testes

```bash
pip install -r bot-app/requirements-dev.txt
pytest                # na raiz (config em pyproject.toml)
ruff check bot-app
```

Os testes usam SQLite temporário e simulam Redis, Evolution e e-mail; rodam no GitHub Actions a cada push.

## Implantação e atualização

Resumo (detalhes, particularidades da VPS, backup e recuperação em [docs/deployment.md](docs/deployment.md)):

```bash
# uma vez, no servidor (como root), com os arquivos de deploy/ copiados:
bash setup-servidor.sh vempra.seu-dominio.com

# a cada versão, da sua máquina, com o código commitado:
deploy/publicar.sh root@IP-DO-SERVIDOR
```

`publicar.sh` instala a versão em uma pasta nova, troca o link `current`, reinicia o serviço, confere
`/readyz` e volta para a versão anterior se a verificação falhar.

## Rotas principais

| Rota | Descrição |
|---|---|
| `/` | Apresentação do produto |
| `/onboarding` | Criação de conta |
| `/agendar/{slug}` | Página de agendamento do estabelecimento |
| `/agendamento/{token}` | Link do cliente: ver, remarcar, cancelar |
| `/admin/...` | Painel (agenda, serviços, profissionais, horários, clientes, usuários, métricas) |
| `/healthz`, `/readyz` | Saúde do processo e do banco |
| `/webhook` | Mensagens do WhatsApp (404 quando o canal está desligado) |

## Limitações conhecidas

- Profissionais compartilham o horário do estabelecimento e fazem todos os serviços (sem escala individual).
- Sem cobrança/assinatura integrada.
- E-mails só saem com `RESEND_API_KEY` configurada; sem isso, confirmações ficam só na tela.
- O fluxo de conversa do WhatsApp escolhe o profissional automaticamente (sem perguntar ao cliente).

## Sobre o desenvolvimento deste projeto

Este projeto foi desenvolvido com apoio de ferramentas de IA (Claude) como assistente de codificação. A IA foi usada para acelerar a escrita de código e sugerir implementações; cada sugestão foi pesquisada e validada por mim antes de ser aceita, da mesma forma como eu usaria documentação oficial ou Stack Overflow — como parte do processo de aprendizado, não como substituto do entendimento técnico. Entendo a arquitetura, as decisões de design e o funcionamento do código deste repositório, e estou apto a explicá-lo e estendê-lo.

## Licença

Distribuído sob a licença MIT. Veja [LICENSE](LICENSE) para o texto completo.
