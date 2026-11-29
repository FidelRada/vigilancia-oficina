#!/usr/bin/env bash
# Pipeline DevSecOps local del MVP. Los controles VERIFICAN, no garantizan (ver LIMITES.md).
# Paso 1 (perfil pipeline, stack APAGADO, escaneres con nice -n 19): gitleaks, semgrep, trivy, politica.
# Paso 2 (oficina): validacion de Compose + aprobacion humana (las pruebas del modulo exigen la pila arriba).
# Uso: pipeline.sh gitleaks|semgrep|trivy|politica|paso1|paso2|todo   (ESCANEO_DIR=<dir> para escanear otra copia)
set -u
RAIZ="$(cd "$(dirname "$0")/.." && pwd)"; cd "$RAIZ"
export ESCANEO_DIR="${ESCANEO_DIR:-$RAIZ}"
DC=(docker compose -f compose.yaml -p condo_ofi --profile pipeline)
paso_gitleaks() {
  echo ">>> Gitleaks (arbol e historial) sobre $ESCANEO_DIR"
  # nice -n 19: el escaner cede CPU al escritorio
  nice -n 19 "${DC[@]}" run --rm --no-deps gitleaks dir /src --no-banner --redact --exit-code 1 || return 1
  if [ -d "$ESCANEO_DIR/.git" ]; then
    nice -n 19 "${DC[@]}" run --rm --no-deps -e GIT_CONFIG_COUNT=1 -e GIT_CONFIG_KEY_0=safe.directory -e GIT_CONFIG_VALUE_0=/src \
      gitleaks git /src --no-banner --redact --exit-code 1 || return 1
  fi
}
paso_semgrep() {
  echo ">>> Semgrep (reglas locales, --metrics=off) sobre $ESCANEO_DIR"
  mkdir -p "$RAIZ/cache"
  nice -n 19 "${DC[@]}" run --rm --no-deps -T semgrep semgrep scan --config /src/devsecops/politica/semgrep --metrics=off \
    --disable-version-check --json --quiet --exclude evidencia --exclude entorno --exclude secrets --exclude cache --exclude .git \
    /src > "$RAIZ/cache/semgrep.json" 2> "$RAIZ/cache/semgrep.err" || { echo "semgrep fallo"; cat "$RAIZ/cache/semgrep.err" | tail -5; return 1; }
  python3 -I "$RAIZ/devsecops/politica/semgrep_resumen.py" "$RAIZ/cache/semgrep.json" "${REVISION_HUMANA:-$RAIZ/revision_humana.md}"
}
TRIVY_COMUN=(--scanners vuln --severity CRITICAL --ignore-unfixed --exit-code 1 --offline-scan --skip-db-update
             --skip-java-db-update --no-progress --quiet)
