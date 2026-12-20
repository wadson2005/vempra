# Arquitetura

Como as peças do Vempra se encaixam e por que algumas decisões foram tomadas. Para instalar e rodar, veja o
[README](../README.md); para produção, veja [deployment.md](deployment.md).

## Visão geral

Uma aplicação FastAPI (`bot-app/`) com três partes:

- **Site e cadastro** (`main.py`): landing page, criação de conta (`/onboarding`), health checks e o loop de
  lembretes por e-mail.
- **Página pública de agendamento** (`publico.py`): `/agendar/{slug}` para o cliente marcar e
  `/agendamento/{token}` para ele remarcar ou cancelar sozinho.
- **Painel** (`admin.py`, montado em `/admin`): agenda, clientes, serviços, profissionais, horários, usuários e
  indicadores.

As regras de agenda ficam num lugar só (`services/agenda.py`) e são usadas pela página pública e pelo painel.
Os dados ficam no PostgreSQL; o e-mail sai pela API do Resend (`integrations/email_client.py`).

## Caminho de um agendamento

1. O cliente abre `/agendar/{slug}` (o link que o estabelecimento compartilha).
2. Escolhe o serviço, o profissional (ou "sem preferência"), o dia e o horário. Cada passo é um GET com
   parâmetros (`servico`, `profissional`, `data`, `horario`): funciona sem JavaScript e cada passo pode ser
   compartilhado.
3. Os horários oferecidos vêm de `obter_slots_disponiveis`: expediente, almoço, folgas da semana, datas
   bloqueadas, horários já ocupados e o horário atual no fuso da empresa.
4. Ao confirmar (`POST`), `agendar_servico` valida, **trava a linha da empresa** (`SELECT ... FOR UPDATE` no
   PostgreSQL) e valida de novo antes de gravar. Dois clientes disputando o mesmo horário não geram dois
   agendamentos: o segundo só segue depois do primeiro commit e aí já vê o conflito.
5. O cliente recebe a confirmação na tela e, se informou e-mail, por e-mail
   (`services/notificacoes.py`), com o link de autoatendimento.

O painel usa as mesmas funções para lançar (`/admin/agendamentos/novo`) e remarcar agendamentos. Lançado pela
equipe, o agendamento pode ignorar o "horário já passou" (`pelo_painel=True`), mas nunca o conflito.

### Profissionais e grade de horários

- Cada profissional atende um cliente por vez. Uma empresa sem profissionais funciona como agenda única.
- Sem preferência do cliente, o sistema escolhe o profissional menos ocupado do dia.
- Agendamentos sem profissional ocupam a capacidade da agenda.
- O passo da grade acompanha a duração do serviço mais o intervalo, limitado entre 15 e 30 minutos
  (`passo_da_grade`).

### Situações e baixa

Situações em `core/models.STATUS_AGENDAMENTO`: agendado, confirmado, concluído, faltou e cancelado.
`STATUS_ATIVOS` (agendado e confirmado) ocupam o horário, recebem lembrete e podem ser alterados pelo cliente.
A mudança pelo painel passa por `services/agenda.alterar_situacao`: "faltou" e "concluído" só depois do
horário; reativar um cancelado revalida o conflito e limpa `cancelado_em`.

O sistema presume que o cliente compareceu (`services/baixa.py`). A cada volta do laço de fundo,
`concluir_atendimentos_passados` passa a "concluído", com `baixa_automatica = True`, todo atendimento ativo de
um dia anterior no fuso de cada empresa, dentro dos últimos `JANELA_BAIXA_DIAS` (30) dias. Qualquer mudança manual de situação zera a marca. A equipe só registra a
exceção:

- na agenda, período "Marcar faltas" (`services/metricas.filtros_sem_baixa`: ativo, horário já começou, últimos
  30 dias), com o botão "Faltou" em cada linha;
