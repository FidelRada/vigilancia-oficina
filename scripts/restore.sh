#!/usr/bin/env bash
# T3.13 (autoria, Ola 2): restaura una copia `pg_dump -Fc` y REAPLICA los borrados del libro externo del conector, para que
# lo descartado o archivado no reaparezca (R12, PT-PRI-04, RNF-29). Cifras de una laptop; los controles verifican, no garantizan.
#
# Uso: restore.sh [opciones] COPIA.dump
#   --destino BASE        base destino. Defecto: condo_restore. Solo se aceptan `condo_restore*` y, con bandera explicita, `condo_dist`.
#   --sobre-base-confirmo   OBLIGATORIA para restaurar sobre `condo_dist` (destruye la base viva; antes hace una copia de seguridad previa).
#   --libro ARCHIVO.json  OBLIGATORIO (salvo --seco): libro exportado en CAMARAS con `docker exec condo_cam_conector python -m conector_condo.cli libro --reaplicables`.
#   --libro-revocaciones ARCHIVO.jsonl  usa un libro de revocaciones exportado antes (por defecto se lee del volumen de Odoo).
#   --bd-origen BASE      base cuyas revocaciones se reaplican (defecto: condo_dist).
#   --conector-detenido-confirmo  OBLIGATORIA sobre `condo_dist`: confirma que condo_cam_conector (otra computadora) ya esta detenido.
#   --libro-vacio-ok      acepta un libro sin ninguna entrada (F-1). Sin esta bandera un libro vacio falla cerrado (rc 4): si se perdio el
#                         volumen del conector no hay nada que reaplicar y la evidencia descartada reapareceria sin que nadie lo note.
#   --seco                valida y muestra el plan SIN ejecutar nada (cero llamadas a docker).
#
# Diseno (falla cerrado; toda validacion ocurre ANTES de cualquier accion destructiva):
#   1. valida la copia (existe, archivo regular, cabecera PGDMP) y el destino (lista cerrada) y la bandera;
#   2. lee y valida el libro (JSON; sin libro legible NO se declara exito). Un libro VACIO falla cerrado (rc 4) salvo --libro-vacio-ok.
#      Cada `motivo` debe estar en la lista permitida (descartada, archivada, vencida, plazo, confirmada) (F-2);
#   3. (el conector vive en la computadora de camaras: no se detiene desde aqui; se exige la confirmacion explicita y se levanta a mano);
#   4. recrea la base destino y corre pg_restore dentro de condo_ofi_postgres (sin contrasenas: el socket interno, como backup.sh);
#   5. CONTRATO con Odoo (se implementa en la Ola 5, T3.13 lado Odoo): `condo.orden_borrado.reaplicar_desde_libro(entradas)`,
#      invocado con `odoo shell` (NO JSON-2: no hay clave de API ni se expone a la red; no es metodo del bot);
#      entradas = [{incidencia_id|null, frigate_id, estado_final, motivo, orden_id|null, resultado}], ya filtradas a
#      resultado in (ejecutada, ya_inexistente, migrado). Por cada entrada: borra la evidencia de la incidencia (o la que tenga
#      ese frigate_id si incidencia_id es null), fija estado_final (descartada | archivada_sin_revisar) y crea la orden pendiente
#      si falta. Idempotente; ignora incidencias inexistentes en la copia. Devuelve
#      {"incidencias":n,"evidencia_borrada":n,"estados_fijados":n,"ordenes_creadas":n,"ignoradas":[...],"errores":[]};
#      S2: tambien `condo.consentimiento.reaplicar_revocaciones(entradas)` con el libro EXTERNO de revocaciones (solo ids, sin datos
#      personales; lo escribe Odoo tras cada revocacion en su volumen de datos): una copia anterior a la revocacion devolveria el
#      consentimiento, la imagen de referencia y los accesos con nombre. Un libro de revocaciones ausente o vacio solo da AVISO;
#      una linea ilegible falla cerrado (rc 4). Si se pierde el volumen de Odoo no hay nada que reaplicar (LIMITES.md).
#   6. verifica en la base restaurada (misma via): ninguna incidencia del libro conserva evidencia y todas tienen su estado final.
# Las entradas `fallida` NO se reaplican (el original sigue en el origen y la orden sigue abierta). No toca contenedores ajenos:
# los nombres admitidos empiezan por condo_ofi_. No usa secretos en claro. Las salidas largas van dentro del proyecto (cache/).
# Salidas: 0 ok; 2 uso o bandera; 3 copia; 4 libro; 5 pila/contenedores; 6 restauracion; 7 reaplicacion o verificacion.
set -euo pipefail
umask 077
RAIZ="$(cd "$(dirname "$0")/.." && pwd)"
PG="${RESTORE_PG:-condo_ofi_postgres}"; ODOO="${RESTORE_ODOO:-condo_ofi_odoo}"
for c in "$PG" "$ODOO"; do
  case "$c" in condo_ofi_*) ;; *) echo "restore: contenedor '$c' no pertenece a condo_ofi_ (se niega)" >&2; exit 2;; esac
