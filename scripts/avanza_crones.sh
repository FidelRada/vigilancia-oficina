#!/usr/bin/env bash
# T3.9: invoca los crones del modulo POR METODO dentro del contenedor de Odoo (odoo shell), sin esperar al planificador y SIN tocar el reloj
# del anfitrion ni el de ningun contenedor. Opcion --escala N: aplica el factor de escala (condo.escala_tiempo) SOLO dentro de esta
# transaccion: se fija, se corren los crones y se restaura el valor anterior ANTES de confirmar, de modo que el factor distinto de 1 nunca
# queda visible para los workers ni persiste (un factor olvidado borraria evidencia real). Solo cambia lo que los crones borran.
# GUARDA (Fase 3, correccion D): con --escala mayor que 1 y los crones conservacion o escalar, el script SE NIEGA si la base tiene
# incidencias, evidencia o accesos (el factor los borraria en minutos); hay que recrear la base limpia (scripts/odoo_db.sh) o, sabiendo lo
# que se borra, pasar --confirmo-borrado.
# Uso: avanza_crones.sh [--escala N] [--confirmo-borrado] [conservacion|escalar|metadatos|reintenta ...]   (por defecto: conservacion)
# Requiere postgres y odoo de condo_ofi en marcha.
set -eu
ESCALA=""
CONFIRMO=0
CRONES=()
while [ $# -gt 0 ]; do
  case "$1" in
    --escala) ESCALA="${2:-}"; shift 2 || { echo "falta el valor de --escala" >&2; exit 2; };;
    --confirmo-borrado) CONFIRMO=1; shift;;
    conservacion|escalar|metadatos|reintenta) CRONES+=("$1"); shift;;
    *) echo "uso: $0 [--escala N] [conservacion|escalar|metadatos|reintenta ...]" >&2; exit 2;;
  esac
done
[ ${#CRONES[@]} -gt 0 ] || CRONES=(conservacion)
if [ -n "$ESCALA" ]; then
  # numero decimal positivo, 1 a 10000 (la misma validacion que hace el modulo); nada de texto libre dentro del codigo inyectado
  [[ "$ESCALA" =~ ^[0-9]+(\.[0-9]+)?$ ]] || { echo "ERROR: --escala debe ser un numero entre 1 y 10000" >&2; exit 2; }
  awk -v e="$ESCALA" 'BEGIN{exit !(e>=1 && e<=10000)}' || { echo "ERROR: --escala fuera de 1 a 10000" >&2; exit 2; }
fi
docker inspect -f '{{.State.Running}}' condo_ofi_odoo 2>/dev/null | grep -q true || { echo "ERROR: condo_ofi_odoo no esta en marcha" >&2; exit 1; }
RELOJ_ANTES="$(date -u +%s)"
CODIGO="$(cat <<PY
import logging
P = env['ir.config_parameter'].sudo()
original = P.get_param('condo.escala_tiempo', '1')
escala = "$ESCALA"
confirmo = $CONFIRMO
crones = "${CRONES[*]}".split()
if escala and float(escala) > 1 and not confirmo and ('conservacion' in crones or 'escalar' in crones):
    cr = env.cr
    cr.execute("SELECT (SELECT count(*) FROM condo_incidencia), (SELECT count(*) FROM condo_evidencia), (SELECT count(*) FROM condo_registro_acceso)")
    inc, ev, acc = cr.fetchone()
    if inc or ev or acc:
        print('>>RECHAZADO: la base tiene %d incidencias, %d evidencias y %d accesos que el factor %s borraria; no se ejecuta' % (inc, ev, acc, escala))
        raise SystemExit(0)
try:
    if escala:
        P.set_param('condo.escala_tiempo', escala)
    I = env['condo.incidencia']
    print('>>escala efectiva:', I._escala())
    for c in "${CRONES[*]}".split():
        if c == 'conservacion':
            print('>>conservacion:', I._cron_conservacion())
        elif c == 'escalar':
            print('>>escalar:', I._cron_escalar_y_archivar())
        elif c == 'metadatos':
            print('>>metadatos:', I._cron_metadatos())
        elif c == 'reintenta':
            print('>>reintenta:', env['condo.orden_borrado']._cron_reintenta_fallidas())
finally:
    P.set_param('condo.escala_tiempo', original)     # el factor vuelve a su valor ANTES de confirmar
env.cr.commit()
print('>>escala confirmada en la base:', env['ir.config_parameter'].sudo().get_param('condo.escala_tiempo', '1'))
PY
)"
SAL="$(printf '%s\n' "$CODIGO" | docker exec -i condo_ofi_odoo odoo shell -c /tmp/odoo.conf -d condo_dist --http-port=8070 --workers=0 --max-cron-threads=0 2>&1 || true)"
printf '%s\n' "$SAL" | grep '^>>' | sed 's/^>> *//'
printf '%s\n' "$SAL" | grep -q '^>>RECHAZADO' && { echo "ERROR: ejecucion rechazada por la guarda (ver arriba); no se toco nada" >&2; exit 2; }
RELOJ_DESPUES="$(date -u +%s)"
echo "reloj del anfitrion: este script no lo toca (ni date -s ni faketime); transcurrieron $((RELOJ_DESPUES - RELOJ_ANTES)) s entre el inicio y el fin"
printf '%s\n' "$SAL" | grep -q 'escala confirmada en la base' || { echo "ERROR: el shell no termino; salida:" >&2; printf '%s\n' "$SAL" | tail -15 >&2; exit 1; }
