# Changelog

Formato baseado em [Keep a Changelog](https://keepachangelog.com/pt-BR/1.1.0/).

## [Unreleased]

### Alterado: novo visual das páginas públicas do cliente final

- Agendamento, horário marcado, remarcação e "marcar igual da última vez" ganharam visual próprio
  (`static/publico.css` e `static/publico.js`). O painel continua igual.
- Topo com a identidade do estabelecimento: logo (quando cadastrada) ou as iniciais, nome e endereço.
- Barra de etapas e uma comanda "Seu agendamento" que se preenche a cada escolha. No computador ela fica fixa na
  coluna da direita; no celular aparece compacta acima da etapa, só depois da primeira escolha.
- Dias numa faixa que rola de lado no celular (o dia escolhido fica centralizado) e em grade no computador.
  Horários agrupados por turno (Manhã, Tarde, Noite), cada turno com título para o leitor de tela.
- Animações: troca de etapa com transição entre páginas (View Transitions, nos navegadores que suportam), linha
  recém-escolhida da comanda acende e esmaece, horários surgem em sequência curta e o carimbo "Agendado" pousa
  na confirmação. Com movimento reduzido ficam só esmaecimentos e mudanças de cor.
- Botões de envio continuam focáveis, trocam o texto para "Confirmando…" (ou "Cancelando…", "Remarcando…") e
  impedem o segundo toque.
- Acessibilidade: o título de cada etapa diz "etapa N de M" ao leitor de tela; os links "trocar" dizem o que
  trocam; contraste de todos os textos novos acima de 4,5:1.

### Adicionado: "marcar igual da última vez", convites automáticos e valor recuperado

- Link de retorno (`/voltar/...`): o cliente vê até 3 horários livres parecidos com os de costume (dia da semana,
  turno e profissional) e confirma com um toque, sem digitar nada. "Ver outros horários" segue na agenda normal
  com nome e telefone já preenchidos.
- O botão "Convidar pelo WhatsApp" de "Quem deve voltar" passou a mandar esse link.
- Convites automáticos por e-mail, desligados por padrão. Liga em "Quem deve voltar" ou em Minha agenda,
  Lembretes, resumo do dia e convites:
  - quem passou da hora de voltar recebe no máximo dois convites por ciclo (no vencimento e uma semana depois),
    só em dia de atendimento e dentro do expediente;
  - quando um horário é cancelado com menos de 48 horas, pelo cliente ou pela equipe, até 5 clientes que estão
    para voltar naquele serviço recebem a vaga. Quem confirmar primeiro fica com ela; os outros veem "Essa vaga
    já foi preenchida" e outras sugestões.
- Todo convite traz um link para a pessoa sair da lista (e voltar, se quiser). Confirmações e lembretes de
  horários marcados continuam.
- Nova origem de agendamento "Convite de retorno". Início, Insights e "Quem deve voltar" mostram quantos clientes
  voltaram pelo convite e quanto valeram esses atendimentos.

### Adicionado: relógio de retorno e "Quem deve voltar"

- Campo "Cliente volta a cada quantos dias" no serviço. Vazio: o serviço não é acompanhado.
- Com 3 visitas ou mais no mesmo serviço, vale o ritmo do próprio cliente (o valor do meio dos intervalos,
  entre 7 e 365 dias); com menos, o ciclo do serviço. Também mostra o hábito: dia da semana, turno e profissional.
- Tela "Quem deve voltar" (menu Mais) em três grupos: passaram da hora, vence esta semana e sumidos há mais
  tempo (até 180 dias depois do vencimento). Quem já tem horário marcado não aparece. No topo, o valor em
  atendimentos atrasados, pelo preço de cada serviço.
- Botão "Convidar pelo WhatsApp": abre o WhatsApp de quem clicou com a mensagem pronta e o link da agenda. Quem
  envia é a pessoa; não há envio automático.
- Serviços sem ciclo aparecem na tela com um ciclo sugerido pelo nome (corte 21, barba 15, coloração 45...),
  aplicado com um clique.
- Cartão no Início quando há clientes que passaram da hora de voltar.

### Alterado: baixa automática dos atendimentos

- Ninguém precisa mais marcar quem compareceu. À meia-noite, todo atendimento do dia anterior sem falta marcada
  vira "Concluído" sozinho, com a marca "baixa automática" na agenda.
- Resumo do dia por e-mail para o dono, depois do fechamento, com um link "Faltou" em cada atendimento. O link
  funciona sem login, pede confirmação antes de gravar, permite desfazer e vale por 7 dias. Liga e desliga em
  Minha agenda, Lembretes e resumo do dia (ligado por padrão).
- O lembrete ao cliente traz "Confirmo" e "Não vou conseguir ir"; a página do agendamento ganhou o bloco "Vai
  comparecer?".
- Saíram o aviso "Dar baixa" do Início e o botão "Compareceu". O período da agenda virou "Marcar faltas", e o
  indicador "Taxa de faltas" mostra quantas faltas houve entre os horários que já passaram.
- A baixa automática olha só os últimos 30 dias, para não reescrever o histórico antigo. O resumo do dia vem
  ligado por padrão também para as empresas que já existiam e têm e-mail cadastrado.
- Situações "Agendado" e "Confirmado" e os botões de risco passaram para as cores da marca.

### Alterado: página inicial com preço e recursos

- A página inicial mostra o preço (R$ 19,90 por mês, sem limite de profissionais) e os 14 dias de teste grátis,
  no topo, numa seção própria (`/#precos`) e nas perguntas frequentes. Valores vêm das constantes da assinatura.
- Nova seção de recursos: lembrete por e-mail, horário na agenda do celular do cliente, controle de faltas,
  clientes inativos, painel como aplicativo e acessibilidade.
- Região principal (`main`) nas páginas do site e correção da rolagem lateral do topo em telas de 375 pixels.

### Adicionado: painel e página de agendamento instaláveis no celular

- Manifesto do painel (`/painel.webmanifest`) e um por estabelecimento (`/agendar/{slug}/manifest.webmanifest`),
  ícones de 192 e 512 pixels (inclusive versão recortável) e service worker em `/sw.js`. Instalado, o painel abre
  em tela cheia direto na agenda.
- Sem internet, o aplicativo instalado mostra a página "Sem conexão" (`/offline`). Nenhuma página com dados de
  clientes ou do painel fica guardada no aparelho.
- "Minha agenda" explica como instalar no Android e no iPhone.

### Adicionado: base da assinatura do Vempra

- Plano único de R$ 19,90 por mês, sem limite de profissionais. Toda empresa nova ganha 14 dias de teste grátis;
  as já existentes ganham os 14 dias a partir da atualização.
- Tela **Assinatura** (menu Mais): situação (teste grátis, ativa ou vencida), como assinar e pagamentos. O
  superadmin registra pagamentos recebidos; o período pago começa depois do que já está coberto.
- Aviso no início do painel, para quem administra a empresa, nos últimos 7 dias de teste e com a assinatura
  vencida. Por enquanto nada é bloqueado por falta de pagamento.
- Lista de empresas com a situação da assinatura; link de contato para assinar em Configurações da plataforma.

### Adicionado: baixa de atendimentos, taxa de faltas e "Adicionar à agenda"

- Nova situação **Faltou**. Na agenda do painel, o período **Dar baixa** lista os atendimentos dos últimos 30 dias
  cujo horário já passou e continuam como agendado ou confirmado, com os botões **Compareceu** e **Faltou**.
  Agenda e dashboard avisam quantos estão sem baixa.
- "Faltou" e "Concluído" só podem ser marcados depois do horário do atendimento. A regra de mudança de situação
  saiu da rota e foi para `services/agenda.alterar_situacao`.
- Dashboard: card **Taxa de faltas** (faltas entre os atendimentos com baixa) e insight de faltas dos últimos 30
  dias.
- Página do cliente e e-mail de confirmação: **Adicionar à agenda do celular**, com link do Google Agenda e arquivo
  `.ics` (`/agendamento/{token}/calendario.ics`) com alarme 2 horas antes. Horários convertidos para UTC a partir
  do fuso da empresa.

### Corrigido

- Excluir uma empresa não apagava os profissionais dela (no PostgreSQL a exclusão podia falhar).
- Configurações da plataforma: rótulos ligados aos campos (o leitor de tela não lia o nome de cada campo).
- Página pública: o texto do botão "Remarcar" ficava quase invisível (a cor dos links pintava os botões); o
  "Cancelar agendamento" não atingia o contraste mínimo.
- Reativar um agendamento cancelado continuava contando como cancelamento nos indicadores.
- Dashboard e ficha do cliente mostravam a situação crua ("concluido"); agora mostram o rótulo com a cor certa.
- Depois de mudar a situação, o aviso da ação anterior podia reaparecer, porque o endereço de volta o carregava.
- Acessibilidade do painel: link "Pular para o conteúdo", navegação principal nomeada, aviso de sucesso ou erro
  recebe o foco e entra no título da página (o leitor de tela anuncia depois de cada ação), campos do filtro do
  dashboard com rótulo, indicadores e agenda como listas, tabela de agendamentos recentes alcançável por teclado,
  controles de cada atendimento com o nome do cliente e o horário no nome acessível, contorno de foco com mais
  contraste.

### Removido: atendimento por WhatsApp, bot e IA

O Vempra passa a ser só agenda online (página de agendamento + painel).

- Removidos o webhook `/webhook`, o fluxo de conversa (`conversa.py`), a integração com a Evolution API e com
  a Meta Graph API, a camada de IA (`ai/`, OpenAI), a base de conhecimento (`/admin/conhecimento`), a fila de
  atendimento humano (`/admin/solicitacoes-atendimento`), a conexão por QR code e as mensagens do bot.
- Removido o Redis: o limite de tentativas de login/cadastro passa a ficar na memória do processo
  (`core/rate_limit.py`). Dependências `redis` e `openai` saíram de `requirements.txt`.
- `/admin/configurar-bot` virou `/admin/configurar` ("Minha agenda"), com as sub-telas `horarios` e `lembretes`.
- O WhatsApp do estabelecimento continua como contato opcional (botão "Fale no WhatsApp" na página de
  agendamento) e pode ser repetido entre empresas.
- Dashboard sem os indicadores de conversa (conversas iniciadas, taxa de conversão, solicitações).
- Banco (PostgreSQL): no boot, `_remover_estruturas_do_whatsapp` apaga as tabelas `solicitacoes_atendimento`,
  `empresa_conhecimento` e `conversas_iniciadas`, as colunas de bot em `empresas` e `configuracao_sistema` e
  a constraint única do telefone. `/readyz` responde só `status` e `database`.

### Vempra em produção (agenda online)

- **Página pública de agendamento** `/agendar/{slug}`: serviço → profissional → dia → horário → dados, só
  com horários realmente livres, honeypot e limite de tentativas por IP, no máximo 3 agendamentos futuros por
  telefone.
- **Autoatendimento do cliente**: link assinado para ver, remarcar ou cancelar, sem conta.
- **Profissionais**: capacidade por profissional, escolha "sem preferência" e cadastro no painel.
- **Agenda do painel**: visão por dia, filtros que funcionam (o filtro de situação usava valores
  inexistentes), novo agendamento e remarcação pela equipe, e checagem de conflito ao reativar um cancelado.
- **Horários**: dias em botões, almoço editável, folgas por data, domingo habilitável e validações.
- **Cadastro de empresa sem WhatsApp**: Evolution API, Redis e WhatsApp passam a ser opcionais. Abrir a agenda
  exige só um serviço ativo.
- **Segurança**:
  - sessão revalidada a cada requisição (usuário desativado perde o acesso na hora);
  - entradas numéricas inválidas não geram mais erro 500;
  - validação de serviço;
  - HSTS, `X-Frame-Options`, `nosniff` e `Referrer-Policy`.
- **Banco**: índices em `agendamentos (empresa_id, data_hora)`, `clientes_finais (empresa_id, telefone)` e
  nas chaves de empresa de serviços e profissionais.
- **Marca Vempra** em todas as telas; landing reescrita para o produto atual.
- **Implantação**:
  - `deploy/` com nginx + systemd + certbot e publicação com rollback automático;
  - backup diário com `pg_dump`.

  Removidos o `Caddyfile`, o `bot-app.service` (Docker), `scripts/pausar.py`, `scripts/retomar.py` e as
  variáveis `SEED_*`. O seed passa a criar a página `/agendar/demonstracao`.

### Corrigido (segredo do webhook no log e guia de deploy)

- O log de acesso do Uvicorn gravava a URL completa do `POST /webhook`, com o `WEBHOOK_SECRET` em texto puro (`docker logs bot-app`). Um filtro em `main.py` (`mascarar_token_no_log_de_acesso`) troca o valor por `token=***`. Testes em `tests/test_webhook_auth.py`.
- `docs/deployment.md`: o que garante a volta da pilha após um reboot é o serviço do Docker habilitado no boot (com `restart: always` nos containers), não o `bot-app.service` — um reboot com o Docker desabilitado deixou bot, Evolution, PostgreSQL e Redis parados. Adicionados comandos de atualização, backup (`pg_dump`) e troca do `WEBHOOK_SECRET`.
- `evolution/.env.example` criado (era citado no guia de deploy, mas não existia).
- **Bot exposto na internet sem TLS**: com `network_mode: host` e o Uvicorn em `0.0.0.0`, a porta 8000 respondia direto no IP público, em HTTP puro e por fora do Caddy (senha do painel e token do webhook trafegando em claro). `bot-app/docker-compose.yml` agora sobe o Uvicorn em `127.0.0.1`.
- `.gitignore` passa a ignorar `*.sql`/`*.dump`: dumps do banco têm dados de clientes e o repositório é público.

### Corrigido (fuso horário da agenda, do bot e dos lembretes)

- **Bug visível ao cliente**: a agenda (`services/agenda.py`) comparava os horários de agendamento — que são horário local da empresa — com o relógio **UTC**, e a checagem de horário de resposta do bot (`conversa._empresa_horario_disponivel`) usava o relógio **do servidor** (UTC dentro do container). Em Brasília, isso escondia os horários das 08:00–10:00 até as 10:00, deixava o cliente agendar em horários que já tinham passado e fazia o bot responder "fora do horário" a partir das 15:00.
- Novo `core/tempo.py` com a convenção explícita: `agora_local(empresa)` para tudo que é comparado com a agenda e `agora_utc()` para timestamps de auditoria (substitui todos os `datetime.utcnow()`, deprecated desde o Python 3.12).
- `Empresa.fuso_horario` (IANA, padrão `America/Sao_Paulo`, migração idempotente em `core/schema.py`), editável em `/admin/configurar-bot/horarios` entre os quatro fusos do Brasil; valor fora da lista é ignorado.
- Lembretes passam a calcular a janela de antecedência no horário local de cada empresa. Dashboard ("agendamentos de hoje" e período padrão) idem.
- `parsear_data_hora_texto` não derruba mais o webhook com `500` quando o cliente digita uma data/hora impossível ("31/02 às 10h", "25h") — vira "não entendi" como qualquer texto não reconhecido.
- `tzdata` adicionado a `requirements.txt` (necessário para `zoneinfo` em Windows e imagens sem base de fusos).
- `Caddyfile` apontava para a Evolution API (`localhost:8080`); agora aponta para o bot (`localhost:8000`), que é quem recebe webhook, painel e onboarding. A Evolution continua acessível só via localhost.
- Testes: `tests/test_fuso_horario.py` (12 casos, relógio fixo em 07:00 de Brasília) e `tests/test_lembretes.py` ajustado para semear `data_hora` no horário local (antes semeava em UTC, codificando o comportamento incorreto).

### Alterado (CI, configuração de testes e Meta opcional)

- **CI no GitHub Actions** (`.github/workflows/ci.yml`): `ruff check bot-app` + `pytest` em Python 3.12 a cada push no `master` e em todo PR.
- `pyproject.toml` na raiz com a configuração do pytest (`testpaths`/`pythonpath`) — `pytest` agora funciona tanto da raiz do repositório quanto de `bot-app/` (antes, rodar da raiz quebrava a coleta com `ModuleNotFoundError: services`). Ruff configurado só com as regras padrão (`E4`, `E7`, `E9`, `F`); corrigidos os 6 achados (imports não usados, f-string sem placeholder, variável ambígua).
- `bot-app/requirements-dev.txt` com `pytest` e `ruff` versionados (antes eram instalação manual).
- **`META_TOKEN`/`META_PHONE_NUMBER_ID` deixam de ser obrigatórios**: o envio de mensagens já é feito pela Evolution API, então a aplicação não exige mais credenciais da Meta para subir. Sem credenciais, `meta_client` não chama a Graph API (loga um aviso e devolve erro). O campo "Phone Number ID" de `/admin/configuracoes` deixou de ser `required` e um valor vazio passa a ser gravado como `NULL`.
- Documentação (README, `docs/architecture.md`, `docs/deployment.md`, `CONTRIBUTING.md`, `.env.example`, `CLAUDE.md`) corrigida: descrevia o envio de respostas pela Meta Graph API, mas o código já usa a Evolution API; contagem de testes desatualizada trocada pelo badge do CI.

### Adicionado (seleção por número nos menus de texto — UX pós-remoção do sendList)

- O hotfix anterior (seção abaixo) trocou listas tocáveis por texto simples, mas exigia digitar o nome completo da opção — atrito real pro cliente final. Agora **toda mensagem de opções gerada pelo bot é numerada** (`1. Corte`, `2. Barba`, ...) e o cliente responde só com o número; digitar o nome/data/horário continua funcionando igual antes.
- Arquitetura: `enviar_opcoes_em_texto()` (única função que já montava essas mensagens, usada nos 7 pontos do fluxo que apresentam opções — menu principal, serviços, horários, reagendamento) passou a numerar as linhas e gravar, no `contexto` do estado da conversa (Redis), o mapeamento `[índice] -> id da opção` (`CHAVE_OPCOES`) junto com o texto exibido (`CHAVE_OPCOES_TEXTO`). Uma única função central, `_resolver_selecao_numerica()`, chamada uma vez no topo de `processar_mensagem`, traduz uma resposta numérica pro id da opção do passo atual e segue o roteamento existente como se fosse um toque real — nenhum `if texto == "1"` foi espalhado pelos handlers. Como o mapeamento vive dentro do `contexto` de cada passo (que já é substituído a cada transição de estado), "1" no menu principal e "1" na lista de horários resolvem para ids diferentes automaticamente, sem lógica extra.
- Número fora do intervalo mostrado não avança o passo nem derruba o contexto: o cliente recebe a lista de opções de novo com o intervalo válido, e pode tentar de novo (por número ou por texto) sem perder o que já tinha escolhido antes daquela mensagem.
- **Correção crítica encontrada na revisão pré-deploy**: `_resolver_selecao_numerica` usava `str.isdigit()`, que também é `True` para caracteres como `²` (sobrescrito) ou `½` (fração) — mas `int()` não converte esses caracteres e levantava `ValueError` sem tratamento, derrubando o webhook com `500` (o mesmo tipo de incidente que motivou trocar o `enviar_lista`). Trocado para `str.isdecimal()`, o subconjunto que `int()` sempre converte com segurança.
- Efeito colateral corrigido de passagem: as sugestões de horário mostradas quando uma data digitada em texto livre já está ocupada (`_horario_texto_livre`) agora entram no mesmo passo `aguardando_slot` usado pelas demais listagens de horário (antes ficavam em `aguardando_horario_texto`, só reaproveitáveis redigitando a data por extenso) — passam a ser selecionáveis por número como qualquer outra lista de horários.
- Escopo: só as mensagens de texto com opções (antigo `enviar_lista`) ganharam numeração. Botões nativos (`enviar_botoes` — período, confirmação de cancelamento, atalhos pós-agendamento) não foram alterados: já são tocáveis e aceitam texto digitado, sem o problema que motivou essa mudança.
- Testes: 11 novos casos em `tests/test_conversa.py` cobrindo seleção numérica no menu principal, seleção fora do intervalo (com verificação de que o estado fica intacto), seleção de serviço por número e por texto lado a lado, fluxo completo menu → serviço → horário só por número (validando que o agendamento final bate com o horário do número escolhido), reagendamento por número, os dois ramos de "sugestões" (horário digitado em texto livre e reagendamento, ambos após um conflito), normalização de espaços/zeros à esquerda, listas com mais de 10 opções (dígitos duplos) e uma regressão específica para dígitos Unicode não-decimais (`²`, `½`) que quebrariam `_resolver_selecao_numerica` com `str.isdigit()`.

### Corrigido (sendList da Evolution API quebrado — menus de opção passam a ser texto simples)

- **Bug crítico descoberto em verificação pós-deploy em produção**: `enviar_lista` (usado em 7 pontos do fluxo — menu principal, lista de serviços, horários disponíveis, reagendamento) retornava sempre `500` real ao cliente. Causa raiz confirmada chamando `/message/sendList` diretamente contra a Evolution API de produção (fora do nosso código): a própria API rejeita a chamada com `400` e o corpo `{"response":{"message":["TypeError: this.isZero is not a function"]}}` — um bug interno do Baileys ao montar `listMessage` na versão v2.3.6, não um problema no payload que enviamos (`sendButtons` e `sendText`, testados da mesma forma, funcionam normalmente).
- `enviar_lista` foi removida de `integrations/evolution_client.py` (funcionalidade da Evolution API não utilizável nesta versão) e substituída por `enviar_texto` (`POST /message/sendText`). Em `conversa.py`, os 7 pontos que mostravam listas interativas agora enviam uma mensagem de texto simples com as opções numeradas/marcadas (`_texto_opcoes`/`enviar_opcoes_em_texto`) — a seleção continua funcionando pelo texto digitado pelo cliente (nome do serviço, data/horário, palavra-chave), que cada fluxo já reconhecia como alternativa ao toque na lista. Adicionada a palavra-chave "ver serviços"/"serviços"/"agendar" ao roteador, para cobrir o único atalho do menu principal que antes só existia como item de lista tocável.

### Corrigido (envio de mensagens migrado de Meta Graph API para Evolution API, por instância)

- **Bug crítico de isolamento multiempresa**: todo envio de resposta de conversa (botões, listas) saía pela Meta Graph API, usando credenciais globais (`ConfiguracaoSistema.meta_token`/`meta_phone_number_id`) — um único número para todas as empresas, sem relação com o número que cada empresa conectou via Evolution API. `conversa.py` agora importa `enviar_botoes`/`enviar_lista` de `integrations/evolution_client.py`, e as ~37 chamadas passam `instance=empresa.evolution_instance_name` explicitamente, sem valor padrão — chamar sem instância é erro de programação imediato, não um fallback silencioso.
- `integrations/evolution_client.py` ganhou `enviar_botoes`/`enviar_lista` (payloads confirmados direto no código-fonte da versão em produção, v2.3.6 — a documentação pública da Evolution não cobre o formato de resposta de botão/lista) e `InstanciaNaoConfiguradaError`, levantada e logada quando a empresa não tem instância válida — nunca usa outro canal como fallback.
- `main.py::extrair_conteudo` reescrito para o formato real de resposta de botão/lista da Evolution (Baileys) — o parser anterior só reconhecia o formato do Meta Graph API, que nunca chega de verdade por esse webhook (só a Evolution chama `/webhook`).
- Meta permanece integrada (`integrations/meta_client.py`, credenciais em `/admin/configuracoes`) mas desacoplada do fluxo de conversas — decisão de produto: Evolution API é o único provider suportado nesta versão (ver próxima seção).

### Adicionado/Corrigido (estabilização multiempresa — telefone único, trava de edição, connection.update)

- `Empresa.telefone_whatsapp` agora é `unique` — banco recusa duas empresas com o mesmo número (migração idempotente em `core/schema.py`, com savepoint próprio pra nunca derrubar o boot inteiro se já houver duplicidade em dados antigos). Validação também no formulário de criação (`/admin/empresas/nova` e `/cadastrar`), comparando números já normalizados (dígitos, sem formatação) — pega o caso comum antes de chamar a Evolution API; a constraint no banco é a garantia real contra corrida entre duas requisições simultâneas.
- `telefone_whatsapp` não é mais editável por `/admin/empresas/{id}/editar` depois que a empresa já tem uma instância — evita o estado inconsistente de o cadastro apontar pra um número e a instância real pra outro. Troca de número fica para um fluxo de reconexão futuro (não implementado ainda).
- Evento `connection.update` da Evolution API (antes recebido e descartado) agora atualiza `Empresa.estado_conexao_whatsapp`/`estado_conexao_atualizado_em`. Dashboard de empresa ativa mostra um aviso de "WhatsApp desconectado" quando o último estado avisado é `close`/`refused`, sem precisar de round-trip na Evolution API a cada carregamento.
- Exclusão de empresa agora também limpa as chaves transitórias no Redis (`conversa:{empresa_id}:*`, `ai:cache:{empresa_id}:*`) — antes ficavam órfãs até expirar por TTL.

### Adicionado (palavra de ativação por empresa e mensagens pré-preenchidas)

- `Empresa.palavra_ativacao` (novo campo, default `"oibot"`) — a palavra que abre a conversa direto na lista de serviços agora é por empresa, editável em `/admin/configurar-bot/atendimento`. Antes era uma configuração global (`ConfiguracaoSistema.bot_activation_words_raw`, superadmin-only), então toda empresa reagia à mesma palavra — removida junto com `Settings.bot_activation_words_raw`/`.env`'s `BOT_ACTIVATION_WORDS` e o painel "Ativação do bot" em `/admin/configuracoes`.
- Ao criar uma empresa (`/admin/empresas/nova` ou `/admin/empresas/cadastrar`), as 4 mensagens personalizáveis (`mensagem_boas_vindas`, `mensagem_fora_horario`, `mensagem_atendimento_humano`, `mensagem_encerramento`) já nascem preenchidas com um texto padrão usando o nome da empresa (`admin._aplicar_mensagens_padrao`) — o objetivo é o bot já funcionar bem e soar personalizado sem exigir nenhuma configuração extra; editar em `/admin/configurar-bot/atendimento` fica opcional.

### Corrigido (identidade da empresa apagava mensagens e desligava atendimento humano)

- `admin._aplicar_dados_empresa()` — usada por `/admin/empresas/nova`, `/admin/empresas/cadastrar` **e** `/admin/empresas/{id}/editar` — aplicava incondicionalmente todos os campos de comportamento do bot a partir do formulário, mas `empresa_form.html`/`empresa_cadastrar.html` (identidade/agenda) nunca expuseram esses campos. Na prática: toda empresa nascia com `permitir_atendimento_humano=False` (o atalho "falar com atendente" nunca aparecia pro cliente final) e `atendimento_automatico_ativo=False`, e qualquer edição de identidade depois apagava mensagens já customizadas. Função agora só toca nos campos que o formulário realmente expõe (nome/slug/segmento/telefone/horário/`ativo`); os demais ficam com o default da própria coluna até serem editados explicitamente em `/admin/configurar-bot/atendimento`.

### Adicionado (exclusão definitiva de empresa)

- `POST /admin/empresas/{id}/excluir` (com `GET` de confirmação antes, mostrando quantos serviços/clientes/agendamentos serão apagados) — apaga a empresa e tudo vinculado a ela (serviços, clientes, agendamentos, solicitações de atendimento, base de conhecimento) e a instância na Evolution API. Complementa "ativar/pausar" (`Empresa.ativo`), que só desliga o bot sem apagar nada — útil pra testar o produto de ponta a ponta sem acumular lixo no banco. Restrito a `require_papel_admin` (admin da própria empresa ou superadmin); `UsuarioPainel` vinculado não é apagado, só fica sem empresa. Se o próprio admin da empresa se auto-exclui, a sessão é atualizada na hora para não tentar carregar uma empresa que não existe mais.

### Corrigido (auditoria de segurança)

- Rate limiting simples (Redis, contador com expiração) em `POST /admin/login` (10/min), `POST /admin/esqueci-senha` (5/min) e `POST /onboarding` (5/min) por IP — antes não havia nenhum limite, permitindo força bruta de credenciais e flood de criação de conta/e-mail. Falha do Redis nunca bloqueia o login (`core/rate_limit.py::excedeu_limite` deixa passar e loga, mesmo princípio de `services.configuracoes.obter_configuracao_isolada`).
- `core/redis_client.py`: cliente Redis compartilhado ganhou timeout explícito de 2s (`socket_connect_timeout`/`socket_timeout`) — sem isso, um Redis indisponível travava a requisição pelo timeout padrão do SO em vez de falhar rápido.
- `/docs`, `/redoc` e `/openapi.json` desligados nos dois apps (`main.py` e `admin.py`) — estavam públicos por padrão do FastAPI, expondo toda a superfície de rotas (inclusive administrativas) sem autenticação.
- Cookie de sessão agora exige HTTPS (`https_only=True` em vez de `False`, que estava setado explicitamente) — antes trafegava em texto puro se o app fosse acessado por HTTP.
- **Achado tratado fora do código, direto na infraestrutura**: o Caddy de produção tinha um segundo domínio (hostname automático da VPS) roteando direto para a porta da Evolution API (8080), expondo a API de gerenciamento de instâncias WhatsApp de todas as empresas publicamente, sem passar pelo FastAPI nem pelo `WEBHOOK_SECRET`. Bloco removido do Caddyfile do servidor.
- **Identificado, não corrigido nesta rodada**: `WEBHOOK_SECRET` é um segredo único compartilhado por todas as instâncias da Evolution API — quem o obtém pode forjar mensagem/cancelamento em nome de qualquer empresa (o nome da instância é previsível, é o próprio slug). Requer token por empresa; decisão de rollout pendente porque instâncias já existentes têm a URL antiga embutida na Evolution API.

### Adicionado (lembrete de agendamento por e-mail)

- Cada empresa agora escolhe em `/admin/configurar-bot/lembretes` se quer lembrete automático por e-mail (`Empresa.lembrete_canal_email`). Agendamento grava `Agendamento.lembrete_email_enviado_em` (novo) ao enviar com sucesso; se o cliente não tiver e-mail cadastrado, o ciclo fecha sem tentar de novo a cada rodada do loop de lembretes.
- E-mail via API do [Resend](https://resend.com) (`integrations/email_client.py`, reescrito — antes era SMTP genérico via `smtplib`, usado só na recuperação de senha e nunca ligado a lembretes; migrado para não manter dois mecanismos de envio de e-mail no projeto). Credenciais (`RESEND_API_KEY`/`EMAIL_FROM_ENDERECO`/`EMAIL_FROM_NOME`) são globais, mesmo padrão das credenciais da Meta — nenhuma empresa precisa configurar servidor de e-mail próprio.
- `ClienteFinal.email` (novo campo, opcional) — editável pelo painel em `/admin/clientes/{id}` e no cadastro manual de cliente; a conversa por WhatsApp não coleta e-mail automaticamente, pra não adicionar fricção ao fluxo de agendamento.
- `.env.example`: variáveis `SMTP_*` substituídas por `RESEND_API_KEY`/`EMAIL_FROM_ENDERECO`/`EMAIL_FROM_NOME`.

**Nota:** a primeira versão desta feature também incluía lembrete por WhatsApp via template pré-aprovado da Meta, com fallback automático pro WhatsApp quando o cliente não tinha e-mail. Removido antes de sair do `[Unreleased]` — não vale amarrar a funcionalidade a uma aprovação de template pela Meta no estágio atual do produto. Pode voltar como canal adicional mais adiante; código no histórico do git.

### Alterado (copywriting da landing page)

- Reescrita completa dos textos de `templates/site/landing.html` (hero, seção de identificação com o problema — nova —, "como funciona", "o que o bot faz", FAQ e CTA final). Antes de mexer em qualquer texto, foi feito um levantamento das funcionalidades realmente implementadas (README, `docs/architecture.md`, `conversa.py`, `services/agenda.py`) para garantir que cada afirmação da página corresponde a um comportamento real do sistema — inclusive a remoção da frase "Só o que já está implementado — sem promessa vazia" (uma nota interna que vazou pro texto público) e a descoberta de que `_empresa_horario_disponivel()` em `conversa.py` está morta (nunca chamada) — por isso a página não afirma que o bot "responde de acordo com o horário configurado" fora do que já é real (validação de horário/almoço/dias indisponíveis na hora de marcar um agendamento, isso sim implementado em `services/agenda.py`).

### Corrigido (auditoria da reformulação de onboarding)

- `POST /admin/empresas/cadastrar`: se a linha do usuário na sessão não existisse mais no banco, `vincular_empresa` estourava `AttributeError` (500) **depois** de já ter criado a instância na Evolution API e a `Empresa` — deixando os dois órfãos. Usuário agora é buscado e validado antes de qualquer criação.
- `POST /onboarding`: corrida entre duas contas cadastradas com o mesmo e-mail ao mesmo tempo (a pre-checagem não é atômica com o `commit`) resultava em 500 em vez da mensagem "já existe uma conta com esse e-mail". Agora captura `IntegrityError`.
- Empresas que já existiam (e já estavam `ativo=True`) antes da migration de `ativado_em` ficavam com esse campo nulo — na primeira pausa, o painel mostraria "nunca configurado" em vez de "pausado". Migration agora faz backfill (`ativado_em = criado_em` para quem já estava ativo).
- `/admin/dashboard` não tinha nenhuma indicação de configuração pendente pra quem já tem empresa (só o hub isolado tinha) — reaproveitada a mesma lógica de status (`_status_configuracao_bot`) num card no topo do dashboard.
- Hub `/admin/configurar-bot` mostrava a mesma mensagem ("Tudo pronto pra ativar") tanto pra quem nunca ativou quanto pra quem só pausou — agora distingue usando `ativado_em`, já existente mas não aproveitado nessa tela.

### Alterado

- **Reformulação completa da jornada de onboarding, landing page e ativação do bot.** `/` deixou de redirecionar pra login/onboarding e virou uma landing page pública de verdade (hero, como funciona, benefícios reais, FAQ, CTAs separados de "criar conta"/"entrar"). `/onboarding` deixou de cadastrar empresa — agora só cria a conta da pessoa (nome, e-mail, senha); a empresa é cadastrada depois, já logada, em `/admin/empresas/cadastrar` (novo). `usuarios_painel.empresa_id` passou a ser opcional (migration `ALTER COLUMN ... DROP NOT NULL` em Postgres) — um usuário pode existir sem empresa vinculada; nesse estado, `/admin/dashboard` mostra um CTA único ("Cadastrar minha empresa") e qualquer outra rota do painel redireciona de volta pra lá (guard centralizado em `require_admin`, sem precisar editar rota por rota). Empresas passam a nascer com `ativo=False` — **conectar o WhatsApp não ativa o bot sozinho** — e um novo hub `/admin/configurar-bot` mostra o checklist real (mensagens do bot, serviços, horários) até tudo estar pronto pra apertar "Ativar bot" (`POST /admin/empresas/{id}/ativar`/`/pausar`, acessível também ao admin da própria empresa, não só ao superadmin). Novo campo `Empresa.ativado_em` distingue "nunca configurado" de "pausado depois de já ter estado no ar". Removidas as rotas/templates antigos `/onboarding/configurar`, `/onboarding/conectar*` e `/onboarding/sucesso` — o fluxo de QR code passou a reaproveitar só `/admin/empresas/{id}/conectar`, já existente, eliminando a duplicação entre as duas versões paralelas de conectar o WhatsApp.
- Instruções passo a passo (abrir WhatsApp → Dispositivos conectados → Conectar dispositivo → escanear), tratamento de expiração do QR code (~55s, com botão pra gerar um novo) e erro visível quando "gerar novo código" falha (antes falhava em silêncio) em `templates/partials/qrcode_connect.html`.

### Adicionado

- Slug da empresa é gerado automaticamente a partir do nome digitado (JS no onboarding público e em `/admin/empresas/nova`) — remove acentos, espaços e símbolos, convertendo para o formato exigido (`a-z0-9-`) sem o usuário precisar entender a regra. Se o slug for editado manualmente, o preenchimento automático para de sobrescrever. Quando um slug inválido ainda chega ao servidor, a mensagem de erro agora sugere um valor pronto para usar.
- Checagem prévia de instância já existente na Evolution API antes de `criar_instancia` (`instancia_existe`, novo helper em `integrations/evolution_client.py`): antes, um slug que já tinha uma instância associada (ex.: sobra de uma tentativa anterior) fazia a Evolution API recusar com "Forbidden", sem explicar o motivo. Agora a mensagem é direta: "Já existe uma instância de WhatsApp com o identificador '...'".
- Placeholders e textos de ajuda em campos de formato não óbvio que faltavam (ex.: telefone WhatsApp em `/admin/empresas/nova`, que já existiam no onboarding público).
- Recuperação de senha self-service para usuários do painel (`/admin/esqueci-senha` + `/admin/redefinir-senha`): token de uso único com validade de 1 hora, guardado como hash (nunca em texto puro), enviado por e-mail via SMTP genérico (novo módulo `integrations/email_client.py`, usa só `smtplib` da stdlib — funciona com Gmail, SendGrid, Mailgun, SES etc.). A resposta do pedido de redefinição é sempre a mesma mensagem, exista ou não o e-mail, para não vazar quais usuários têm cadastro. Novas variáveis opcionais `SMTP_*` no `.env` — sem configurar, a tela continua funcionando e só não envia o e-mail (fica registrado no log). Superadmin (login via `.env`) não passa por esse fluxo.
- Onboarding público cria o usuário `admin` da empresa automaticamente (nome, e-mail e senha coletados no passo 2, junto com a operação) e já autentica a sessão no painel ao final — não depende mais de um superadmin cadastrar esse usuário manualmente em `/admin/usuarios` depois. E-mail duplicado é validado antes mesmo de chamar a Evolution API.
- Conexão automática do WhatsApp via Evolution API: o onboarding público (`/onboarding`) agora cria e conecta a instância sozinho (QR code + código de pareamento exibidos na hora, com polling até a conexão abrir), sem precisar mais criar a instância manualmente fora do sistema. Nova ação `/admin/empresas/{id}/conectar` no painel para reconectar o WhatsApp de uma empresa já existente (sessão caiu, celular trocado etc.). Novo módulo `integrations/evolution_client.py`. Requer a variável de ambiente `PUBLIC_BASE_URL` (nova, obrigatória).
- Papéis e permissões no painel administrativo: cada empresa cliente pode ter usuários próprios (tabela `usuarios_painel`, senha com hash PBKDF2), com papel `admin` (acesso completo à própria empresa, inclusive gestão de outros usuários) ou `operador` (dia a dia — agenda, clientes, atendimento — sem exclusões, configurações ou gestão de usuários). O login único do `.env` (`ADMIN_USERNAME`/`ADMIN_PASSWORD`) passa a ser o superadmin de bootstrap, com acesso a todas as empresas. Nova tela `/admin/usuarios`; `/admin/empresas` e `/admin/configuracoes` (config global do sistema) ficam restritas ao superadmin. Corrige de passagem dois pontos que confiavam sem validar em `empresa_id` vindo de query/form nas rotas de atualização de status de agendamento e de solicitação de atendimento.
- Cadastro manual de cliente final direto pelo painel (`/admin/clientes/novo`), sem depender do cliente iniciar a conversa pelo WhatsApp. Telefone é normalizado (apenas dígitos) e validado contra duplicidade por empresa.

### Corrigido

- Cadastro de empresa (onboarding público e `/admin/empresas/nova`) mostrava sempre a mesma mensagem genérica quando a conexão com o WhatsApp falhava, escondendo a causa real (Evolution API fora do ar vs. recusa da API por número já em uso, chave inválida etc.). Nova exceção `EvolutionAPIConexaoError` separa falha de rede (mensagem genérica, pedir para tentar de novo) de recusa da API (mostra o motivo real devolvido pela Evolution). Conflito de slug na gravação também passou a ser logado (antes falhava silenciosamente nos logs).
- `tests/test_lembretes.py::test_reagendamento_reseta_lembrete_enviado_em` usava uma data hardcoded que expirou; passou a calcular a próxima segunda-feira dinamicamente.

### Alterado

- Reorganizado `bot-app/` em pacotes por responsabilidade: `core/` (config, banco, modelos, schema, redis), `services/` (regras de negócio), `integrations/` (clientes de APIs externas) e `scripts/` (utilitários de linha de comando).
- Rotas de `main.py` e `admin.py` migradas para injeção de dependência do FastAPI (`Depends(get_db)`, `Depends(require_admin)`), eliminando abertura/fechamento manual de sessão em cada rota.
- `integrations/meta_client.py` centraliza o envio HTTP para a Graph API em um único helper com tratamento de falha de rede, em vez de três blocos quase idênticos.
- Comparação de senha do painel administrativo passou a usar `hmac.compare_digest` (evita timing attack).
- Duplicação eliminada em `services/agenda.py` (`_parse_lista_dias` era idêntica a `_parse_lista_inteiros`).
- Suíte de testes consolidada em `tests/conftest.py` (ambiente de bootstrap, lista de módulos recarregados e `FakeRedis` deixaram de estar duplicados em 10 arquivos de teste diferentes).
- Documentação reorganizada: `README.md` reescrito como porta de entrada; conteúdo técnico aprofundado movido para `docs/architecture.md` e `docs/deployment.md`.

### Corrigido

- Bootstrap de schema (`core/schema.py`) usava `BOOLEAN DEFAULT 1` em uma migration manual — sintaxe aceita pelo SQLite mas rejeitada pelo PostgreSQL. Corrigido para `TRUE`/`FALSE` via `core/db_compat.sql_bool()`, com verificação real contra um PostgreSQL em container.
- `print()` de depuração no caminho do webhook e do cliente da Meta substituídos por `logging` (nível `debug`), evitando saída não controlada em produção.
- Scripts `scripts/pausar.py` e `scripts/retomar.py` não tratavam o caso de a empresa de seed não existir (erro não tratado); agora emitem uma mensagem clara e saem com código de erro.

### Removido

- `bot-app/database.py.bak` (arquivo morto versionado por engano).
- `evolution/conversa.py` e `evolution/botoes.json` / `botoes_meta.json` — protótipo superado pela máquina de estados atual em `bot-app/conversa.py`; os JSONs continham um número de telefone real hardcoded.
- Diretório `.claude/` (configuração local de ferramentas de desenvolvimento) removido do controle de versão.

### Segurança

- Domínio de produção real removido do `Caddyfile` versionado (substituído por placeholder); caminho/usuário reais removidos de `bot-app.service`.

## [0.5.0] - 2026-08-03

### Adicionado

- Configurações operacionais (Meta, IA, lembretes, palavra de ativação) editáveis em `/admin/configuracoes`, com efeito imediato sem reiniciar o processo.

### Corrigido

- Correções gerais de bugs no painel e no fluxo de configuração.

## [0.4.0] - 2026-08-03

### Adicionado

- Painel de clientes (busca, ordenação, ficha de detalhe).
- Lembretes automáticos de agendamento via template da Meta.
- Camada de IA (NLU) opcional como fallback da máquina de estados.
- Base de conhecimento por empresa e página de insights automáticos.

## [0.3.0] - 2026-07-31

### Adicionado

- Fluxo de atendimento humano com fila de solicitações e mudança de status.
- Painel funcional com cadastro de empresas, serviços e clientes.
- Integração completa com a Meta Graph API para mensagens interativas.

## [0.2.0] - 2026-07-25

### Adicionado

- `bot-app.service` (systemd) para supervisão do processo em produção.

### Corrigido

- Rede Docker (`host.docker.internal`) e restrição de portas expostas publicamente.

## [0.1.0] - 2026-07-25

### Adicionado

- Primeira versão: infraestrutura da Evolution API e bot com banco de dados multi-tenant.
