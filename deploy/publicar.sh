#!/usr/bin/env bash
# Publica a versão atual (HEAD) do bot-app no servidor, sem parar o site
# antes de a nova versão estar instalada:
#
#   deploy/publicar.sh root@IP-DO-SERVIDOR
#
# Cada publicação vira /opt/vempra/releases/<data>-<commit> com seu próprio
# ambiente Python; o link /opt/vempra/current passa a apontar para ela e o
# serviço é reiniciado. Se a verificação de saúde falhar, volta para a versão
# anterior. Mantém as 3 últimas versões para rollback manual.
set -euo pipefail

DESTINO="${1:?Uso: deploy/publicar.sh usuario@servidor}"
cd "$(git rev-parse --show-toplevel)"

if [ -n "$(git status --porcelain -- bot-app)" ]; then
    echo "Há alterações não commitadas em bot-app/; publique só código commitado." >&2
    exit 1
fi

VERSAO="$(date +%Y%m%d-%H%M%S)-$(git rev-parse --short HEAD)"
echo "Publicando $VERSAO em $DESTINO"

git archive --format=tar HEAD:bot-app | ssh "$DESTINO" "
set -euo pipefail
DIR=/opt/vempra/releases/$VERSAO
mkdir -p \$DIR && tar -x -C \$DIR
rm -rf \$DIR/tests
python3 -m venv \$DIR/.venv
\$DIR/.venv/bin/pip install --quiet --disable-pip-version-check -r \$DIR/requirements.txt
ANTERIOR=\$(readlink -f /opt/vempra/current || true)
ln -sfn \$DIR /opt/vempra/current.novo && mv -T /opt/vempra/current.novo /opt/vempra/current
systemctl restart vempra
for i in \$(seq 1 20); do
    sleep 1
    if curl -fsS http://127.0.0.1:8002/readyz >/dev/null 2>&1; then
        echo 'Nova versão no ar:'; curl -sS http://127.0.0.1:8002/readyz; echo
        ls -1dt /opt/vempra/releases/* | tail -n +4 | xargs -r rm -rf
        exit 0
    fi
done
echo 'Verificação de saúde falhou; voltando para a versão anterior.' >&2
journalctl -u vempra -n 30 --no-pager >&2
if [ -n \"\$ANTERIOR\" ] && [ -d \"\$ANTERIOR\" ]; then
    ln -sfn \$ANTERIOR /opt/vempra/current.novo && mv -T /opt/vempra/current.novo /opt/vempra/current
    systemctl restart vempra
fi
exit 1
"
