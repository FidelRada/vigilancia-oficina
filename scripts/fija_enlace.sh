#!/usr/bin/env bash
# Fija en la base condo_dist los parametros del enlace hacia camaras (idempotente; no imprime secretos):
#   condo.conector_url = URL_CAMARAS (simulado: https://cam.condo.local:8443; lan: https://IP_CAMARAS:PUERTO_CAMARAS)
#   condo.conector_ca  = /ca/camaras_root.crt (CA publica del proxy de camaras, montada de solo lectura; ver importa_ca.sh)
# Requiere condo_ofi_odoo en marcha y la base creada. Uso: fija_enlace.sh
set -eu
RAIZ="$(cd "$(dirname "$0")/.." && pwd)"; . "$RAIZ/scripts/enlace.sh"
[[ "$URL_CAMARAS" =~ ^https://[A-Za-z0-9.-]+(:[0-9]{2,5})?$ ]] || { echo "ERROR: URL_CAMARAS invalida: $URL_CAMARAS" >&2; exit 2; }
export URL_CAMARAS
docker exec -i -e URL_CAMARAS condo_ofi_odoo odoo shell -c /tmp/odoo.conf -d condo_dist --http-port=8070 --workers=0 --max-cron-threads=0 >/dev/null 2>&1 <<'PY'
import os
P = env["ir.config_parameter"].sudo()
P.set_param("condo.conector_url", os.environ["URL_CAMARAS"])
P.set_param("condo.conector_ca", "/ca/camaras_root.crt")
env.cr.commit()
PY
echo "enlace fijado: condo.conector_url=$URL_CAMARAS condo.conector_ca=/ca/camaras_root.crt"
