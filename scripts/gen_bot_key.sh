#!/usr/bin/env bash
# Genera la clave de API del usuario `bot_conector` DENTRO de Odoo (caducidad 89 dias, A11/RNF-21) y la guarda SOLO en
# secrets/odoo_bot_api_key (+ .meta). La clave nunca se imprime. Revoca las claves anteriores del bot. Requiere odoo en marcha y la base `condo_dist`.
# La clave debe COPIARSE a la computadora de camaras (secrets/odoo_bot_api_key del repo camaras): `--copia-a DIR` la copia (modo simulado:
# --copia-a ../camaras/secrets); en dos computadoras, copiarla con scp. Solo se copia el archivo; nada se imprime.
# Uso: gen_bot_key.sh [DIAS] [--copia-a DIR]
set -eu
RAIZ="$(cd "$(dirname "$0")/.." && pwd)"; cd "$RAIZ"
DIAS=89; COPIA=""
while [ $# -gt 0 ]; do case "$1" in --copia-a) COPIA="${2:?falta la carpeta}"; shift;; [0-9]*) DIAS="$1";; *) echo "opcion desconocida: $1" >&2; exit 2;; esac; shift; done
SAL="$(mktemp)"; chmod 600 "$SAL"
docker exec -i condo_ofi_odoo odoo shell -c /tmp/odoo.conf -d condo_dist --http-port=8070 --workers=0 --max-cron-threads=0 2>/dev/null >"$SAL" <<PY
import datetime
bot = env.ref('condo_incidencias.usuario_bot')
env['res.users.apikeys'].sudo().search([('user_id', '=', bot.id)]).sudo().unlink()
k = env['res.users.apikeys'].with_user(bot).sudo()._generate(None, 'conector (MVP)', datetime.datetime.now() + datetime.timedelta(days=$DIAS))
env.cr.commit()
print('CLAVE_BOT=' + k)
PY
CLAVE="$(grep -o 'CLAVE_BOT=.*' "$SAL" | head -1 | cut -d= -f2-)"; rm -f "$SAL"
[ -n "$CLAVE" ] || { echo "no se obtuvo la clave" >&2; exit 1; }
umask 077; printf '%s' "$CLAVE" > secrets/odoo_bot_api_key
printf 'creado=%s\ncaduca=%s\n' "$(date +%F)" "$(date -d "+$DIAS days" +%F)" > secrets/odoo_bot_api_key.meta
echo "clave del bot generada: $(wc -c < secrets/odoo_bot_api_key) caracteres; caduca $(date -d "+$DIAS days" +%F)"
if [ -n "$COPIA" ]; then
  [ -d "$COPIA" ] || { echo "ERROR: no existe la carpeta $COPIA" >&2; exit 2; }
  # install -m 0644: con cp el destino heredaba el modo 0600 del origen y el usuario del contenedor del conector no podia leer el secreto
  install -m 0644 -- secrets/odoo_bot_api_key "$COPIA/odoo_bot_api_key"; install -m 0644 -- secrets/odoo_bot_api_key.meta "$COPIA/odoo_bot_api_key.meta"
  echo "clave copiada a $COPIA (sin imprimirla)"
fi
