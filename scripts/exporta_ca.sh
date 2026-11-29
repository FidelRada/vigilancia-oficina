#!/usr/bin/env bash
# Deja la CA PUBLICA del proxy de la oficina (certificado raiz de Caddy, nunca la clave) en un archivo para copiarlo a camaras, donde se monta
# de solo lectura como ODOO_CA. La clave privada de la CA nunca sale del volumen del proxy. Requiere condo_ofi_proxy en marcha.
# Uso: exporta_ca.sh [DESTINO]   (defecto: cache/exporta/oficina_root.crt; DESTINO puede ser un archivo o una carpeta)
# Modo simulado (las dos pilas en esta computadora): `exporta_ca.sh ../camaras/cache/ca/oficina_root.crt` la entrega a camaras.
set -eu
RAIZ="$(cd "$(dirname "$0")/.." && pwd)"
DEST="${1:-$RAIZ/cache/exporta/oficina_root.crt}"; [ -d "$DEST" ] && DEST="$DEST/oficina_root.crt"
mkdir -p "$(dirname "$DEST")"
for i in $(seq 1 30); do
  docker exec condo_ofi_proxy test -f /data/caddy/pki/authorities/local/root.crt 2>/dev/null && break; sleep 1
done
docker cp condo_ofi_proxy:/data/caddy/pki/authorities/local/root.crt "$DEST"
chmod 644 "$DEST"; chmod 755 "$(dirname "$DEST")"
openssl x509 -in "$DEST" -noout -subject -enddate
echo "CA publica de la oficina en: $DEST (copiala a camaras/cache/ca/oficina_root.crt o ejecuta camaras/scripts/importa_ca.sh)"
