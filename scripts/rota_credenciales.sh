#!/usr/bin/env bash
# S1: quita las credenciales por defecto de Odoo de una base YA creada, sin recrearla ni borrarla.
#   - la clave del usuario tecnico `admin` pasa a ser la de secrets/odoo_admin_clave (aleatoria, ignorada por git);
#   - los usuarios `demo` y `portal` de los datos de demostracion de Odoo (xmlid del modulo base) se DESACTIVAN y se les pone
#     una clave aleatoria que no se guarda (nadie debe entrar con ellos).
# Se ejecuta con `odoo shell` (env.su); no imprime ninguna clave. Idempotente. Uso: rota_credenciales.sh [--bd condo_dist]
# Los usuarios de demostracion del plan (admin01, revisor01, consulta01, residente01, suplente02) NO se tocan: sus claves
# `Demo-...` estan en demo.xml (publicas, de demostracion) y se declaran en LIMITES.md.
set -eu
RAIZ="$(cd "$(dirname "$0")/.." && pwd)"
BD=condo_dist
[ "${1:-}" = "--bd" ] && BD="${2:?falta el nombre de la base}"
case "$BD" in condo_dist|condo_dist_*) ;; *) echo "base no permitida: $BD" >&2; exit 2;; esac
SEC="$RAIZ/secrets/odoo_admin_clave"
[ -s "$SEC" ] || { echo "falta $SEC: ejecuta scripts/gen_secrets.sh" >&2; exit 3; }
export ODOO_ADMIN_CLAVE; ODOO_ADMIN_CLAVE="$(cat "$SEC")"
docker exec -i -e ODOO_ADMIN_CLAVE condo_ofi_odoo odoo shell -c /tmp/odoo.conf -d "$BD" --http-port=8070 --workers=0 --max-cron-threads=0 >/dev/null <<'PY'
import os, secrets
U = env["res.users"].sudo().with_context(active_test=False)
clave = os.environ["ODOO_ADMIN_CLAVE"]
assert len(clave) >= 12
admin = U.search([("login", "=", "admin")])
if admin:
    admin.write({"password": clave})
# solo los usuarios que vienen de los datos de demostracion de Odoo (xmlid del modulo base) y cuyo login sea demo/portal
for x in env["ir.model.data"].sudo().search([("model", "=", "res.users"), ("module", "=", "base")]):
    u = U.browse(x.res_id).exists()
    if u and u.login in ("demo", "portal"):
        u.write({"password": secrets.token_urlsafe(24), "active": False})
env.cr.commit()
PY
echo "rota_credenciales: base=$BD admin con la clave de secrets/odoo_admin_clave; demo y portal desactivados con clave aleatoria no guardada"
