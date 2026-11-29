#!/usr/bin/env bash
# Respaldo de la base `condo_dist` (pg_dump -Fc) con purga de copias de mas de 90 dias.
# Uso: backup.sh            -> volcado + purga
#      backup.sh --solo-copia -> solo volcado (lo usa devsecops/despliega.sh)
#      backup.sh --purga    -> solo purga
# Variables: BACKUP_DIR (defecto <raiz>/backups, ignorada por git), BACKUP_DIAS (90),
#   BACKUP_AHORA (fecha ISO simulada SOLO para la purga/pruebas; no cambia el reloj del anfitrion),
#   BACKUP_CMD_DUMP (orden que escribe el volcado en stdout; defecto pg_dump dentro de condo_ofi_postgres).
# La frontera: una copia se elimina si su edad es MAYOR que 90 dias (91 se elimina; 89 y 90 exactos se conservan).
# La edad sale de la FECHA DEL NOMBRE (condo_YYYYMMDDTHHMMSSZ.dump), no del mtime. Solo se tocan archivos con ese patron.
# Las copias retienen evidencia hasta 90 dias (Q07, declarado en LIMITES.md). Cifras de una laptop.
set -euo pipefail
umask 077
RAIZ="$(cd "$(dirname "$0")/.." && pwd)"
DIR="${BACKUP_DIR:-$RAIZ/backups}"
DIAS="${BACKUP_DIAS:-90}"
case "$DIAS" in ''|*[!0-9]*) echo "BACKUP_DIAS invalido" >&2; exit 2;; esac
MODO="${1:-todo}"

ahora_epoch() { if [ -n "${BACKUP_AHORA:-}" ]; then date -u -d "$BACKUP_AHORA" +%s; else date -u +%s; fi; }

volcado() {
  mkdir -p -- "$DIR"; chmod 700 -- "$DIR"
  local marca destino tmp
  marca="$(date -u +%Y%m%dT%H%M%SZ)"
  destino="$DIR/condo_${marca}.dump"
  tmp="$(mktemp -- "$DIR/.parcial.XXXXXX")"
  if [ -n "${BACKUP_CMD_DUMP:-}" ]; then
    bash -c "$BACKUP_CMD_DUMP" > "$tmp" || { rm -f -- "$tmp"; echo "respaldo FALLIDO: la orden de volcado fallo" >&2; return 1; }
  else
    docker exec condo_ofi_postgres pg_dump -U odoo -Fc condo_dist > "$tmp" || { rm -f -- "$tmp"; echo "respaldo FALLIDO: pg_dump fallo" >&2; return 1; }
  fi
  [ -s "$tmp" ] || { rm -f -- "$tmp"; echo "respaldo FALLIDO: volcado vacio" >&2; return 1; }
  chmod 600 -- "$tmp"
  mv -n -- "$tmp" "$destino" || { rm -f -- "$tmp"; echo "respaldo FALLIDO: no se pudo mover" >&2; return 1; }
  echo "respaldo creado: $destino ($(stat -c %s -- "$destino") bytes)"
}

purga() {
  [ -d "$DIR" ] || { echo "purga: sin carpeta $DIR, nada que hacer"; return 0; }
  local ahora limite f base ymd hms fecha ep borradas=0 conservadas=0
  ahora="$(ahora_epoch)"; limite=$(( DIAS * 86400 ))
  while IFS= read -r -d '' f; do
    base="${f##*/}"
    if [[ ! "$base" =~ ^condo_([0-9]{8})T([0-9]{6})Z\.dump$ ]]; then continue; fi
    ymd="${BASH_REMATCH[1]}"; hms="${BASH_REMATCH[2]}"
    fecha="${ymd:0:4}-${ymd:4:2}-${ymd:6:2} ${hms:0:2}:${hms:2:2}:${hms:4:2} UTC"
    if ! ep="$(date -u -d "$fecha" +%s 2>/dev/null)"; then echo "purga: fecha invalida en '$base', se conserva" >&2; continue; fi
    if [ "$ep" -gt "$ahora" ]; then echo "purga: '$base' tiene fecha futura, se conserva" >&2; conservadas=$((conservadas+1)); continue; fi
    if [ $(( ahora - ep )) -gt "$limite" ]; then
      rm -f -- "$f"; borradas=$((borradas+1)); echo "purga: eliminada $base"
    else
      conservadas=$((conservadas+1))
    fi
  done < <(find "$DIR" -maxdepth 1 -type f -name 'condo_*.dump' -print0)
  echo "purga: $borradas eliminadas, $conservadas conservadas (limite $DIAS dias)"
}

case "$MODO" in
  --solo-copia) volcado ;;
  --purga) purga ;;
  todo) volcado; purga ;;
  *) echo "uso: $0 [--solo-copia|--purga]" >&2; exit 2 ;;
esac
