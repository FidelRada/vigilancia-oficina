#!/usr/bin/env bash
# Vuelve el servicio propio a la imagen anterior registrada (ID/digest en cache/anterior/<servicio>).
set -u
RAIZ="$(cd "$(dirname "$0")/.." && pwd)"; cd "$RAIZ"
SVC="${1:?servicio}"
. "$RAIZ/scripts/enlace.sh"
ANT=$(cat "cache/anterior/$SVC" 2>/dev/null) || { echo "no hay imagen anterior registrada para $SVC" >&2; exit 1; }
IMG=$(docker compose -f compose.yaml -p condo_ofi config --format json | python3 -c "import sys,json;print(json.load(sys.stdin)['services']['$SVC']['image'])")
docker image inspect "$ANT" >/dev/null 2>&1 || { echo "la imagen anterior $ANT ya no existe" >&2; exit 1; }
docker tag "$ANT" "$IMG"
docker compose -f compose.yaml -p condo_ofi up -d --no-deps --force-recreate --wait --wait-timeout "${ESPERA:-60}" "$SVC" || exit 1
echo "$(date -Is) $SVC revertido a $ANT" >> devsecops/entorno/imagenes_registradas.log
echo "ROLLBACK OK: $SVC vuelve a $ANT"