done
BASE=condo_dist      # base de la oficina (MVP distribuido)

DESTINO="condo_restore"; REV_ARCH=""; BD_ORIGEN="$BASE"; VACIO_OK=0; SOBRE_CONDO=0; LIBRO_ARCH=""; SECO=0; CONECTOR_PARADO=0; COPIA=""
while [ $# -gt 0 ]; do
  case "$1" in
    --destino) [ $# -ge 2 ] || { echo "restore: --destino requiere un valor" >&2; exit 2; }; DESTINO="$2"; shift 2;;
    --sobre-base-confirmo) SOBRE_CONDO=1; shift;;
    --libro) [ $# -ge 2 ] || { echo "restore: --libro requiere un archivo" >&2; exit 2; }; LIBRO_ARCH="$2"; shift 2;;
    --libro-revocaciones) [ $# -ge 2 ] || { echo "restore: --libro-revocaciones requiere un archivo" >&2; exit 2; }; REV_ARCH="$2"; shift 2;;
    --bd-origen) [ $# -ge 2 ] || { echo "restore: --bd-origen requiere un valor" >&2; exit 2; }; BD_ORIGEN="$2"; shift 2;;
    --libro-vacio-ok) VACIO_OK=1; shift;;
    --conector-detenido-confirmo) CONECTOR_PARADO=1; shift;;
    --seco) SECO=1; shift;;
    -h|--help) sed -n 2,13p "$0"; exit 0;;
    --*) echo "restore: opcion desconocida '$1'" >&2; exit 2;;
    *) [ -z "$COPIA" ] || { echo "restore: solo una copia" >&2; exit 2; }; COPIA="$1"; shift;;
  esac
done
[ -n "$COPIA" ] || { echo "uso: $0 [--destino BASE] --libro ARCHIVO.json [--seco] COPIA.dump" >&2; exit 2; }

# ---- 1. destino y bandera ----
if [[ ! "$DESTINO" =~ ^[a-z][a-z0-9_]{0,40}$ ]]; then echo "restore: nombre de base invalido" >&2; exit 2; fi
if [ "$DESTINO" = "$BASE" ]; then
  [ "$SOBRE_CONDO" = 1 ] || { echo "restore: restaurar sobre '$BASE' exige --sobre-base-confirmo (por defecto se usa condo_restore)" >&2; exit 2; }
  # El conector corre en la OTRA computadora (camaras): esta oficina no puede detenerlo. Quien opera confirma que ya lo detuvo
  # (en camaras: docker stop condo_cam_conector) para que la reconciliacion no reinyecte eventos mientras se restaura.
  [ "$CONECTOR_PARADO" = 1 ] || { echo "restore: sobre '$BASE' detén antes condo_cam_conector en la computadora de camaras y pasa --conector-detenido-confirmo" >&2; exit 2; }
elif [[ "$DESTINO" =~ ^condo_restore[a-z0-9_]{0,20}$ ]]; then
  [ "$SOBRE_CONDO" = 0 ] || { echo "restore: --sobre-base-confirmo solo aplica con --destino $BASE" >&2; exit 2; }
else
  echo "restore: destino '$DESTINO' no permitido (solo condo_restore* o $BASE con bandera)" >&2; exit 2
fi

[[ "$BD_ORIGEN" =~ ^condo[a-z0-9_]{0,30}$ ]] || { echo "restore: --bd-origen invalido" >&2; exit 2; }
RUTA_LIBRO_REV="/var/lib/odoo/.local/share/Odoo/condo_libro_revocaciones.jsonl"

