#!/usr/bin/env bash
# Preparação única do servidor para o Vempra (Ubuntu 24.04 com nginx,
# PostgreSQL e certbot já instalados). Rodar como root:
#
#   sudo bash setup-servidor.sh vempra.exemplo.com
#
# Idempotente: pode rodar de novo (por exemplo, para acrescentar um domínio)
# sem apagar banco, segredos ou versões publicadas. Não mexe em outros sites
# do nginx, outros bancos ou outros serviços.
set -euo pipefail

DOMINIO="${1:?Informe o domínio: setup-servidor.sh vempra.exemplo.com}"
BASE=/opt/vempra
ENV_FILE=$BASE/shared/vempra.env
AQUI="$(cd "$(dirname "$0")" && pwd)"

id vempra >/dev/null 2>&1 || useradd --system --home-dir $BASE --shell /usr/sbin/nologin vempra
install -d -m 755 -o root -g root $BASE $BASE/releases
install -d -m 750 -o vempra -g vempra $BASE/shared
install -d -m 750 -o postgres -g postgres $BASE/backups

if ! sudo -u postgres psql -tAc "SELECT 1 FROM pg_roles WHERE rolname='vempra'" | grep -q 1; then
    SENHA_DB="$(openssl rand -hex 24)"
    sudo -u postgres psql -q -c "CREATE ROLE vempra LOGIN PASSWORD '$SENHA_DB'"
    sudo -u postgres psql -q -c "CREATE DATABASE vempra OWNER vempra"
else
    SENHA_DB=""
fi

if [ ! -f "$ENV_FILE" ]; then
    [ -n "$SENHA_DB" ] || { echo "Usuário vempra já existe no PostgreSQL mas $ENV_FILE não; recrie a senha manualmente." >&2; exit 1; }
    umask 077
    cat > "$ENV_FILE" <<ENV
DATABASE_URL=postgresql://vempra:$SENHA_DB@127.0.0.1:5432/vempra
PUBLIC_BASE_URL=https://$DOMINIO
ADMIN_USERNAME=admin
ADMIN_PASSWORD=$(openssl rand -base64 18 | tr -d '/+=')
SESSION_SECRET_KEY=$(openssl rand -hex 32)
# WhatsApp (Evolution API) e Redis desligados: deixe vazios até existirem.
REDIS_URL=
EVOLUTION_API_KEY=
WEBHOOK_SECRET=
# E-mail (Resend) opcional: confirmações, lembretes e recuperação de senha.
RESEND_API_KEY=
EMAIL_FROM_ENDERECO=
EMAIL_FROM_NOME=Vempra
ENV
    chown vempra:vempra "$ENV_FILE"
    chmod 600 "$ENV_FILE"
fi

install -m 644 "$AQUI/vempra.service" /etc/systemd/system/vempra.service
systemctl daemon-reload
systemctl enable vempra >/dev/null

if [ ! -f /etc/nginx/sites-available/vempra ]; then
    sed "s/DOMINIO/$DOMINIO/" "$AQUI/nginx-vempra.conf" > /etc/nginx/sites-available/vempra
    ln -sf /etc/nginx/sites-available/vempra /etc/nginx/sites-enabled/vempra
elif ! grep -q "$DOMINIO" /etc/nginx/sites-available/vempra; then
    echo "Domínio novo: acrescente $DOMINIO ao server_name de /etc/nginx/sites-available/vempra e rode o certbot." >&2
fi
nginx -t
systemctl reload nginx

certbot --nginx --non-interactive --redirect -d "$DOMINIO"

cat > /etc/cron.d/vempra-backup <<'CRON'
# Backup diário do banco do Vempra, mantido por 14 dias.
30 3 * * * postgres pg_dump -Fc vempra > /opt/vempra/backups/vempra-$(date +\%F).dump && find /opt/vempra/backups -name '*.dump' -mtime +14 -delete
CRON
chmod 644 /etc/cron.d/vempra-backup

echo "Servidor pronto. Publique uma versão com deploy/publicar.sh."