- pelo resumo do dia (`enviar_resumos_do_dia`): depois de `horario_fechamento` e do início do último
  atendimento do dia, uma vez por dia
  (`empresas.resumo_diario_enviado_em`), para empresas com e-mail e `resumo_diario_email` ligado (padrão). Lista
  os atendimentos de hoje que já começaram, cada um com o link `/falta/{token}`;
- o link `/falta/{token}` usa um token HMAC com finalidade própria ("falta"), diferente do link do cliente. O GET
  só mostra a pergunta, porque leitores de e-mail abrem links sozinhos; o POST marca ou desfaz. Vale até 7 dias
  depois do horário (`VALIDADE_LINK_FALTA_DIAS`).

O cliente também ajuda: o lembrete traz "Confirmo" e "Não vou conseguir ir", que abrem a página do agendamento
(`?resposta=`). Confirmar (`POST /agendamento/{token}/confirmar`) muda "agendado" para "confirmado"; "não vou"
abre o cancelamento. A "Taxa de faltas" é faltas sobre (concluídos + faltas) no período: falta não
marcada conta como atendimento.

### Relógio de retorno

`services/retorno.py` calcula, na hora, quem deve voltar. Usa os atendimentos realizados ("concluído", ou ativos de
hoje que já começaram) de serviços com `ciclo_retorno_dias`, agrupados por cliente e serviço. Com 3 visitas ou
mais, o ciclo é a mediana dos intervalos em dias (intervalos de 0 dia não contam), limitada entre 7 e 365; com
menos, o ciclo do serviço. Cliente com horário futuro ativo fica de fora; cada cliente aparece uma vez, pelo
serviço mais atrasado. Grupos: vence em até 6 dias ("em breve"), atrasado até um ciclo, e "muito atrasado" até
`ATRASO_MAXIMO_DIAS` (180) depois do vencimento. O hábito (dia da semana, turno, profissional) é o valor mais
frequente das visitas. O convite pelo WhatsApp é só um link `wa.me` com texto pronto: nada é enviado pelo servidor.
`sugerir_ciclo` propõe um ciclo pelo nome do serviço; `POST /admin/servicos/{id}/ciclo` aplica (só papel admin).

**Link "marcar igual da última vez"** (`/voltar/{servico}-{cliente}-{hmac}`, `core/security.token_retorno`): o
serviço entra na finalidade do HMAC, então trocar o número no link invalida a assinatura. A página
(`publico.py`) sugere até 3 horários livres nos próximos 21 dias, um por dia, preferindo o dia da semana e o turno
de costume, com o profissional de costume se ele ainda atende (`horarios_sugeridos`). Um toque grava com
`agendar_servico(origem="retorno")`, usando o telefone já cadastrado. Cliente com horário futuro é levado à página
desse agendamento; serviço desativado cai na agenda geral; empresa pausada mostra a página de indisponível.
"Ver outros horários" guarda o token na sessão (cookie): o fluxo normal já vem com nome e telefone e, se o
telefone e o serviço baterem, o agendamento também conta como retorno. O parâmetro `?horario=...&profissional=...`
mostra uma vaga em destaque (convite de vaga) ou avisa que ela já foi preenchida.

**Convites automáticos** (`services/convites.py`), ligados por empresa em `Empresa.convite_retorno_email`
(desligado por padrão), só para clientes com e-mail e sem `convites_recusados_em`:
- *Hora de voltar*: o laço de tarefas de fundo convida quem venceu o ciclo, em dia de atendimento e dentro do
  expediente. No máximo 2 convites por ciclo (`ConviteRetorno.ultima_visita` identifica o ciclo), com pelo menos
  7 dias entre quaisquer convites ao mesmo cliente.
- *Vaga em cima da hora*: cancelar pelo link do cliente ou pelo painel agenda `oferecer_vaga` em segundo plano.
  Se o horário começa em até 48 horas e continua livre, até 5 clientes da lista "Quem deve voltar" naquele
  serviço (atrasados primeiro) recebem o link com a vaga; com profissional na vaga, só quem costuma ser atendido
  por ele ou não tem preferência. Ninguém é convidado duas vezes para a mesma vaga. A trava de `agendar_servico`
  garante que só um consegue marcar.