# ---- copia ----
[ -e "$COPIA" ] || { echo "restore: la copia no existe: $COPIA" >&2; exit 3; }
[ ! -L "$COPIA" ] && [ -f "$COPIA" ] || { echo "restore: la copia debe ser un archivo regular (no enlace)" >&2; exit 3; }
[ -s "$COPIA" ] || { echo "restore: la copia esta vacia" >&2; exit 3; }
[ "$(head -c 5 -- "$COPIA" 2>/dev/null | tr -d '\0')" = "PGDMP" ] || { echo "restore: la copia no tiene cabecera pg_dump -Fc (PGDMP)" >&2; exit 3; }

mkdir -p -- "$RAIZ/cache"
T="$(mktemp -d "$RAIZ/cache/restore.XXXXXX")"
EXITO=0; CLAVE_DESAJUSTADA=0
cierra() {
  local rc=$?
  rm -rf -- "$T"
  exit $rc
}
trap cierra EXIT

# ---- 2. libro (se lee ANTES de tocar nada) ----
LIBRO_JSON="$T/libro.json"
if [ -n "$LIBRO_ARCH" ]; then
  [ -f "$LIBRO_ARCH" ] && [ ! -L "$LIBRO_ARCH" ] || { echo "restore: libro no legible: $LIBRO_ARCH" >&2; exit 4; }
  cp -- "$LIBRO_ARCH" "$LIBRO_JSON"
elif [ "$SECO" = 1 ]; then
  echo "restore[seco]: falta --libro: el libro del conector vive en la computadora de camaras; se exporta alli con:"
  echo "restore[seco]:   docker exec condo_cam_conector python -m conector_condo.cli libro --reaplicables > libro.json   y se copia aqui"
  : > "$LIBRO_JSON"
else
  echo "restore: falta --libro ARCHIVO.json (falla cerrado). El libro del conector esta en la computadora de camaras:" >&2
  echo "restore:   docker exec condo_cam_conector python -m conector_condo.cli libro --reaplicables > libro.json   y copiarlo a esta oficina" >&2
  exit 4
fi

# Valida y normaliza: salida = entradas reaplicables (JSON, una lista) en $T/entradas.json; resumen a stdout.
if [ -s "$LIBRO_JSON" ] || [ "$SECO" = 0 ]; then
  python3 -I - "$LIBRO_JSON" "$T/entradas.json" "$VACIO_OK" <<'PY' || exit 4
import json, re, sys
ruta, salida, vacio_ok = sys.argv[1], sys.argv[2], sys.argv[3] == "1"
MOTIVOS = {"descartada", "archivada", "vencida", "plazo", "confirmada"}
ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
FINALES = {"descartada", "archivada_sin_revisar"}
# Solo descartada y archivada cierran la incidencia sin confirmar. vencida/plazo solo purgan evidencia (la incidencia sigue confirmada o abierta)
# y confirmada no borra nada en Odoo: el estado_final que arrastre el libro para esos motivos NO se aplica.
POR_MOTIVO = {"descartada": "descartada", "archivada": "archivada_sin_revisar"}
REAPLICABLES = {"ejecutada", "ya_inexistente", "migrado"}
def falla(m):
    print("restore: libro invalido: " + m, file=sys.stderr); sys.exit(4)
try:
    d = json.load(open(ruta, encoding="utf-8"))
except (OSError, ValueError) as e:
    falla("no es JSON legible (%s)" % type(e).__name__)
if not isinstance(d, dict) or not isinstance(d.get("libro"), list):
    falla("falta la clave 'libro' (lista)")
if not d["libro"] and not vacio_ok:
    falla("libro vacio (sin ninguna entrada): puede que se perdiera el volumen del conector y la evidencia descartada reaparecera; "
          "si es lo esperado, repetir con --libro-vacio-ok")
out, omitidas = [], {"fallida": 0, "otro": 0}
for i, e in enumerate(d["libro"]):
    if not isinstance(e, dict): falla("entrada %d no es objeto" % i)
    res = e.get("resultado")
    if res not in REAPLICABLES:
        omitidas["fallida" if res == "fallida" else "otro"] += 1; continue
    fid = e.get("frigate_id")
    if not isinstance(fid, str) or not ID.match(fid) or ".." in fid: falla("entrada %d: frigate_id invalido" % i)
    inc = e.get("incidencia_id")
    if inc is not None and (isinstance(inc, bool) or not isinstance(inc, int) or inc <= 0): falla("entrada %d: incidencia_id invalido" % i)
    orden = e.get("orden_id")
    if orden is not None and (isinstance(orden, bool) or not isinstance(orden, int)): falla("entrada %d: orden_id invalido" % i)
    motivo = e.get("motivo")
    if not isinstance(motivo, str) or motivo not in MOTIVOS: falla("entrada %d: motivo no permitido" % i)
    fin = e.get("estado_final") or POR_MOTIVO.get(motivo, "")
    if fin and fin not in FINALES: falla("entrada %d: estado_final '%s' no permitido" % (i, str(fin)[:30]))
    if motivo not in POR_MOTIVO: fin = ""
    out.append({"incidencia_id": inc, "frigate_id": fid, "estado_final": fin, "motivo": motivo, "orden_id": orden, "resultado": res})
