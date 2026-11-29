# Credenciales por defecto de Odoo (S1, cierre de la Fase 3)

> Documento heredado de mvp2 (c0b117f). Aqui la base es `condo_dist`, el puerto es el de `.env.ejemplo` y los scripts estan en `scripts/` de este repo.

Hallazgo: la base `condo` se creaba con los datos de demostracion de Odoo y aceptaba `admin/admin` (superusuario, uid 2),
`demo/demo` y `portal/portal`, alcanzables por `127.0.0.1:28443`. Evidencia: `evidencia/S1_antes.txt` (reproduccion) y `evidencia/S1_despues.txt`.

## Base nueva
`scripts/odoo_db.sh` instala `condo_incidencias` con `--without-demo=all` (en Odoo 19 la bandera es todo o nada), carga aparte solo
`demo/demo.xml` del modulo (admin01, revisor01, suplente02, consulta01, residente01, vivienda, consentimiento) y llama a
`scripts/rota_credenciales.sh`. Recrear `condo` exige `--recrea-condo-confirmo` (la borra); sin esa bandera el nombre por defecto es `condo_nueva`.
`scripts/gen_secrets.sh` crea `secrets/odoo_admin_clave` (32 caracteres aleatorios, ignorado por git).

## Base existente (sin recrearla ni borrarla)
`scripts/rota_credenciales.sh --bd condo` (usa `odoo shell` con `env.su`, no imprime claves, idempotente):
1. pone en `admin` la clave de `secrets/odoo_admin_clave`;
2. desactiva `demo` y `portal` (solo si vienen del modulo `base`) con una clave aleatoria que no se guarda.
Comprobacion: `python3 pruebas/e2e/t3s1_credenciales_defecto.py` (admin/admin, demo/demo y portal/portal ya no entran; admin01, revisor01,
consulta01, residente01 y suplente02 siguen entrando) y `devsecops/politica/check_policy.py` (regla S1 sobre `odoo_db.sh` y `gen_secrets.sh`).

## Lo que NO cambia (declarado)
- Los usuarios de demostracion del plan conservan las claves `Demo-...` publicas de `demo.xml`: son de demostracion, no de operacion.
- En la base `condo` vieja quedan otros registros de la demostracion de Odoo (contactos, empleados...) porque no se recrea; solo se neutralizan
  los usuarios con clave por defecto. Una base nueva ya no los trae.
- La clave de `admin` no caduca ni rota sola; la rotacion es manual con el mismo script tras regenerar el secreto (`gen_secrets.sh --forzar`).