- Todo convite leva `/convites/sair/{token}` (`token_descadastro`), que pede confirmação, grava a escolha por
  cliente e permite voltar a receber. Confirmações e lembretes de horários marcados continuam.

**Valor recuperado**: `calcular_metricas` conta os agendamentos com origem `retorno` concluídos no período e
soma o preço do serviço. Aparece no Início ("Voltaram pelo convite"), nos Insights e no topo de "Quem deve voltar"
(últimos 30 dias).

### Adicionar à agenda do celular

`services/calendario.py` gera o `.ics` (RFC 5545: texto escapado, linhas dobradas em 75 bytes, CRLF, alarme 2
horas antes) e o link do Google Agenda. `data_hora` é convertida do fuso da empresa para UTC. A rota
`/agendamento/{token}/calendario.ics` usa o mesmo token do autoatendimento e só responde para agendamento ativo
que ainda não terminou.

O evento leva o link de autoatendimento na descrição (comodidade: remarcar ou cancelar direto da agenda). Quem
tiver acesso a uma agenda compartilhada do cliente também vê esse link; é uma troca aceita. `SEQUENCE` usa o
instante da geração, para um `.ics` baixado depois de uma remarcação substituir o evento anterior.

### Link de autoatendimento

`/agendamento/{id}-{hmac}`, com o HMAC derivado de `SESSION_SECRET_KEY`
(`core/security.token_gestao_agendamento`). Não precisa de coluna no banco; trocar a chave invalida todos os
links. A página responde com `Referrer-Policy: no-referrer` para o token não vazar.

## Configuração guiada ("Minha agenda")

`Empresa.ativo` decide se a página pública aceita agendamentos. Empresas nascem com `ativo=False`.
`Empresa.ativado_em` é preenchido na primeira abertura e nunca mais é limpo: serve para distinguir "nunca
aberta" de "pausada".

`GET /admin/configurar` mostra o checklist, calculado ao vivo por `_status_configuracao(db, empresa)`:
dados do estabelecimento, serviços, horários, profissionais e lembretes. Abrir a agenda só exige um serviço
ativo. Sub-telas: `/admin/configurar/horarios` (dias, expediente, almoço, folgas, fuso) e
`/admin/configurar/lembretes`. O passo de serviços reaproveita `/admin/servicos` com `?voltar=configurar`.

O mesmo status aparece no dashboard enquanto a agenda não está aberta.

### Exclusão definitiva de empresa

`POST /admin/empresas/{id}/excluir` (admin da própria empresa ou superadmin, com tela de confirmação) apaga
agendamentos, clientes, serviços e a empresa, nessa ordem. Usuários do painel não são apagados: ficam sem
empresa e podem cadastrar outra.

## Configurações da plataforma

`/admin/configuracoes` (só superadmin) guarda, na tabela `configuracao_sistema` (linha única), os parâmetros
de lembrete e o envio de e-mail (chave do Resend, remetente). Na primeira leitura a linha é criada com os
valores do `.env`; depois disso o banco é a fonte viva. Exceção: se a chave do Resend estiver vazia no banco,
ela continua sendo lida do `.env` (assim uma chave adicionada no servidor depois do primeiro boot passa a
valer). A chave usa `input type="password"` sempre vazio; deixar em branco mantém o valor atual.

Ficam fora do painel, de propósito: `DATABASE_URL`, `PUBLIC_BASE_URL`, `ADMIN_USERNAME`, `ADMIN_PASSWORD` e
`SESSION_SECRET_KEY`.

## Autenticação e papéis

1. **Superadmin** — `ADMIN_USERNAME`/`ADMIN_PASSWORD` do `.env`, comparados com `hmac.compare_digest`.
   Enxerga todas as empresas, é o único que acessa `/admin/empresas` e `/admin/configuracoes`.
