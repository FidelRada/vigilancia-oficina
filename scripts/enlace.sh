#!/usr/bin/env bash
# Se carga con `. scripts/enlace.sh` (no se ejecuta). Lee .env, valida ENLACE e IP y exporta las variables que usa compose.yaml:
#   RED_ENLACE, BIND_OFICINA, PUERTO_OFICINA, SAN_IP_OFICINA, SNI_DEFECTO_OFICINA, URL_CAMARAS, PUERTO_CAMARAS.
# Crea la red Docker de enlace si falta. Modo simulado: condo_dist_enlace (10.80.0.0/24, no internal, compartida con el repo camaras).
# Modo lan: condo_ofi_salida (10.79.9.0/24), solo para que Odoo y el proxy tengan salida hacia la LAN; nada mas se publica.
RAIZ="${RAIZ:-$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)}"
[ -f "$RAIZ/.env" ] || { cp "$RAIZ/.env.ejemplo" "$RAIZ/.env"; echo "aviso: se creo .env desde .env.ejemplo; revisalo (ENLACE, IP_OFICINA, IP_CAMARAS)" >&2; }
set -a; . "$RAIZ/.env"; set +a
ENLACE="${ENLACE:-simulado}"
ipv4() { [[ "$1" =~ ^([0-9]{1,3}\.){3}[0-9]{1,3}$ ]] && [ "$1" != 0.0.0.0 ] && [[ ! "$1" =~ ^127\. ]] && [[ ! "$1" =~ (^|\.)(25[6-9]|2[6-9][0-9]|[3-9][0-9][0-9])(\.|$) ]]; }   # D3: cada octeto <= 255
puerto() { [[ "$1" =~ ^[0-9]{2,5}$ ]] && [ "$1" -ge 1 ] && [ "$1" -le 65535 ]; }
PUERTO_CAMARAS="${PUERTO_CAMARAS:-38444}"; PUERTO_OFICINA="${PUERTO_OFICINA:-38443}"
puerto "$PUERTO_CAMARAS" && puerto "$PUERTO_OFICINA" || { echo "ERROR: PUERTO_CAMARAS/PUERTO_OFICINA invalido" >&2; return 2; }
case "$ENLACE" in
  simulado)
    RED_ENLACE=condo_dist_enlace; SUBRED_ENLACE=10.80.0.0/24
    BIND_OFICINA=127.0.0.1; URL_CAMARAS=https://cam.condo.local:8443
    SAN_IP_OFICINA=127.0.0.10; SNI_DEFECTO_OFICINA=127.0.0.1;;
  lan)
    ipv4 "${IP_CAMARAS:-}" && ipv4 "${IP_OFICINA:-}" || { echo "ERROR: ENLACE=lan exige IP_OFICINA e IP_CAMARAS validas (IPv4 concretas; ni 0.0.0.0 ni 127.x)" >&2; return 2; }
    RED_ENLACE=condo_ofi_salida; SUBRED_ENLACE=10.79.9.0/24
    BIND_OFICINA="$IP_OFICINA"; URL_CAMARAS="https://$IP_CAMARAS:$PUERTO_CAMARAS"
    SAN_IP_OFICINA="$IP_OFICINA"; SNI_DEFECTO_OFICINA="$IP_OFICINA"
    ip -4 -o addr 2>/dev/null | grep -qw "$IP_OFICINA" || echo "aviso: $IP_OFICINA no es una direccion de esta computadora" >&2;;
  *) echo "ERROR: ENLACE='$ENLACE' (simulado|lan)" >&2; return 2;;
esac
export RED_ENLACE BIND_OFICINA PUERTO_OFICINA URL_CAMARAS SAN_IP_OFICINA SNI_DEFECTO_OFICINA PUERTO_CAMARAS ENLACE
crea_red_enlace() {
  docker network inspect "$RED_ENLACE" >/dev/null 2>&1 && return 0
  docker network create --driver bridge --subnet "$SUBRED_ENLACE" "$RED_ENLACE" >/dev/null && echo "red de enlace creada: $RED_ENLACE ($SUBRED_ENLACE)"
}