# sin duplicados exactos (idempotencia)
vistos, unicas = set(), []
for e in out:
    k = (e["incidencia_id"], e["frigate_id"], e["estado_final"])
    if k not in vistos: vistos.add(k); unicas.append(e)
json.dump(unicas, open(salida, "w"))
print("restore: libro leido: %d entradas, %d reaplicables, %d fallidas omitidas, %d otras omitidas" %
      (len(d["libro"]), len(unicas), omitidas["fallida"], omitidas["otro"]))
PY
else
  echo '[]' > "$T/entradas.json"
fi
# ---- 2b. libro externo de revocaciones (S2): solo ids; se lee y valida ANTES de tocar nada ----
REV_JSONL="$T/revocaciones.jsonl"
if [ -n "$REV_ARCH" ]; then
  [ -f "$REV_ARCH" ] && [ ! -L "$REV_ARCH" ] || { echo "restore: libro de revocaciones no legible: $REV_ARCH" >&2; exit 4; }
  cp -- "$REV_ARCH" "$REV_JSONL"
elif [ "$SECO" = 1 ]; then
  : > "$REV_JSONL"
else
  docker exec "$ODOO" sh -c "if [ -f '$RUTA_LIBRO_REV' ]; then cat '$RUTA_LIBRO_REV'; else echo SIN_ARCHIVO; fi" > "$REV_JSONL" 2>"$T/rev.err" \
    || { echo "restore: no se pudo leer el libro de revocaciones de $ODOO (falla cerrado)" >&2; exit 4; }
  [ "$(head -c 11 "$REV_JSONL")" != "SIN_ARCHIVO" ] || : > "$REV_JSONL"
fi
python3 -I - "$REV_JSONL" "$T/revocaciones.json" "$BD_ORIGEN" <<'PY' || exit 4
import json, sys
ruta, salida, origen = sys.argv[1:4]
vistos, out, otras = set(), [], 0
for n, linea in enumerate(open(ruta, encoding="utf-8"), 1):
    if not linea.strip(): continue
    try: e = json.loads(linea)
    except ValueError: print("restore: libro de revocaciones ilegible en la linea %d" % n, file=sys.stderr); sys.exit(4)
    ok = isinstance(e, dict) and all(isinstance(e.get(k), int) and not isinstance(e.get(k), bool) and e[k] > 0 for k in ("consentimiento_id", "partner_id")) \
         and isinstance(e.get("bd"), str)
    if not ok: print("restore: libro de revocaciones invalido en la linea %d" % n, file=sys.stderr); sys.exit(4)
    if e["bd"] != origen: otras += 1; continue
    k = (e["consentimiento_id"], e["partner_id"])
    if k not in vistos: vistos.add(k); out.append({"consentimiento_id": k[0], "partner_id": k[1]})
json.dump(out, open(salida, "w"))
print("restore: libro de revocaciones leido: %d revocaciones de la base %s (%d de otras bases ignoradas)" % (len(out), origen, otras))
PY
NREV="$(python3 -I -c 'import json,sys;print(len(json.load(open(sys.argv[1]))))' "$T/revocaciones.json")"
[ "$NREV" != 0 ] || echo "restore: AVISO el libro de revocaciones esta vacio o ausente: no se reaplica ninguna revocacion"
NENT="$(python3 -I -c 'import json,sys;print(len(json.load(open(sys.argv[1]))))' "$T/entradas.json")"
[ "$NENT" != 0 ] || echo "restore: AVISO el libro no trae entradas reaplicables (libro vacio o sin borrados): se restaura sin reaplicar"

if [ "$SECO" = 1 ]; then
  echo "restore[seco]: copia=$COPIA destino=$DESTINO entradas_reaplicables=$NENT revocaciones=$NREV sobre_base=$SOBRE_CONDO conector_detenido_confirmado=$CONECTOR_PARADO"
  echo "restore[seco]: plan = respaldo previo (solo si destino=$BASE); recrear $DESTINO; pg_restore; reaplicar_desde_libro; verificar; el conector de camaras se levanta a mano"
  echo "restore[seco]: no se ejecuto ninguna orden de docker"
  trap - EXIT; rm -rf -- "$T"; exit 0
