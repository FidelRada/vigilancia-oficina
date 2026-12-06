#!/usr/bin/env bash
# Recrea una base desechable e instala condo_incidencias SIN los datos de demostracion de Odoo (S1: sin admin/admin, demo/demo ni portal/portal).
# (--pruebas pasa --db-filter a la base de prueba: odoo.conf filtra ^condo_dist$ y las pruebas HTTP de una base condo_dist_* recibian 303.)
# Despues carga SOLO los usuarios y datos de demostracion del plan (modulo demo/demo.xml: admin01, revisor01, consulta01, residente01,
# suplente02, vivienda, consentimiento) y fija la clave del usuario tecnico `admin` desde secrets/odoo_admin_clave (aleatoria, ignorada por git).
# Al terminar REINICIA condo_ofi_odoo y espera a que quede healthy (si no, un worker HTTP queda con el registro viejo y da 404 en /json/2/condo.*).
# Requiere postgres y odoo de condo_ofi en marcha. La base de la oficina es `condo_dist` (nunca `condo`, que es de mvp2).
# Uso: odoo_db.sh [--pruebas] [--sin-demo-condo] [--bd NOMBRE] [--recrea-base-confirmo]
#   La base `condo_dist` solo se recrea con --recrea-base-confirmo (se BORRA); sin esa bandera el nombre por defecto es condo_dist_nueva.
set -eu
RAIZ="$(cd "$(dirname "$0")/.." && pwd)"
PRUEBAS=0; DEMO_CONDO=1; BD=""; CONFIRMO=0
while [ $# -gt 0 ]; do case "$1" in
  --pruebas) PRUEBAS=1;; --sin-demo-condo) DEMO_CONDO=0;; --recrea-base-confirmo) CONFIRMO=1;;
  --bd) BD="${2:?falta el nombre}"; shift;; *) echo "opcion desconocida: $1" >&2; exit 2;; esac; shift; done
[ -z "$BD" ] && BD=$([ "$CONFIRMO" = 1 ] && echo condo_dist || echo condo_dist_nueva)
case "$BD" in condo_dist|condo_dist_[a-z0-9_]*) ;; *) echo "nombre de base no permitido: $BD (solo condo_dist o condo_dist_*)" >&2; exit 2;; esac
[ "$BD" = condo_dist ] && [ "$CONFIRMO" != 1 ] && { echo "ERROR: recrear la base condo_dist la BORRA; usa --recrea-base-confirmo" >&2; exit 2; }
[ -s "$RAIZ/secrets/odoo_admin_clave" ] || "$RAIZ/scripts/gen_secrets.sh" >/dev/null
docker exec condo_ofi_postgres psql -U odoo -d postgres -qc "SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname='$BD' AND pid<>pg_backend_pid()" >/dev/null
docker exec condo_ofi_postgres psql -U odoo -d postgres -qc "DROP DATABASE IF EXISTS $BD"
# Sin demo: en Odoo 19 la bandera es todo o nada (si se cargara, traeria admin/admin, demo/demo y portal/portal); no se pasa --with-demo.
docker exec condo_ofi_odoo odoo -c /tmp/odoo.conf -d "$BD" -i condo_incidencias --without-demo=all --stop-after-init --http-port=8070 \
  --workers=0 --max-cron-threads=0 2>&1
# Datos de demostracion del PLAN (no los de Odoo): se cargan aparte desde demo/demo.xml.
if [ "$DEMO_CONDO" = 1 ]; then
docker exec -i condo_ofi_odoo odoo shell -c /tmp/odoo.conf -d "$BD" --http-port=8070 --workers=0 --max-cron-threads=0 >/dev/null <<'PY'
from odoo.tools import convert_file
e = env(su=True, context=dict(env.context, install_demo=True))
convert_file(e, "condo_incidencias", "demo/demo.xml", {}, "init", True)  # D3: sin el argumento `kind` (obsoleto en Odoo 19: imprimia un traceback de DeprecationWarning)
env.cr.commit()
PY
echo "datos de demostracion del plan cargados (demo/demo.xml)"
fi
"$RAIZ/scripts/rota_credenciales.sh" --bd "$BD"
if [ "$PRUEBAS" = 1 ]; then
docker exec condo_ofi_odoo odoo -c /tmp/odoo.conf -d "$BD" -u condo_incidencias --test-enable --test-tags /condo_incidencias --stop-after-init \
  --db-filter="^${BD}\$" --http-interface=127.0.0.1 --http-port=8070 --workers=0 --max-cron-threads=0 2>&1
fi
# Los workers HTTP de Odoo que ya estaban en marcha conservan el registro (modelos y rutas) anterior a la recreacion de la base:
# uno de ellos respondia 404 en /json/2/condo.* hasta reiniciar. Se reinicia el contenedor y se espera a que quede healthy.
echo "reiniciando condo_ofi_odoo para que sus workers HTTP carguen el registro nuevo de la base $BD..."
docker restart condo_ofi_odoo >/dev/null
for _ in $(seq 1 60); do
  estado=$(docker inspect -f '{{if .State.Health}}{{.State.Health.Status}}{{else}}{{.State.Status}}{{end}}' condo_ofi_odoo 2>/dev/null || echo desconocido)
  [ "$estado" = healthy ] && { echo "condo_ofi_odoo healthy: base $BD lista (workers con el registro nuevo)"; exit 0; }
  sleep 5
done
echo "ERROR: condo_ofi_odoo no quedo healthy tras 5 min (estado: $estado); revisa 'docker logs condo_ofi_odoo'" >&2
exit 1
