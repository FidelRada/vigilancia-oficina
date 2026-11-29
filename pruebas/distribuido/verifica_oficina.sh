#!/usr/bin/env bash
# Comprobaciones del lado OFICINA con la pila arriba (las corre D2; no se ejecutan en D0/D1). No imprime secretos. Sale 0 si todo cumple.
#  1) condo_ofi_* sanos; 2) solo condo_ofi_proxy publica puertos (en la IP esperada); 3) Odoo 8069 y Postgres 5432 no escuchan en el anfitrion;
#  4) el proxy de la oficina responde por HTTPS (y el HTTP plano no); 5) /web/database/ da 403; 6) con la CA de camaras, Odoo verifica al proxy de camaras
#  y con una CA falsa lo rechaza (usa solo el certificado publico).
set -u
RAIZ="$(cd "$(dirname "$0")/../.." && pwd)"; cd "$RAIZ"; . scripts/enlace.sh
rc=0; ok() { echo "OK    $1"; }; mal() { echo "FALLA $1"; rc=1; }
for c in postgres odoo proxy; do
  e=$(docker inspect -f '{{.State.Health.Status}}' "condo_ofi_$c" 2>/dev/null || echo ausente)
  [ "$e" = healthy ] && ok "condo_ofi_$c sano" || mal "condo_ofi_$c: $e"
done
pub=$(docker ps --filter name=condo_ofi_ --format '{{.Names}} {{.Ports}}' | grep -E '[0-9]+\.[0-9]+\.[0-9]+\.[0-9]+:[0-9]+->' | cut -d' ' -f1 | sort -u)
[ "$pub" = condo_ofi_proxy ] && ok "solo condo_ofi_proxy publica puertos" || mal "publican puertos: ${pub:-nadie}"
docker ps --filter name=condo_ofi_proxy --format '{{.Ports}}' | grep -qE "(^|, )${BIND_OFICINA}:${PUERTO_OFICINA}->443" && ok "proxy en ${BIND_OFICINA}:${PUERTO_OFICINA}" || mal "el proxy no esta en ${BIND_OFICINA}:${PUERTO_OFICINA}"
for pt in 8069 5432 80; do
  ss -ltn | awk '{print $4}' | grep -qE "[:.]$pt$" && mal "el puerto $pt escucha en el anfitrion" || ok "puerto $pt no escucha en el anfitrion"
done
c=$(curl -sk -o /dev/null -w '%{http_code}' "https://${BIND_OFICINA}:${PUERTO_OFICINA}/web/health"); [ "$c" = 200 ] && ok "/web/health por HTTPS: 200" || mal "/web/health: $c"
c=$(curl -sk -o /dev/null -w '%{http_code}' "https://${BIND_OFICINA}:${PUERTO_OFICINA}/web/database/manager"); [ "$c" = 403 ] && ok "/web/database/ bloqueado (403)" || mal "/web/database/manager: $c"
[ -s cache/ca/camaras_root.crt ] || { mal "falta cache/ca/camaras_root.crt (importa_ca.sh)"; exit 1; }
PRUEBA='import ssl,sys,urllib.request,os
u=os.environ["URL_CAMARAS"]+"/clip/prueba-verificacion"
try:
    c=ssl.create_default_context(cafile=sys.argv[1]); urllib.request.urlopen(u,timeout=8,context=c); print("HTTP 200")
except urllib.error.HTTPError as e: print("HTTP",e.code)      # 401/404 = la conexion TLS se verifico y llego al conector
except Exception as e: print("ERROR",type(e).__name__,type(getattr(e,"reason",e)).__name__)'
r=$(docker exec -e URL_CAMARAS="$URL_CAMARAS" condo_ofi_odoo python3 -c "$PRUEBA" /ca/camaras_root.crt 2>&1 | tail -1)
case "$r" in "HTTP "*) ok "Odoo verifica al proxy de camaras con su CA ($r)";; *) mal "Odoo->camaras con la CA correcta: $r";; esac
FALSA="$(mktemp -d)"; openssl req -x509 -newkey rsa:2048 -nodes -keyout "$FALSA/k" -out "$FALSA/falsa.crt" -subj "/CN=CA falsa" -days 1 >/dev/null 2>&1
docker cp "$FALSA/falsa.crt" condo_ofi_odoo:/tmp/falsa.crt >/dev/null 2>&1
r=$(docker exec -e URL_CAMARAS="$URL_CAMARAS" condo_ofi_odoo python3 -c "$PRUEBA" /tmp/falsa.crt 2>&1 | tail -1); rm -rf "$FALSA"
case "$r" in ERROR*) ok "con una CA falsa Odoo rechaza a camaras ($r)";; *) mal "con CA falsa no se rechazo: $r";; esac
exit $rc
