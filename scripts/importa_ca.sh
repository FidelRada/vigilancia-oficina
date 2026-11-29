#!/usr/bin/env bash
# Instala la CA PUBLICA del proxy de camaras (exportada con camaras/scripts/exporta_ca.sh) en cache/ca/camaras_root.crt, de donde Odoo la monta
# de solo lectura (condo.conector_ca = /ca/camaras_root.crt). Valida que sea un certificado X.509 de CA y no contenga clave privada.
# Uso: importa_ca.sh ARCHIVO.crt
set -eu
RAIZ="$(cd "$(dirname "$0")/.." && pwd)"
SRC="${1:?uso: importa_ca.sh ARCHIVO.crt}"
[ -s "$SRC" ] || { echo "ERROR: no existe o esta vacio: $SRC" >&2; exit 2; }
grep -q "PRIVATE KEY" "$SRC" && { echo "ERROR: el archivo contiene una clave privada; solo se importa el certificado publico" >&2; exit 2; }
openssl x509 -in "$SRC" -noout >/dev/null 2>&1 || { echo "ERROR: no es un certificado X.509 valido" >&2; exit 2; }
openssl x509 -in "$SRC" -noout -text | grep -q "CA:TRUE" || { echo "ERROR: el certificado no es de una CA" >&2; exit 2; }
mkdir -p "$RAIZ/cache/ca"; chmod 755 "$RAIZ/cache" "$RAIZ/cache/ca"
install -m 644 "$SRC" "$RAIZ/cache/ca/camaras_root.crt"
openssl x509 -in "$RAIZ/cache/ca/camaras_root.crt" -noout -subject -enddate
echo "CA de camaras instalada en cache/ca/camaras_root.crt (Odoo la lee en cada peticion de clip; no hace falta reiniciar)"