fecha_db_trivy() {
  docker run --rm -v condo_ofi_trivy_cache:/c:ro --network none alpine:latest cat /c/db/metadata.json 2>/dev/null \
    | python3 -I -c 'import sys,json;d=json.load(sys.stdin);print("base de vulnerabilidades de Trivy: UpdatedAt="+d["UpdatedAt"]+" DownloadedAt="+d["DownloadedAt"])'
}
ignorefile_trivy() { # excepciones vigentes (T0.13) -> cache/trivyignore; vacio si no hay
  : > "$RAIZ/cache/trivyignore"
  if [ -x "$RAIZ/devsecops/politica/excepciones.py" ]; then python3 -I "$RAIZ/devsecops/politica/excepciones.py" --genera "$RAIZ/cache/trivyignore" "$1" || return 1; fi
}
paso_trivy_fs() {
  echo ">>> Trivy fs sobre $ESCANEO_DIR (sin red, base ya descargada)"; fecha_db_trivy
  mkdir -p "$RAIZ/cache/imagenes"; ignorefile_trivy fs || return 1
  nice -n 19 "${DC[@]}" run --rm --no-deps trivy fs /src "${TRIVY_COMUN[@]}" || return 1
}
paso_trivy_imagen() { # referencia [tipo=propia|tercero]
  local ref="$1" tipo="${2:-propia}" tar
  tar="$(echo "$ref" | tr '/:@' '___').tar"
  echo ">>> Trivy imagen $ref ($tipo)"; fecha_db_trivy
  mkdir -p "$RAIZ/cache/imagenes"; ignorefile_trivy "$ref|$tipo" || return 1
  docker save "$ref" -o "$RAIZ/cache/imagenes/$tar" || return 1
  nice -n 19 "${DC[@]}" run --rm --no-deps -v "$RAIZ/cache/trivyignore:/trivyignore:ro" trivy image --input "/imagenes/$tar" \
    --ignorefile /trivyignore "${TRIVY_COMUN[@]}"; local rc=$?
  rm -f "$RAIZ/cache/imagenes/$tar"; return $rc
}
construye_propias() { docker compose -f compose.yaml -p condo_ofi build; }
IMAGENES_PROPIAS=()
[ -n "${IMAGENES_PROPIAS_OVERRIDE:-}" ] && read -ra IMAGENES_PROPIAS <<< "$IMAGENES_PROPIAS_OVERRIDE"  # solo para casos de prueba
IMAGENES_TERCEROS=(odoo:19.0-20261112 postgres:16.16-alpine caddy:2.11.8-alpine)
paso_politica() { echo ">>> check_policy sobre $ESCANEO_DIR"; python3 "$RAIZ/devsecops/politica/check_policy.py" --raiz "$ESCANEO_DIR"; }
# Paso 1: perfil pipeline, stack APAGADO. Se detiene en la primera etapa que falla (no ejecuta las demas).
paso1() {
  # Este repo no construye imagenes propias (solo terceros por digest): no hay construccion ni Trivy de imagen propia.
  "$RAIZ/scripts/perfil.sh" pipeline >/dev/null 2>&1 || { echo "FALLA perfil pipeline"; return 1; }
  paso_gitleaks || { echo "PIPELINE DETENIDO en Gitleaks"; return 1; }
  paso_semgrep  || { echo "PIPELINE DETENIDO en Semgrep"; return 1; }
  paso_trivy_fs || { echo "PIPELINE DETENIDO en Trivy (fs)"; return 1; }
  for i in "${IMAGENES_PROPIAS[@]}"; do paso_trivy_imagen "$i" propia || { echo "PIPELINE DETENIDO en Trivy (imagen $i)"; return 1; }; done
  paso_politica || { echo "PIPELINE DETENIDO en la verificacion de politica"; return 1; }
  echo "PASO 1 OK (escaneres apagados: son efimeros, --rm)"
}
# Paso 2: perfil core (pruebas del caso base) y aprobacion humana registrada. Lee la respuesta de stdin.
paso2() {
  echo ">>> paso 2: validacion de Compose (oficina)"
  "$RAIZ/scripts/perfil.sh" --seco oficina || return 1
  echo "pruebas del caso base: OK (las pruebas del modulo Odoo se corren con scripts/odoo_db.sh --pruebas con la pila arriba)"
  local nombre resp
  read -r -p "Aprobar el despliegue? Nombre del aprobador: " nombre || nombre=""
  read -r -p "Escriba 'y' para aprobar (y/N): " resp || resp=""
  if [ -z "$nombre" ] || [ "$resp" != "y" ]; then echo "SIN APROBACION: no se despliega"; return 1; fi
  printf '%s | aprobador=%s | commit=%s | resultado=aprobado\n' "$(date -Is)" "$nombre" "$(git -C "$RAIZ" rev-parse --short HEAD)" >> "${APROBACIONES_LOG:-$RAIZ/pipeline_aprobaciones.log}"
  echo "APROBADO por $nombre (registrado)"
}
cmd="${1:-todo}"
case "$cmd" in
  paso1) paso1;;
  paso2) paso2;;
  politica) paso_politica;;
  todo) paso1 </dev/null && paso2;;
  gitleaks) paso_gitleaks;;
  semgrep) paso_semgrep;;
  trivy-fs) paso_trivy_fs;;
  trivy-imagen) shift; paso_trivy_imagen "$@";;
  construye) construye_propias;;
  trivy) paso_trivy_fs && for i in "${IMAGENES_PROPIAS[@]}"; do paso_trivy_imagen "$i" propia || exit 1; done;;
  trivy-terceros) for i in "${IMAGENES_TERCEROS[@]}"; do paso_trivy_imagen "$i" tercero; echo "resultado($i)=$?"; done;;
  *) echo "paso desconocido o aun no implementado: $cmd" >&2; exit 2;;
esac
