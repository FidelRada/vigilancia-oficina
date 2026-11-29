#!/usr/bin/env bash
# Casos negativos de check_policy.py (repo oficina) sobre copias descartables. Cada caso muta UNA cosa y espera codigo 1 (o 0 si es valido).
# Salida: una linea por caso y al final "TOTAL: n casos, m incorrectos". Codigo de salida: 0 si todos los casos dan lo esperado.
RAIZ="$(cd "$(dirname "$0")/../.." && pwd)"; T="${TMPDIR:-/tmp}/caso_pol_ofi.$$"; mkdir -p "$T"; trap 'rm -rf "$T"' EXIT
N=0; MAL=0
copia() { rm -rf "$T/c"; mkdir -p "$T/c"; (cd "$RAIZ" && cp -r compose.yaml .env.ejemplo servicios devsecops scripts "$T/c/" 2>/dev/null); mkdir -p "$T/c/secrets"; }
caso() { # descripcion, comando de mutacion (en $T/c); el esperado sale de "(falla: 1)" o "(valido: 0)" en la descripcion
  copia; (cd "$T/c" && eval "$2"); out=$(python3 "$T/c/devsecops/politica/check_policy.py" --raiz "$T/c" 2>&1); rc=$?
  esperado=1; case "$1" in *"valido: 0"*) esperado=0;; esac
  N=$((N+1)); marca=""; [ "$rc" = "$esperado" ] || { MAL=$((MAL+1)); marca="  <== INESPERADO"; }
  printf '%-62s codigo=%s  %s%s\n' "$1" "$rc" "$(echo "$out" | head -1 | cut -c1-100)" "$marca"
}
copia; out=$(python3 "$T/c/devsecops/politica/check_policy.py" --raiz "$T/c" 2>&1); rc=$?; N=$((N+1)); [ "$rc" = 0 ] || MAL=$((MAL+1))
printf '%-62s codigo=%s  %s\n' "caso base (debe pasar: 0)" "$rc" "$out"
PX="servicios/odoo/addons/condo_incidencias/data/parametros.xml"
caso "T3.9-a escala_tiempo 720 en parametros.xml (falla: 1)"        "sed -i 's#\\(condo.escala_tiempo</field><field name=\"value\">\\)1#\\1720#' $PX"
caso "T3.9-b escala_tiempo 0,5 (falla: 1)"                          "sed -i 's#\\(condo.escala_tiempo</field><field name=\"value\">\\)1#\\10.5#' $PX"
caso "T3.9-c escala_tiempo texto (falla: 1)"                        "sed -i 's#\\(condo.escala_tiempo</field><field name=\"value\">\\)1#\\1rapido#' $PX"
caso "T3.9-d parametro escala_tiempo borrado (falla: 1)"            "sed -i '/condo.escala_tiempo/d' $PX"
# --- Fase 3, correccion D-B4 / I1: TODOS los XML/YAML del modulo, y valor estricto (solo decimales ASCII)
AD="servicios/odoo/addons/condo_incidencias"
OTRO='<odoo><data><record id="x" model="ir.config_parameter"><field name="key">condo.escala_tiempo</field><field name="value">720</field></record></data></odoo>'
caso "D-B4a escala 720 en un segundo XML data/otro.xml (falla: 1)"     "echo '$OTRO' > $AD/data/otro.xml"
caso "D-B4b escala 720 en un XML de demo/ (falla: 1)"                  "echo '$OTRO' > $AD/demo/otro.xml"
caso "D-B4c registro duplicado: 1 y luego 720 en el mismo XML (falla: 1)" "sed -i 's#</odoo>#<record id=\"y\" model=\"ir.config_parameter\"><field name=\"key\">condo.escala_tiempo</field><field name=\"value\">720</field></record></odoo>#' $AD/data/parametros.xml"
caso "D-B4d escala_tiempo: 720 en un YAML de datos del modulo (falla: 1)" "echo 'escala_tiempo: 720' > $AD/data/otro.yaml"
caso "D-B4e escala 720 en un XML de security/ (falla: 1)"              "echo '$OTRO' > $AD/security/otro.xml"
caso "I1a valor '1e0' (forma no estricta de 1) (falla: 1)"             "sed -i 's#\\(condo.escala_tiempo</field><field name=\"value\">\\)1#\\11e0#' $PX"
caso "I1b valor '+1' (falla: 1)"                                       "sed -i 's#\\(condo.escala_tiempo</field><field name=\"value\">\\)1#\\1+1#' $PX"
caso "I1c valor '1_0' (falla: 1)"                                      "sed -i 's#\\(condo.escala_tiempo</field><field name=\"value\">\\)1#\\11_0#' $PX"
caso "I1d valor con digitos arabes (falla: 1)"                         "sed -i 's#\\(condo.escala_tiempo</field><field name=\"value\">\\)1#\\1١#' $PX"
caso "I1e valor '1.0' decimal ASCII (valido: 0)"                       "sed -i 's#\\(condo.escala_tiempo</field><field name=\"value\">\\)1#\\11.0#' $PX"
# --- Fase 3, cierre S1: la base no se crea con los datos de demostracion de Odoo (admin/admin, demo/demo, portal/portal)
caso "S1a odoo_db.sh con --without-demo=False (falla: 1)"        "sed -i 's/--without-demo=all/--without-demo=False/' scripts/odoo_db.sh"
caso "S1b odoo_db.sh con --with-demo (falla: 1)"                 "sed -i 's/--without-demo=all/--with-demo/' scripts/odoo_db.sh"
caso "S1c odoo_db.sh sin llamar a rota_credenciales (falla: 1)"  "sed -i '/rota_credenciales.sh/d' scripts/odoo_db.sh"
caso "S1d gen_secrets.sh sin odoo_admin_clave (falla: 1)"        "sed -i '/crea odoo_admin_clave/d' scripts/gen_secrets.sh"
caso "S1e odoo_db.sh con --with-demo solo en un comentario (valido: 0)" "sed -i '2s/^/# antes se usaba --with-demo\n/' scripts/odoo_db.sh"
# --- Fase 3, cierre R-2, R-4 y R-7
PXC="servicios/odoo/addons/condo_incidencias/data/parametros.xml"
caso "R2a clip_tolera_sintetico = 1 en parametros.xml (falla: 1)"   "sed -i 's#\\(condo.clip_tolera_sintetico</field><field name=\"value\">\\)0#\\11#' $PXC"
caso "R2b clip_tolera_sintetico no declarado (falla: 1)"            "sed -i '/condo.clip_tolera_sintetico/d' $PXC"
caso "R4 Caddyfile sin bloqueo de /web/database (falla: 1)"         "sed -i '/gestor_bd/d' servicios/proxy/Caddyfile"
# --- secretos (se crean en la copia: el repo puede no tener secrets/ aun)
caso "4 contrasena de 8 caracteres (falla: 1)"           "echo abcd1234 > secrets/postgres_password; printf 'creado=2026-01-01\ncaduca=2099-01-01\n' > secrets/postgres_password.meta"
caso "5 clave de API caducada (falla: 1)"                "echo abcdefghijklmnopqrstuvwxyz > secrets/odoo_bot_api_key; printf 'creado=2020-01-01\ncaduca=2020-03-01\n' > secrets/odoo_bot_api_key.meta"
caso "5b secreto sin .meta (falla: 1)"                   "echo abcdefghijklmnopqrstuvwxyz > secrets/odoo_bot_api_key"
caso "5c secretos validos (valido: 0)"                   "echo abcdefghijklmnopqrstuvwxyz > secrets/odoo_bot_api_key; printf 'creado=2099-01-01\ncaduca=2099-02-01\n' > secrets/odoo_bot_api_key.meta"
caso "7 falta un grupo de seguridad (falla: 1)"          "sed -i 's/id=\"condo_consulta\"/id=\"otro_grupo\"/' $AD/security/groups.xml"
caso "1 plazo de la infraccion 120 dias (falla: 1)"      "sed -i 's#\\(condo.infraccion_dias</field><field name=\"value\">\\)90#\\1120#' $PX"
# --- D1: reglas del MVP distribuido (solo proxy publica; postgres y odoo sin puertos; digest; redes; HTTPS; secretos por archivo; base condo_dist)
CMP="compose.yaml"
caso "D1-a odoo con ports 8069 (falla: 1)"                          "sed -i 's#^    container_name: condo_ofi_odoo#    container_name: condo_ofi_odoo\n    ports: [\"127.0.0.1:38069:8069\"]#' $CMP"
caso "D1-b postgres con ports 5432 (falla: 1)"                      "sed -i 's#^    container_name: condo_ofi_postgres#    container_name: condo_ofi_postgres\n    ports: [\"127.0.0.1:35432:5432\"]#' $CMP"
caso "D1-c proxy publica ademas el 80 (falla: 1)"                   "sed -i 's#^      - \"\${BIND_OFICINA:-127.0.0.1}:\${PUERTO_OFICINA:-38443}:443\"#&\n      - \"127.0.0.1:38080:80\"#' $CMP"
caso "D1-d proxy ligado a 0.0.0.0 (falla: 1)"                       "sed -i 's#\"\${BIND_OFICINA:-127.0.0.1}:#\"0.0.0.0:#' $CMP"
caso "D1-e proxy con IP por defecto de la LAN (falla: 1)"           "sed -i 's#\${BIND_OFICINA:-127.0.0.1}#\${BIND_OFICINA:-192.168.1.10}#' $CMP"
caso "D1-f imagen de caddy sin digest (falla: 1)"                   "sed -i 's#image: caddy:2.11.8-alpine@sha256:[0-9a-f]*#image: caddy:2.11.8-alpine#' $CMP"
caso "D1-g imagen de postgres latest (falla: 1)"                    "sed -i 's#image: postgres:16.16-alpine@sha256:[0-9a-f]*#image: postgres:latest#' $CMP"
caso "D1-h imagen de odoo sin digest (falla: 1)"                    "sed -i 's#image: odoo:19.0-20261112@sha256:[0-9a-f]*#image: odoo:19.0-20261112#' $CMP"
caso "D1-i postgres en la red de enlace (falla: 1)"                 "sed -i '/condo_ofi_postgres/,/healthcheck/ s#networks: \[core\]#networks: [core, enlace]#' $CMP"
caso "D1-j red enlace marcada internal (falla: 1)"                  "sed -i '/^  enlace:/,/external: true/ s#external: true#external: true\n    internal: true#' $CMP"
caso "D1-k red core sin internal (falla: 1)"                        "sed -i '/name: condo_ofi_core/{n;d}' $CMP"
caso "D1-l odoo sin la red de enlace (falla: 1)"                    "sed -i '/^      enlace: {}\$/d' $CMP"
caso "D1-m secreto literal en el entorno (falla: 1)"                "sed -i 's#^      POSTGRES_USER: odoo#      POSTGRES_USER: odoo\n      POSTGRES_PASSWORD: abcdefghijkl#' $CMP"
caso "D1-n secreto fuera de ./secrets (falla: 1)"                   "sed -i 's#{file: ./secrets/token_clip_servicio}#{file: /tmp/token_clip_servicio}#' $CMP"
caso "D1-o servicio privileged (falla: 1)"                          "sed -i 's#^    container_name: condo_ofi_odoo#    container_name: condo_ofi_odoo\n    privileged: true#' $CMP"
caso "D1-p odoo con network_mode host (falla: 1)"                   "sed -i 's#^    container_name: condo_ofi_odoo#    container_name: condo_ofi_odoo\n    network_mode: host#' $CMP"
caso "D1-q list_db True (falla: 1)"                                 "sed -i 's#list_db = False#list_db = True#' $CMP"
caso "D1-r base distinta de condo_dist (falla: 1)"                  "sed -i 's#db_name = condo_dist#db_name = condo#; s#dbfilter = ^condo_dist\$\$#dbfilter = ^condo\$\$#' $CMP"
caso "D1-s condo.conector_url en http (falla: 1)"                   "sed -i 's#https://cam.condo.local:8443#http://conector:8000#' $PX"
caso "D1-t condo.conector_ca fijado en los datos (falla: 1)"        "sed -i 's#</odoo>#<record id=\"p_ca\" model=\"ir.config_parameter\"><field name=\"key\">condo.conector_ca</field><field name=\"value\">/ca/camaras_root.crt</field></record></odoo>#' $PX"
caso "D1-u clip.py sin soporte de conector_ca (falla: 1)"           "sed -i 's#condo.conector_ca#condo.otro#g' $AD/controllers/clip.py"
caso "D1-v clip.py desactiva la verificacion TLS (falla: 1)"        "printf 'import ssl\nX = ssl._create_unverified_context()\n' >> $AD/controllers/clip.py"
caso "D1-w Caddyfile sin tls internal (falla: 1)"                   "sed -i '/tls internal/d' servicios/proxy/Caddyfile"
caso "D1-x Caddyfile apunta a otro destino (falla: 1)"              "sed -i 's#reverse_proxy odoo-core:8069#reverse_proxy postgres:5432#' servicios/proxy/Caddyfile"
caso "D1-y Caddyfile sirve HTTP plano (falla: 1)"                   "printf 'http://:80 {\n\trespond \"hola\"\n}\n' >> servicios/proxy/Caddyfile"
caso "D1-z Caddyfile sin SAN_IP (falla: 1)"                         "sed -i 's#, https://{\$SAN_IP:127.0.0.10}##' servicios/proxy/Caddyfile"
caso "D1-aa enlace.sh sin rechazo de 0.0.0.0 (falla: 1)"            "sed -i 's#0\\.0\\.0\\.0#nada#g' scripts/enlace.sh"
caso "D1-ab .env.ejemplo sin ENLACE (falla: 1)"                     "sed -i '/^ENLACE=/d' .env.ejemplo"
caso "D1-ac falta exporta_ca.sh (falla: 1)"                         "rm scripts/exporta_ca.sh"
caso "D1-ad ENLACE=lan en .env.ejemplo (valido: 0)"                 "sed -i 's/^ENLACE=simulado/ENLACE=lan/' .env.ejemplo"
# --- D3: Odoo solo escucha en su IP de la red core (8069/8072 no se ven desde la red de enlace)
caso "D3-a http_interface 0.0.0.0 (falla: 1)"                        "sed -i 's#http_interface = 10.79.2.10#http_interface = 0.0.0.0#' $CMP"
caso "D3-b http_interface ausente (falla: 1)"                        "sed -i 's#http_interface = 10.79.2.10.n##' $CMP"
caso "D3-c http_interface distinta de la IP fija de odoo (falla: 1)" "sed -i 's#http_interface = 10.79.2.10#http_interface = 10.79.2.11#' $CMP"
caso "D3-d http_interface en la red de enlace 10.80.0.5 (falla: 1)"  "sed -i 's#http_interface = 10.79.2.10#http_interface = 10.80.0.5#;s#ipv4_address: 10.79.2.10#ipv4_address: 10.80.0.5#' $CMP"
caso "D3-e odoo sin IP fija en core (falla: 1)"                      "sed -i '/ipv4_address: 10.79.2.10/d' $CMP"
caso "D3-f proxy apunta a odoo:8069 (resuelve el enlace) (falla: 1)" "sed -i 's#reverse_proxy odoo-core:8069#reverse_proxy odoo:8069#' servicios/proxy/Caddyfile"
echo "TOTAL: $N casos, $MAL incorrectos"
[ "$MAL" = 0 ]