2. **Usuário de empresa** (`usuarios_painel`) — e-mail e senha (PBKDF2-HMAC-SHA256, `core/security.py`):
   - `admin`: tudo da própria empresa, inclusive dados da empresa e usuários;
   - `operador`: o dia a dia (agenda, clientes, indicadores), sem editar serviços, empresa ou usuários.

Dependências empilhadas: `require_autenticado` → `require_admin` (exige empresa vinculada, exceto superadmin)
→ `require_superadmin`/`require_papel_admin`.

**Conta sem empresa**: `usuarios_painel.empresa_id` é opcional. Quem cria conta em `/onboarding` cai num
dashboard de boas-vindas e cadastra a empresa em `/admin/empresas/cadastrar`, que vincula a empresa ao usuário
como `admin`.

**Isolamento entre empresas**: `_query_empresa_id()` usa a empresa da sessão e ignora o `empresa_id` da URL
para quem está preso a uma empresa. Os loaders por id (`load_empresa`, `load_servico`, `load_cliente`,
`load_agendamento`, `load_usuario`) respondem 404 para recurso de outra empresa — não confirmam que o id
existe. Formulários também ignoram `empresa_id` adulterado.

## Modelo de dados

| Tabela | Papel |
|---|---|
| `empresas` | Estabelecimento: identidade, horários, fuso, se a agenda está aberta |
| `servicos` | Serviços por empresa (duração, preço, ordem, ciclo de retorno); exclusão lógica |
| `profissionais` | Equipe por empresa; exclusão lógica |
| `clientes_finais` | Clientes por empresa, identificados pelo telefone |
| `agendamentos` | Horário, serviço, profissional, situação (`STATUS_AGENDAMENTO`), origem (`online`/`painel`/`retorno`) |
| `convites_retorno` | Convites por e-mail já enviados (hora de voltar ou vaga), para não repetir |
| `usuarios_painel` | Login do painel, papel `admin`/`operador` |
| `configuracao_sistema` | Linha única com lembretes, e-mail e link de contato da assinatura |
| `pagamentos_assinatura` | Pagamentos da assinatura do Vempra por empresa, com o período coberto |

Todas as tabelas de negócio têm `empresa_id`: a mesma base atende várias empresas sem misturar dados.

## Dashboard, insights e clientes inativos

Consultas agregadas ficam em `services/metricas.py`. O dashboard filtra por período (padrão: 30 dias) e mostra
agendamentos, cancelamentos, serviço/horário/dia mais procurados, clientes novos e recorrentes.

- **Cliente recorrente**: entre os que agendaram no período, quem tem mais de um agendamento no histórico.
- Serviço/horário/dia mais frequentes são contados em Python (`collections.Counter`) para não depender de
  funções de data diferentes entre SQLite e PostgreSQL.
- **Insights** (`/admin/insights`) monta frases só com números já calculados.
- **Clientes inativos** (`/admin/clientes-inativos`): última interação (agendamento mais recente ou cadastro)
  mais antiga que 30/60/90/180 dias.

## Fuso horário

Colunas de data são `DateTime` sem fuso, com duas convenções (`core/tempo.py`):

- **Horário local da empresa** — `Agendamento.data_hora`, expediente e almoço. Comparações com "agora" usam
  `agora_local(empresa)`, no fuso `Empresa.fuso_horario` (padrão `America/Sao_Paulo`).
- **UTC** — auditoria (`criado_em`, `cancelado_em`, `ativado_em`, `lembrete_email_enviado_em`, expiração de
  token). Use `agora_utc()`.

Os lembretes filtram o banco por uma janela UTC folgada (±14h) e aplicam a janela exata por empresa em Python.
O pacote `tzdata` garante a base de fusos em qualquer sistema.

## Esquema do banco (SQLite nos testes, PostgreSQL em produção)

`core/schema.py` cria tabelas novas com `Base.metadata.create_all()` e aplica migrations idempotentes no
boot: `_add_column_if_missing` para colunas novas, índices com `IF NOT EXISTS` e alguns ajustes só para
PostgreSQL (`_permitir_usuario_sem_empresa`, `_remover_estruturas_do_whatsapp`). Literais booleanos passam
por `core/db_compat.sql_bool()`.

