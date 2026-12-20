# Vempra — agenda online para pequenos negócios

O Vempra dá a barbearias, salões, clínicas e estúdios uma **página de agendamento** própria
(`/agendar/<seu-negocio>`) onde o cliente escolhe serviço, profissional, dia e horário e marca sozinho,
e um **painel** onde o dono e a equipe acompanham a agenda, lançam agendamentos feitos por telefone ou no
balcão e configuram serviços, horários e equipe.

- Produção: https://vempra.wadson.studio (demonstração: `/agendar/demonstracao`)
- Implantação e manutenção: [docs/deployment.md](docs/deployment.md)
- Arquitetura e decisões: [docs/architecture.md](docs/architecture.md)

[![CI](https://github.com/wadson2005/vempra/actions/workflows/ci.yml/badge.svg)](https://github.com/wadson2005/vempra/actions/workflows/ci.yml)

## O que o sistema faz

**Para o cliente final** (sem conta, sem aplicativo)
- Escolhe serviço (com duração e preço), profissional ou "sem preferência", dia e horário. Só aparecem horários
  realmente livres: expediente, almoço, folgas, intervalo entre atendimentos e agenda de cada profissional.
- Recebe um link pessoal para **remarcar ou cancelar** sozinho (assinado com HMAC, sem senha). Com e-mail
  informado e o envio configurado, recebe confirmação e lembrete, com os botões "Confirmo" e "Não vou conseguir
  ir" (este cancela e libera o horário).
- Pode **adicionar o horário à agenda do celular** (Google Agenda ou arquivo `.ics`), que avisa 2 horas antes.
- Pelo link do convite, **marca de novo com um toque**: a página sugere horários parecidos com os de costume (dia
  da semana, turno e profissional). Todo convite por e-mail traz um link para sair da lista.

**Para o dono e a equipe** (painel em `/admin`)
- Cadastro guiado: conta → estabelecimento → serviços → horários → abrir agenda (exige ao menos um serviço).
  Link da página para copiar ou compartilhar no WhatsApp.
- Agenda por dia (hoje, próximos, anteriores), filtros, mudança de situação, **novo agendamento** e
  **remarcação** pelo painel com as mesmas regras de conflito.
- **Baixa automática**: ninguém precisa marcar quem compareceu. À meia-noite, todo atendimento do dia sem falta
  marcada vira "Concluído". A equipe só marca a falta: pelo botão "Faltou" na agenda ("Marcar faltas") ou pelo
  link "Faltou" do **resumo do dia**, que o dono recebe por e-mail depois do fechamento, sem precisar de login.
- **Quem deve voltar**: pelo ritmo de cada cliente (ou pelo ciclo do serviço), lista quem passou da hora de
  voltar, com o valor em jogo e o botão "Convidar pelo WhatsApp", que abre a mensagem pronta para a pessoa enviar.
  **Convites automáticos por e-mail** (opcionais): no máximo dois por ciclo para quem passou da hora e, quando um
  horário é cancelado com menos de 48 horas, a vaga oferecida a até 5 clientes que estão para voltar.
  O Início mostra quantos clientes **voltaram pelo convite** e quanto isso rendeu.
- Serviços, profissionais (cada um atende um cliente por vez), horários com almoço e folgas por data, clientes,
  usuários do painel com papéis `admin` e `operador`, métricas, insights e clientes inativos.
- Pausar a agenda online a qualquer momento.
- Painel e página de agendamento **instaláveis no celular** (PWA), com página própria quando falta internet.
- **Assinatura**: teste grátis de 14 dias e plano único mensal; pagamentos registrados pelo superadmin.

**Plataforma**
- Multiempresa com isolamento por `empresa_id` em todas as consultas; usuários do painel só veem a própria empresa.
- Conflitos de horário verificados duas vezes, com trava por empresa na gravação (dois clientes clicando no
  mesmo horário: um recebe "esse horário acabou de ficar indisponível").
- Opcional: e-mail (Resend) para confirmações, lembretes e recuperação de senha.

## Tecnologias

| Camada | Tecnologia |
|---|---|
| Aplicação | Python 3.12, FastAPI, Uvicorn, SQLAlchemy 2.0 |
| Interface | Jinja2 renderizado no servidor + Bootstrap 5 (sem build de frontend) |
| Banco | PostgreSQL 16 (produção), SQLite (testes) |
| E-mail (opcional) | Resend |
| Produção | nginx + systemd + Let's Encrypt numa VPS Ubuntu 24.04 |
| Qualidade | pytest, ruff, GitHub Actions |

## Estrutura

```
bot-app/
├── main.py           # app FastAPI: landing, onboarding, health checks, loop de lembretes
├── publico.py        # página pública de agendamento e link de autoatendimento do cliente
├── admin.py          # painel administrativo
├── core/             # configuração, banco, modelos, schema, segurança, limite de tentativas
├── services/         # regras de negócio (agenda, notificações, lembretes, métricas...)
├── integrations/     # envio de e-mail (Resend)
├── scripts/          # criar_tabelas, seed (página de demonstração)
├── templates/ static/
└── tests/
deploy/               # unit systemd, site nginx, preparação do servidor e publicação
docs/                 # arquitetura e implantação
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
| `RESEND_API_KEY`, `EMAIL_FROM_*` | não | E-mails de confirmação, lembrete e recuperação de senha |
| `LEMBRETE_*` | não | Antecedência e frequência dos lembretes (depois editáveis no painel) |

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

Os testes usam SQLite temporário e simulam o envio de e-mail; rodam no GitHub Actions a cada push.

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
| `/admin/...` | Painel (agenda, serviços, profissionais, horários, clientes, usuários, métricas, assinatura) |
| `/painel.webmanifest`, `/sw.js`, `/offline` | Instalação como aplicativo e página sem conexão |
| `/healthz`, `/readyz` | Saúde do processo e do banco |

## Limitações conhecidas

- Profissionais compartilham o horário do estabelecimento e fazem todos os serviços (sem escala individual).
- Pagamento da assinatura ainda sem integração: o superadmin registra os pagamentos recebidos.
- E-mails só saem com `RESEND_API_KEY` configurada; sem isso, confirmações ficam só na tela.
- O limite de tentativas de login fica na memória do processo: o serviço deve rodar com um único worker.

## Sobre o desenvolvimento deste projeto

Este projeto foi desenvolvido com apoio de ferramentas de IA (Claude) como assistente de codificação. A IA foi usada para acelerar a escrita de código e sugerir implementações; cada sugestão foi pesquisada e validada por mim antes de ser aceita, da mesma forma como eu usaria documentação oficial ou Stack Overflow — como parte do processo de aprendizado, não como substituto do entendimento técnico. Entendo a arquitetura, as decisões de design e o funcionamento do código deste repositório, e estou apto a explicá-lo e estendê-lo.

## Licença

Distribuído sob a licença MIT. Veja [LICENSE](LICENSE) para o texto completo.
