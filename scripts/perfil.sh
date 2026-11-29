#!/usr/bin/env bash
# Arranque del repo «oficina»: oficina | pipeline. Proyecto Compose condo_ofi; el `down` NO lleva -v (se conservan los volumenes).
# Uso: perfil.sh oficina [servicio ...]  |  perfil.sh --seco oficina (solo valida)  |  perfil.sh pipeline (apaga la pila; los escaneres son efimeros)
# Orden de arranque del sistema distribuido: PRIMERO la oficina y despues las camaras.
# Cerrojo flock propio (.pila.lock). Exige >= 2 GiB libres para arrancar.
set -eu
RAIZ="$(cd "$(dirname "$0")/.." && pwd)"; cd "$RAIZ"
if [ -z "${CONDO_OFI_LOCK:-}" ]; then
  exec 9>"$RAIZ/.pila.lock"; flock -w 600 9 || { echo "ERROR: otro arranque tiene el cerrojo .pila.lock" >&2; exit 1; }
  export CONDO_OFI_LOCK=1
fi
. "$RAIZ/scripts/enlace.sh"
P=condo_ofi
CF=(-f compose.yaml); for x in ${COMPOSE_EXTRA:-}; do CF+=(-f "$x"); done
SECO=0; [ "${1:-}" = "--seco" ] && { SECO=1; shift; }
PERFIL="${1:-}"; shift || true
case "$PERFIL" in oficina|pipeline) ;; *) echo "perfil invalido: '$PERFIL' (oficina|pipeline)" >&2; exit 2;; esac
for s in gitleaks semgrep trivy; do
  if [ -n "$(docker ps -q --filter "label=com.docker.compose.project=$P" --filter "label=com.docker.compose.service=$s")" ]; then
    echo "ERROR: hay un contenedor del perfil pipeline ('$s') encendido; no se mezclan perfiles." >&2; exit 1
  fi
done
if [ "$SECO" = 0 ]; then
  docker compose "${CF[@]}" -p "$P" --profile pipeline down --remove-orphans
fi
if [ "$PERFIL" = oficina ]; then
  if [ "$SECO" = 0 ] && ss -ltn | awk '{print $4}' | grep -qE "[:.]$PUERTO_OFICINA$"; then echo "ERROR: el puerto $PUERTO_OFICINA esta ocupado" >&2; exit 1; fi
  for f in postgres_password odoo_admin_passwd token_clip_servicio odoo_admin_clave; do
    [ -s "secrets/$f" ] || { echo "ERROR: falta secrets/$f (scripts/gen_secrets.sh; token_clip_servicio debe ser IGUAL al de camaras)" >&2; exit 1; }
  done
  [ -s cache/ca/camaras_root.crt ] || echo "aviso: falta cache/ca/camaras_root.crt (CA del proxy de camaras; scripts/importa_ca.sh). Sin ella Odoo rechaza abrir clips (falla cerrado)." >&2
fi
mkdir -p cache/ca; chmod 755 cache cache/ca
docker compose "${CF[@]}" -p "$P" --profile "$PERFIL" config >/dev/null
echo "perfil $PERFIL (ENLACE=$ENLACE): configuracion valida"
[ "$SECO" = 1 ] && exit 0
[ "$PERFIL" = pipeline ] && exit 0
libre=$(/usr/bin/free -m | awk '/^Mem:/{print $7}')
[ "$libre" -ge 2048 ] || { echo "ERROR: solo hay ${libre} MiB libres; hacen falta 2048" >&2; exit 1; }
crea_red_enlace
docker compose "${CF[@]}" -p "$P" --profile "$PERFIL" up -d --wait "$@"
# Si la base ya existe, deja condo.conector_url y condo.conector_ca coherentes con ENLACE (idempotente).
if docker exec condo_ofi_postgres psql -U odoo -d postgres -qtAc "SELECT 1 FROM pg_database WHERE datname='condo_dist'" 2>/dev/null | grep -q 1; then
  "$RAIZ/scripts/fija_enlace.sh" || echo "aviso: no se pudieron fijar los parametros del enlace (fija_enlace.sh)" >&2
else
  echo "aviso: la base condo_dist no existe: crear con scripts/odoo_db.sh --recrea-base-confirmo y luego scripts/fija_enlace.sh" >&2
fi
echo "oficina arriba: https://$( [ "$ENLACE" = lan ] && echo "$IP_OFICINA" || echo 127.0.0.1 ):$PUERTO_OFICINA . Siguiente: scripts/exporta_ca.sh y copiar la CA a camaras."