## Assinatura do Vempra

Plano único (`PRECO_MENSAL_CENTAVOS` em `core/models.py`). `Empresa.teste_ate` é o último dia do teste grátis
(14 dias a partir do cadastro; empresas anteriores recebem a data no `ensure_schema`) e
`Empresa.assinatura_paga_ate` o último dia pago. `services/assinatura.py` calcula a situação no dia local da
empresa: **ativa** se o pago cobre hoje, **teste** se o teste cobre hoje, senão **vencida**. Nada é bloqueado
por falta de pagamento; o dashboard avisa nos últimos 7 dias de teste e depois de vencer.

`registrar_pagamento` grava em `pagamentos_assinatura` e estende `assinatura_paga_ate`. O período começa no dia
seguinte ao que já está coberto (teste ou pagamento anterior), então pagar antes não faz perder dias. Hoje só o
superadmin registra (`meio="manual"`, `POST /admin/assinatura/pagamentos`). O pagamento online vai usar a mesma
função com `meio="mercadopago"` e o id do pagamento em `referencia_externa`, que é única: um aviso repetido do
provedor devolve o registro existente sem estender de novo.

## Aplicativo instalável (PWA)

`templates/_pwa_head.html` liga o manifesto e registra `/sw.js` nos layouts do painel, nas telas de login e na
página de agendamento. O painel tem um manifesto (`/painel.webmanifest`, escopo `/admin/`) e cada
estabelecimento outro (`/agendar/{slug}/manifest.webmanifest`), para o cliente que quiser guardar a página de
agendamento na tela inicial. O service worker é servido na raiz para valer nos dois escopos. Ele não guarda
páginas: navegação sempre vai ao servidor e, sem rede, cai na página `/offline`; só o CSS, os ícones e essa
página ficam em cache.

## Segurança

- Superadmin comparado com `hmac.compare_digest`; senhas de usuários com PBKDF2 e salt aleatório.
- Isolamento por empresa nos loaders e nos filtros (ver acima).
- `ADMIN_PASSWORD` e `SESSION_SECRET_KEY` validados na inicialização (rejeita valores fracos e placeholders).
- `/docs`, `/redoc` e `/openapi.json` desligados; cookie de sessão só em HTTPS.
- Cabeçalhos `X-Content-Type-Options`, `X-Frame-Options`, `Referrer-Policy` e HSTS (`main.py`).
- O log de acesso mascara `token=` na URL (link de redefinição de senha).
- **Limite de tentativas** (`core/rate_limit.py`): contador em memória do processo em `POST /admin/login`
  (10/min por IP), `POST /admin/esqueci-senha` (5/min) e `POST /onboarding` (5/min). Exige um único worker do
  uvicorn — é o que o deploy usa.

### Recuperação de senha

`/admin/esqueci-senha` gera um token de uso único (guardado como hash SHA-256, validade de 1 hora) e envia o
link `/admin/redefinir-senha?token=...` por e-mail. A resposta é sempre a mesma mensagem, exista ou não o
e-mail. O superadmin não usa esse fluxo: a senha dele fica no `.env`.

### E-mails

- **Avisos** (`services/notificacoes.py`): depois de agendar, remarcar ou cancelar, uma tarefa em segundo plano
  avisa o cliente (se informou e-mail) e o estabelecimento.
- **Lembretes** (`services/lembretes.py`): um loop em `main.py` roda a cada `lembrete_intervalo_minutos` para
  as empresas que ativaram o canal. Cliente sem e-mail fecha o ciclo sem repetir a cada rodada. O mesmo loop faz
  a baixa automática, os convites de retorno (`services/convites.py`) e o resumo do dia (`services/baixa.py`),
  cada tarefa com o próprio tratamento de erro.
  `TAREFAS_AUTOMATICAS=false` desliga o loop (usado nos testes).

Sem Resend configurado, nada disso quebra: a falha de envio só vai para o log.