fi

# ---- 3. pila ----
for c in "$PG" "$ODOO"; do
  [ "$(docker inspect -f '{{.State.Running}}' "$c" 2>/dev/null || echo no)" = "true" ] || { echo "restore: $c no esta en marcha" >&2; exit 5; }
done
psql_() { docker exec "$PG" psql -U odoo -d postgres -v ON_ERROR_STOP=1 -qtAc "$1"; }

if [ "$DESTINO" = "$BASE" ]; then
  echo "restore: respaldo previo de $BASE antes de sobrescribirla"
  "$RAIZ/scripts/backup.sh" --solo-copia || { echo "restore: el respaldo previo fallo; no se toca $BASE" >&2; exit 5; }
fi

# La clave de API del bot de ESTA oficina (secrets/odoo_bot_api_key, la misma que usa el conector de camaras) solo viaja por el entorno del
# proceso `docker exec -e`: no se imprime, no va en argumentos ni en archivos. Sirve para avisar si la copia restaurada no la reconoce.
CLAVE_LEIDA=0; CLAVE_BOT=""
if [ -s "$RAIZ/secrets/odoo_bot_api_key" ]; then CLAVE_BOT="$(cat "$RAIZ/secrets/odoo_bot_api_key")"; CLAVE_LEIDA=1; fi

# ---- 4. restauracion ----
echo "restore: recreando la base $DESTINO"
psql_ "SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname='$DESTINO' AND pid<>pg_backend_pid()" >/dev/null || exit 6
psql_ "DROP DATABASE IF EXISTS \"$DESTINO\"" >/dev/null || exit 6
psql_ "CREATE DATABASE \"$DESTINO\"" >/dev/null || exit 6
docker exec -i "$PG" pg_restore -U odoo -d "$DESTINO" --no-owner --exit-on-error < "$COPIA" 2>"$T/pgrestore.err" \
  || { echo "restore: pg_restore fallo; base $DESTINO no es confiable" >&2; exit 6; }

# ---- 5 y 6. reaplicacion y verificacion (odoo shell: sin red ni clave de API) ----
shell_odoo() { docker exec -i "$ODOO" odoo shell -c /tmp/odoo.conf -d "$DESTINO" --http-port=8070 --workers=0 --max-cron-threads=0; }
ENT_B64="$(base64 -w0 < "$T/entradas.json")"
REV_B64="$(base64 -w0 < "$T/revocaciones.json")"
cat > "$T/reaplica.py" <<PY
# MODO=reaplica
import base64, json
entradas = json.loads(base64.b64decode("$ENT_B64"))
res = env["condo.orden_borrado"].reaplicar_desde_libro(entradas)   # contrato: ver cabecera de restore.sh
rev = json.loads(base64.b64decode("$REV_B64"))
res["revocaciones"] = env["condo.consentimiento"].reaplicar_revocaciones(rev)
res["errores"] = list(res.get("errores", [])) + list(res["revocaciones"]["errores"])
env.cr.commit()
print("RESULTADO_REAPLICA " + json.dumps(res))
PY
cat > "$T/verifica.py" <<PY
# MODO=verifica
import base64, json
entradas = json.loads(base64.b64decode("$ENT_B64"))
Inc = env["condo.incidencia"].sudo()
mal, conflictos, verificadas = [], [], 0
cerradas = set()
for e in entradas:
    if e["motivo"] == "confirmada":
        continue                      # el original se borro tras copiar el clip a Odoo: la copia de Odoo se conserva a proposito
    if e["incidencia_id"] is None:
        incs = Inc.search([("frigate_id", "=", e["frigate_id"])])
    else:
        incs = Inc.browse(e["incidencia_id"]).exists().filtered(lambda i: i.frigate_id == e["frigate_id"])   # id ausente o de otra base: se ignora
    for inc in incs:
        if e["estado_final"] and inc.estado == "confirmada":
            conflictos.append(inc.id)   # una decision posterior no se pisa (se informa)
            continue
        verificadas += 1
        if inc.evidencia_ids:
            mal.append([inc.id, "evidencia_presente"])
        if e["estado_final"]:
            cerradas.add(inc.id)
            if inc.estado != e["estado_final"]:
                mal.append([inc.id, "estado_%s" % inc.estado])
