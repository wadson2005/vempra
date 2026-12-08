# Implantação e manutenção

O Vempra roda numa VPS Ubuntu 24.04 pequena (1 vCPU, 1 GB de RAM), **compartilhada com outras aplicações**.
Por isso a implantação usa o que já existe na máquina (nginx, PostgreSQL 16, certbot, systemd), sem Docker,
sem Redis e sem Evolution API.

```
Internet ──HTTPS──> nginx (80/443) ──> 127.0.0.1:8002 uvicorn (systemd: vempra) ──> PostgreSQL 16 (banco vempra)
```

## Particularidades da VPS

- **Outras aplicações**: há outra API FastAPI em `127.0.0.1:8001`, sites estáticos (um deles é o
  `default_server` do nginx) e serviços próprios fora do nginx. O Vempra só acrescenta itens próprios:
  site `/etc/nginx/sites-available/vempra`, unit `vempra.service`, `/etc/cron.d/vempra-backup`, usuário de
  sistema `vempra`, papel e banco `vempra` no PostgreSQL e a pasta `/opt/vempra`. **Não edite a configuração
  global do nginx nem a dos outros sites**, e rode `nginx -t` antes de qualquer `reload`.
- **Memória**: cerca de 400 MB livres. O serviço tem `MemoryMax=300M` e usa cerca de 90 MB. Isso não comporta
  Evolution API + Redis (ver "Ligar o WhatsApp" abaixo).
- **Firewall (ufw)**: só SSH, nginx (80/443) e as portas das outras aplicações. A porta 8002 não fica exposta.
- **Domínio**: `vempra.wadson.studio` (DNS no name.com). O endereço provisório
  `vempra.177-153-203-15.sslip.io` continua no mesmo certificado, para links já enviados.
- **E-mail**: Resend com o domínio `vempra.wadson.studio` verificado (registros DKIM, SPF e DMARC próprios do
  subdomínio, sem afetar `wadson.studio`). Remetente `nao-responda@vempra.wadson.studio`. A chave fica só em
  `vempra.env` e é gravada por um script no servidor que não a exibe.
- Acesso administrativo ao servidor: SSH como `root` com chave.

## Layout no servidor

```
/opt/vempra/
├── current -> releases/<data>-<commit>   # versão no ar
├── releases/<data>-<commit>/             # código do bot-app + .venv próprio (3 últimas versões)
├── shared/vempra.env                     # segredos (600, dono vempra): banco, superadmin, sessão
└── backups/vempra-AAAA-MM-DD.dump        # pg_dump diário, 14 dias
```

Os segredos são gerados no próprio servidor por `setup-servidor.sh` e **nunca** vão para o Git. Para ver a
senha do superadmin (usuário `admin`):

```bash
ssh root@SERVIDOR "grep ADMIN_PASSWORD /opt/vempra/shared/vempra.env"
```

## Primeira instalação

Pré-requisitos: nginx, PostgreSQL, certbot com o plugin nginx, `python3-venv`, e o domínio apontando para o
servidor.

```bash
scp deploy/* root@SERVIDOR:/root/vempra-deploy/
ssh root@SERVIDOR "bash /root/vempra-deploy/setup-servidor.sh vempra.seu-dominio.com"
deploy/publicar.sh root@SERVIDOR
```

`setup-servidor.sh` é idempotente. Ele:

- cria o usuário de sistema, as pastas, o papel e o banco no PostgreSQL;
- gera o arquivo de ambiente;
- instala a unit systemd (habilitada no boot) e o site nginx;
- emite o certificado com redirecionamento HTTP→HTTPS e agenda o backup.

O schema do banco é criado pela própria aplicação ao iniciar (`ensure_schema`).

Página de demonstração (opcional, separada dos dados reais):

```bash
ssh root@SERVIDOR 'cd /opt/vempra/current && set -a && . /opt/vempra/shared/vempra.env && set +a && sudo -E -u vempra .venv/bin/python -m scripts.seed'
```

## Atualizar a aplicação

Com o código commitado (o script recusa alterações pendentes em `bot-app/`):

```bash
deploy/publicar.sh root@SERVIDOR
```

O script:

1. envia o `HEAD` de `bot-app/` para uma pasta nova em `releases/` e instala as dependências num `.venv` próprio;
2. troca o link `current` de forma atômica e reinicia o serviço;
3. espera `/readyz` responder. Se não responder, mostra o log e volta para a versão anterior.

A interrupção é de 2 a 3 segundos. Migrations rodam sozinhas na inicialização.

Rollback manual para uma versão anterior:

```bash
ssh root@SERVIDOR 'ls -1dt /opt/vempra/releases/*'
ssh root@SERVIDOR 'ln -sfn /opt/vempra/releases/<versao> /opt/vempra/current && systemctl restart vempra'
```

## Operação

| Tarefa | Comando (no servidor) |
|---|---|
| Situação | `systemctl status vempra` · `curl -s localhost:8002/readyz` |
| Logs da aplicação | `journalctl -u vempra -f` |
| Logs do nginx | `/var/log/nginx/access.log`, `/var/log/nginx/error.log` |
| Reiniciar | `systemctl restart vempra` |
| Editar configuração | `nano /opt/vempra/shared/vempra.env && systemctl restart vempra` |
| Backup manual | `sudo -u postgres pg_dump -Fc vempra > /opt/vempra/backups/manual-$(date +%F).dump` |
| Renovação do HTTPS | automática (timer/cron do certbot); teste com `certbot renew --dry-run` |

### Restaurar um backup

A restauração **substitui** os dados atuais. Faça antes um backup manual.

```bash
systemctl stop vempra
sudo -u postgres pg_restore --clean --if-exists -d vempra /opt/vempra/backups/vempra-AAAA-MM-DD.dump
systemctl start vempra
```

Os backups ficam no mesmo disco do servidor. Para sobreviver à perda da VPS, copie-os periodicamente para
fora dela, por exemplo com `scp root@SERVIDOR:/opt/vempra/backups/*.dump .`.

### Trocar para o domínio definitivo

Depois de criar o registro DNS `A vempra.wadson.studio → IP do servidor`:

1. Acrescente o nome ao `server_name` em `/etc/nginx/sites-available/vempra`.
2. Rode `nginx -t && systemctl reload nginx`.
3. Rode `certbot --nginx --redirect -d vempra.wadson.studio`.
4. Mude `PUBLIC_BASE_URL` em `vempra.env` e reinicie o serviço.

Links de autoatendimento já enviados com o endereço antigo continuam funcionando enquanto ele ficar no
`server_name`.

### Ligar o e-mail

Preencha `RESEND_API_KEY` e `EMAIL_FROM_ENDERECO` (o domínio do remetente precisa estar verificado no Resend)
em `vempra.env` e reinicie o serviço. A partir daí saem:

- confirmações de agendamento, remarcação e cancelamento, para o cliente e para o e-mail do estabelecimento;
- lembretes;
- recuperação de senha.

### Ligar o WhatsApp

O canal exige a Evolution API (com seu próprio PostgreSQL e Redis, ver `evolution/docker-compose.yml`), que
não cabe na memória desta VPS junto das outras aplicações. Caminhos possíveis: uma VPS maior ou separada para
a Evolution, ou um provedor gerenciado. Com ela no ar, preencha `EVOLUTION_URL`, `EVOLUTION_API_KEY`,
`WEBHOOK_SECRET` (`openssl rand -hex 32`) e, de preferência, `REDIS_URL`, e reinicie. O painel passa a mostrar
a etapa "Conectar WhatsApp".
