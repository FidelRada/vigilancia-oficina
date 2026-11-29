#!/usr/bin/env bash
# Genera los secretos de ESTE lado (oficina) en secrets/ (ignorado por git), con fecha de creacion y caducidad. No imprime valores.
# No sobrescribe un secreto existente salvo con --forzar. Contrasenas de 32 caracteres (minimo exigido: 12).
#   postgres_password, odoo_admin_passwd, odoo_admin_clave  (solo de esta computadora)
#   token_clip_servicio  (COMPARTIDO con camaras: debe ser IGUAL en ambas; si ya existe alli, copiarlo con --token-desde ARCHIVO)
#   odoo_bot_api_key     la crea Odoo (scripts/gen_bot_key.sh) y se copia a secrets/ del repo camaras.
# Uso: gen_secrets.sh [--forzar] [--token-desde ARCHIVO]
set -eu
RAIZ="$(cd "$(dirname "$0")/.." && pwd)"
DIR="$RAIZ/secrets"; mkdir -p "$DIR"; chmod 700 "$DIR"
FORZAR=0; DESDE=""
while [ $# -gt 0 ]; do case "$1" in
  --forzar) FORZAR=1;; --token-desde) DESDE="${2:?falta el archivo}"; shift;; *) echo "opcion desconocida: $1" >&2; exit 2;; esac; shift; done
ahora=$(date +%F)
gen() { LC_ALL=C tr -dc 'A-Za-z0-9' </dev/urandom | head -c 32; }
crea() { # nombre dias
  local f="$DIR/$1"
  if [ -e "$f" ] && [ "$FORZAR" = 0 ]; then echo "existe, no se sobrescribe: $1"; return; fi
  ( umask 022; gen > "$f"; printf 'creado=%s\ncaduca=%s\n' "$ahora" "$(date -d "+$2 days" +%F)" > "$f.meta" )
  echo "creado: $1 (caduca en $2 dias)"
}
crea postgres_password 365
crea odoo_admin_passwd 365
crea odoo_admin_clave 365      # S1: clave del usuario tecnico `admin` de la base (la fija odoo_db.sh o rota_credenciales.sh)
if [ -n "$DESDE" ]; then
  [ -s "$DESDE" ] || { echo "ERROR: no existe o esta vacio $DESDE" >&2; exit 2; }
  ( umask 022; cp -- "$DESDE" "$DIR/token_clip_servicio"; [ -f "$DESDE.meta" ] && cp -- "$DESDE.meta" "$DIR/token_clip_servicio.meta" || printf 'creado=%s\ncaduca=%s\n' "$ahora" "$(date -d "+365 days" +%F)" > "$DIR/token_clip_servicio.meta" )
  echo "token_clip_servicio copiado desde $DESDE (compartido con camaras)"
else
  crea token_clip_servicio 365
fi