rev = json.loads(base64.b64decode("$REV_B64"))
for r in rev:                         # S2: ninguna revocacion del libro puede seguir vigente, con imagen o con accesos con nombre
    c = env["condo.consentimiento"].sudo().browse(r["consentimiento_id"]).exists()
    if not c or c.partner_id.id != r["partner_id"]:
        continue                      # id ausente o de otra base: se ignora (igual que Odoo)
    verificadas += 1
    if c.vigente: mal.append([c.id, "consentimiento_vigente"])
    if c.imagen_ids: mal.append([c.id, "imagen_referencia_presente"])
    if env["condo.registro_acceso"].sudo().search_count([("partner_id", "=", r["partner_id"])]): mal.append([c.id, "accesos_con_nombre"])
en_cola = Inc.search_count([("id", "in", list(cerradas)), ("estado", "in", ["nueva", "en_revision", "escalada"])])
print("RESULTADO_VERIFICA " + json.dumps({"incumplen": mal, "en_cola_revisor": en_cola, "verificadas": verificadas, "conflictos": conflictos}))
PY
cat > "$T/clave.py" <<'PY'
# MODO=clave
import json, os
k = os.environ.get("CLAVE_BOT", "")
uid = env["res.users.apikeys"].sudo()._check_credentials(scope="rpc", key=k) if k else None
print("RESULTADO_CLAVE " + json.dumps({"coincide": bool(uid)}))
PY
extrae() { sed -n "s/^$1 //p" "$2" | tail -n 1; }
shell_odoo < "$T/reaplica.py" > "$T/reaplica.out" 2>&1 || { echo "restore: la reaplicacion fallo " >&2; exit 7; }
R="$(extrae RESULTADO_REAPLICA "$T/reaplica.out")"
[ -n "$R" ] || { echo "restore: la reaplicacion no devolvio resultado: no se declara exito" >&2; exit 7; }
python3 -I -c 'import json,sys;r=json.loads(sys.argv[1]);sys.exit(0 if isinstance(r,dict) and not r.get("errores") else 1)' "$R" \
  || { echo "restore: la reaplicacion informo errores: $R" >&2; exit 7; }
echo "restore: reaplicado: $R"
shell_odoo < "$T/verifica.py" > "$T/verifica.out" 2>&1 || { echo "restore: la verificacion fallo" >&2; exit 7; }
V="$(extrae RESULTADO_VERIFICA "$T/verifica.out")"
[ -n "$V" ] || { echo "restore: la verificacion no devolvio resultado" >&2; exit 7; }
python3 -I -c 'import json,sys;v=json.loads(sys.argv[1]);sys.exit(0 if not v["incumplen"] and v["en_cola_revisor"]==0 else 1)' "$V" \
  || { echo "restore: VERIFICACION FALLIDA, algo descartado reaparecio: $V" >&2; exit 7; }
echo "restore: verificado: $V"
if [ "$CLAVE_LEIDA" = 1 ]; then
  CLAVE_BOT="$CLAVE_BOT" docker exec -i -e CLAVE_BOT "$ODOO" odoo shell -c /tmp/odoo.conf -d "$DESTINO" --http-port=8070 --workers=0 --max-cron-threads=0 < "$T/clave.py" > "$T/clave.out" 2>&1 || true
  CL="$(extrae RESULTADO_CLAVE "$T/clave.out")"
  case "$CL" in
    *'"coincide": true'*) echo "restore: clave de API del bot: la copia la reconoce";;
    *'"coincide": false'*) echo "restore: AVISO clave de API del bot DESAJUSTADA: la copia restaurada no reconoce la clave actual del conector (copia anterior a una rotacion). Regenerarla con scripts/gen_bot_key.sh y copiarla a camaras antes de usar esta base con el conector (401 en recibir_evento)" >&2; CLAVE_DESAJUSTADA=1;;
    *) echo "restore: AVISO no se pudo comprobar la clave de API del bot en la copia (ver la prueba de humo del conector: 401 = rotarla)" >&2;;
  esac
else
  echo "restore: AVISO no existe secrets/odoo_bot_api_key: la clave de API del bot no se comprobo" >&2
fi
unset CLAVE_BOT
EXITO=1
echo "restore: OK destino=$DESTINO entradas=$NENT revocaciones=$NREV clave_bot_desajustada=$CLAVE_DESAJUSTADA (una corrida; cifras de una laptop)"
