#!/usr/bin/env python3
"""Verificacion de politica (T0.8). Lee la CONFIGURACION y la compara con devsecops/politica/politica.yaml.
Uso: check_policy.py [--raiz DIR]   Codigo 0 = cumple; 1 = incumple (mensajes claros por incumplimiento).
Verifica la configuracion, no la operacion real."""
import argparse
import re
import sys
import xml.etree.ElementTree as ET
from datetime import date
from pathlib import Path

import yaml


def cargar(ruta):
    with open(ruta, encoding="utf-8") as f:
        return yaml.safe_load(f)


NUM_ESTRICTO = re.compile(r"[0-9]{1,12}(\.[0-9]{1,12})?")   # solo decimales ASCII (I1): sin signo, exponente, '_', digitos de otros alfabetos


def decimal_estricto(valor):
    """float si `valor` es un decimal ASCII (espacios al inicio o al final tolerados); None si no (texto, '+720', '1e3', '1_0', arabes)."""
    if isinstance(valor, bool):
        return None
    t = str(valor).strip(" ")
    return float(t) if NUM_ESTRICTO.fullmatch(t) else None


def valores_escala_en_datos(addon: Path):
    """D-B4: recorre TODOS los XML y YAML del modulo (data/, demo/, security/, views/...; no tests/ ni __pycache__) y devuelve
    [(archivo, valor)] por cada `condo.escala_tiempo` (registro XML ir.config_parameter, o clave `escala_tiempo` / `condo.escala_tiempo`
    en un YAML, a cualquier profundidad). Un archivo que no se puede leer se devuelve como (archivo, texto): incumple."""
    hallazgos = []
    for ruta in sorted(addon.rglob("*")):
        if not ruta.is_file() or "__pycache__" in ruta.parts or "tests" in ruta.relative_to(addon).parts:
            continue
        rel = ruta.relative_to(addon).as_posix()
        if ruta.suffix == ".xml":
            try:
                raiz_xml = ET.parse(ruta).getroot()
            except ET.ParseError:
                hallazgos.append((rel, "<XML ilegible>"))
                continue
            for rec in raiz_xml.iter("record"):
                campos = {f.get("name"): f for f in rec.findall("field")}
                clave = campos.get("key")
                if clave is not None and (clave.text or "").strip() == "condo.escala_tiempo":
                    v = campos.get("value")
                    hallazgos.append((rel, "" if v is None else (v.get("eval") or v.text or "")))
        elif ruta.suffix in (".yaml", ".yml"):
            try:
                doc = cargar(ruta)
            except yaml.YAMLError:
                hallazgos.append((rel, "<YAML ilegible>"))
                continue
            pila = [doc]
            while pila:
                x = pila.pop()
                if isinstance(x, dict):
                    for k, v in x.items():
                        if k in ("escala_tiempo", "condo.escala_tiempo"):
                            hallazgos.append((rel, v))
                        pila.append(v)
                elif isinstance(x, list):
                    pila.extend(x)
    return hallazgos


VAR = re.compile(r"\$\{[A-Za-z_][A-Za-z0-9_]*(?::?-([^}]*))?\}")
SECRETO_NOMBRE = re.compile(r"(PASS(WORD)?|API_?KEY|TOKEN|SECRET|CLAVE)", re.I)


def expande(texto):
    """Sustituye ${VAR:-defecto} por el defecto (o '' si no lo tiene): la politica se evalua sobre los valores por defecto del compose."""
    return VAR.sub(lambda m: m.group(1) or "", str(texto))


def puerto_publicado(p):
    """(ip, host, contenedor) de un puerto '[ip:]host:cont[/proto]' ya expandido (o un dict largo de Compose)."""
    if isinstance(p, dict):
        return str(p.get("host_ip", "")), str(p.get("published", "")), str(p.get("target", ""))
    partes = expande(p).split(":")
    cont = partes[-1].split("/")[0]
    if len(partes) == 3:
        return partes[0], partes[1], cont
    if len(partes) == 2:
        return "", partes[0], cont
    return "", "", cont


def parametros_xml(addon: Path):
    """{clave: valor} de los registros ir.config_parameter de data/parametros.xml (valor '' si el campo esta vacio)."""
    res = {}
    ruta = addon / "data" / "parametros.xml"
    if not ruta.exists():
        return res
    try:
        for rec in ET.parse(ruta).getroot().iter("record"):
            campos = {f.get("name"): f for f in rec.findall("field")}
            if "key" in campos:
                v = campos.get("value")
                res[(campos["key"].text or "").strip()] = "" if v is None else (v.text or "").strip()
    except ET.ParseError:
        pass
    return res


def verifica_compose(raiz: Path, politica: dict):
    """Reglas del MVP distribuido (lado oficina): solo proxy publica; postgres y odoo sin `ports`; imagenes por digest; red core interna;
    solo odoo y proxy en la red de enlace; secretos por archivo; base condo_dist."""
    err = []
    pol = politica["distribuido"]
    ruta = raiz / "compose.yaml"
    if not ruta.exists():
        return ["[compose] falta compose.yaml en la raiz del repo"]
    base = cargar(ruta) or {}
    servicios = base.get("services") or {}
    for nombre, svc in servicios.items():
        svc = svc or {}
        img = str(svc.get("image", ""))
        if img:
            etiqueta = img.split("@")[0].split("/")[-1]
            if img.endswith(":latest") or ":" not in etiqueta:
                err.append(f"[compose] {nombre}: imagen '{img}' sin etiqueta fija o con 'latest' (RNF-27)")
            if "@sha256:" not in img and "build" not in svc:
                err.append(f"[compose] {nombre}: imagen '{img}' sin digest sha256 (imagenes fijadas por digest) (RNF-27)")
        if svc.get("privileged") not in (None, False):
            err.append(f"[compose] {nombre}: privileged no permitido (RNF-18)")
        if svc.get("network_mode") not in (None, "none"):
            err.append(f"[compose] {nombre}: network_mode '{svc.get('network_mode')}' no permitido (RNF-17)")
        ports = svc.get("ports") or []
        if ports and nombre in pol["sin_puertos"]:
            err.append(f"[compose] {nombre}: no puede tener `ports` (Odoo 8069 y Postgres 5432 nunca se publican) (RNF-18)")
        if ports and nombre != pol["unico_publicador"]:
            err.append(f"[compose] {nombre}: publica puertos; en este repo solo {pol['unico_publicador']} publica (RNF-18)")
        for p in ports:
            ip, host, cont = puerto_publicado(p)
            if ip != politica["host_ip_obligatoria"]:
                err.append(f"[compose] {nombre}: puerto '{p}' no esta ligado por defecto a {politica['host_ip_obligatoria']} (en modo lan lo cambia solo "
                           "scripts/enlace.sh, con una IP concreta) (RNF-18)")
            if host.isdigit() and int(host) in politica["puertos_host_prohibidos"]:
                err.append(f"[compose] {nombre}: puerto de host {host} publicado, prohibido por la politica (RNF-18)")
            if cont in ("8069", "8071", "8072", "5432", "80"):
                err.append(f"[compose] {nombre}: puerto de contenedor {cont} publicado ('{p}') (RNF-18)")
        env = svc.get("environment") or {}
        pares = list(env.items()) if isinstance(env, dict) else [tuple((str(e).split("=", 1) + [""])[:2]) for e in env]
        for k, v in pares:
            if SECRETO_NOMBRE.search(str(k)) and str(v).strip() and not str(k).endswith("_FILE") and not str(v).startswith("/run/secrets/"):
                err.append(f"[compose] {nombre}: la variable {k} lleva un valor literal; los secretos van por archivo en secrets/ (RNF-20)")
        if nombre == "odoo":
            cmd = " ".join(str(x) for x in (svc.get("command") or []))
            if "list_db = False" not in cmd:
                err.append("[compose] odoo: list_db debe ser False (el gestor de bases no se lista) (R-4)")
            if "db_name = condo_dist" not in cmd or "dbfilter = ^condo_dist$$" not in cmd:
                err.append("[compose] odoo: db_name y dbfilter deben fijar la base condo_dist (no la `condo` de mvp2)")
            if re.search(r"(admin_passwd|db_password)\s*=\s*[A-Za-z0-9]{6,}", cmd):
                err.append("[compose] odoo: contrasena literal en la configuracion generada; debe salir de /run/secrets (RNF-20)")
    # D3: Odoo esta en la red de enlace solo para SALIR; debe escuchar unicamente en su IP fija de core (http_interface), no en 0.0.0.0,
    # para que 8069/8072 (sin TLS) no sean alcanzables desde la red de enlace.
    od = servicios.get("odoo") or {}
    cmd_od = " ".join(str(x) for x in (od.get("command") or []))
    m = re.search(r"http_interface\s*=\s*([0-9.]+)", cmd_od)
    rod = od.get("networks") or {}
    ip_od = str(((rod.get("core") if isinstance(rod, dict) else None) or {}).get("ipv4_address", ""))
    sub = str((((base.get("networks") or {}).get("core") or {}).get("ipam") or {}).get("config", [{}])[0].get("subnet", ""))
    try:
        import ipaddress
        ok = bool(m) and ipaddress.ip_address(m.group(1)) in ipaddress.ip_network(sub) and not ipaddress.ip_address(m.group(1)).is_unspecified
    except ValueError:
        ok = False
    if not ok or m.group(1) != ip_od:
        err.append(f"[compose] odoo: http_interface='{m.group(1) if m else ''}' debe ser la IP fija de odoo en la red core ('{ip_od}' en '{sub}'): "
                   "con 0.0.0.0 el 8069/8072 queda visible sin TLS en la red de enlace (D3)")
    pub = [(n, p) for n, s in servicios.items() for p in ((s or {}).get("ports") or [])]
    if len(pub) != 1 or pub[0][0] != pol["unico_publicador"]:
        err.append(f"[compose] debe publicarse exactamente un puerto y ser el de {pol['unico_publicador']} (hay {len(pub)}: {[n for n, _ in pub]})")
    redes = base.get("networks") or {}
    if "core" in redes and not (isinstance(redes["core"], dict) and redes["core"].get("internal") is True):
        err.append("[compose] la red 'core' debe tener internal: true (sin salida a Internet; RNF-17)")
    enl = redes.get("enlace")
    if not isinstance(enl, dict) or enl.get("external") is not True or enl.get("internal") is True:
        err.append("[compose] la red 'enlace' debe ser externa (la crea scripts/perfil.sh) y NO internal: es la salida hacia camaras")
    for nombre, svc in servicios.items():
        rs = (svc or {}).get("networks") or {}
        nombres = list(rs.keys()) if isinstance(rs, dict) else list(rs)
        if "enlace" in nombres and nombre not in pol["en_enlace"]:
            err.append(f"[compose] {nombre}: no puede estar en la red de enlace (solo {pol['en_enlace']}) (RNF-17)")
        if "edge" in nombres:
            err.append(f"[compose] {nombre}: la red edge no existe en este repo (RNF-17)")
    for req in pol["en_enlace"]:
        rs = (servicios.get(req) or {}).get("networks") or {}
        if "enlace" not in (list(rs.keys()) if isinstance(rs, dict) else list(rs)):
            err.append(f"[compose] {req} debe estar en la red de enlace")
    for nombre, d in (base.get("secrets") or {}).items():
        f = str((d or {}).get("file", ""))
        if not f.startswith("./secrets/") or (d or {}).get("environment"):
            err.append(f"[compose] el secreto '{nombre}' debe ser un archivo de ./secrets/ (RNF-20)")
    return err


def verifica_distribuido(raiz: Path, politica: dict):
    """Reglas del enlace HTTPS en ambos sentidos (lado oficina): URL del conector https, proxy con CA interna y sin HTTP, codigo de la CA opcional."""
    err = []
    addon = raiz / "servicios" / "odoo" / "addons" / "condo_incidencias"
    url = parametros_xml(addon).get("condo.conector_url", "")
    if not url.startswith("https://"):
        err.append(f"[enlace] condo.conector_url={url!r} en data/parametros.xml debe ser https:// (Odoo pide el clip al proxy de camaras cifrado) (RNF-18)")
    if parametros_xml(addon).get("condo.conector_ca"):
        err.append("[enlace] condo.conector_ca no debe fijarse en data/parametros.xml: la fija scripts/fija_enlace.sh (un archivo inexistente cerraria todos los clips)")
    clip = addon / "controllers" / "clip.py"
    txt_clip = clip.read_text(encoding="utf-8") if clip.exists() else ""
    if "condo.conector_ca" not in txt_clip or "create_default_context(cafile=" not in txt_clip:
        err.append("[enlace] controllers/clip.py debe soportar condo.conector_ca con create_default_context(cafile=...)")
    if re.search(r"CERT_NONE|check_hostname\s*=\s*False|_create_unverified_context|verify\s*=\s*False", txt_clip):
        err.append("[enlace] controllers/clip.py desactiva la verificacion TLS")
    cf = raiz / "servicios" / "proxy" / "Caddyfile"
    if not cf.exists():
        err.append("[proxy] falta servicios/proxy/Caddyfile")
    else:
        txt = "\n".join(l for l in cf.read_text().splitlines() if not l.lstrip().startswith("#"))
        if "tls internal" not in txt or "local_certs" not in txt:
            err.append("[proxy] el Caddyfile debe usar `tls internal` y `local_certs` (CA interna, sin CA publica)")
        if re.findall(r"reverse_proxy\s+(?!odoo-core:8069)\S+", txt):
            err.append("[proxy] reverse_proxy solo puede apuntar a odoo-core:8069 (alias de Odoo en la red core)")
        if re.search(r"(^|\s)http://", txt) or re.search(r":80\b", txt):
            err.append("[proxy] el Caddyfile no debe servir HTTP plano (sin puerto 80)")
        for nombre in ("ofi.condo.local", "SAN_IP"):
            if nombre not in txt:
                err.append(f"[proxy] el certificado debe cubrir {nombre} (nombre del modo simulado / IP_OFICINA del modo lan)")
    es = raiz / "scripts" / "enlace.sh"
    if not es.exists() or "0.0.0.0" not in es.read_text() or "ipv4()" not in es.read_text():
        err.append("[enlace] scripts/enlace.sh debe validar IP_OFICINA rechazando 0.0.0.0 (nada se publica en todas las interfaces)")
    ej = raiz / ".env.ejemplo"
    if not ej.exists() or not re.search(r"^ENLACE=(simulado|lan)\s*$", ej.read_text(), re.M):
        err.append("[enlace] .env.ejemplo debe declarar ENLACE=simulado|lan")
    if not (raiz / "scripts" / "exporta_ca.sh").exists():
        err.append("[enlace] falta scripts/exporta_ca.sh (entrega la CA publica a camaras)")
    return err


def verifica(raiz: Path, politica: dict):
    err = []

    err += verifica_compose(raiz, politica)

    # --- plazos (parametros del modulo) y grupos de seguridad
    addon = raiz / "servicios" / "odoo" / "addons" / "condo_incidencias"
    par = parametros_xml(addon)
    claves = {"foto_sin_confirmar_dias": "condo.foto_sin_confirmar_dias", "infraccion_dias": "condo.infraccion_dias", "accesos_dias": "condo.accesos_dias"}
    for k, v in politica["plazos"].items():
        if decimal_estricto(par.get(claves[k])) != float(v):
            err.append(f"[parametros] {claves[k]}={par.get(claves[k])!r} en data/parametros.xml distinto del exigido {v} (RNF-25)")
    gx = addon / "security" / "groups.xml"
    grupos = set(re.findall(r'id="([a-z_]+)"', gx.read_text(encoding="utf-8"))) if gx.exists() else set()
    for g in politica["grupos_requeridos"]:
        if g not in grupos:
            err.append(f"[roles] falta el grupo de seguridad '{g}' en security/groups.xml exigido por la politica (RNF-43)")

    # --- secretos: longitud minima y caducidad
    sec = raiz / "secrets"
    hoy = date.today()
    if sec.is_dir():
        for f in sorted(sec.iterdir()):
            if f.suffix == ".meta":
                continue
            valor = f.read_text().strip()
            if len(valor) < politica["password_min"]:
                err.append(f"[secretos] '{f.name}' tiene {len(valor)} caracteres; minimo {politica['password_min']} (RNF-20)")
            meta = Path(str(f) + ".meta")
            if not meta.exists():
                err.append(f"[secretos] '{f.name}' sin archivo .meta de caducidad (A11)")
                continue
            m = dict(l.split("=", 1) for l in meta.read_text().split() if "=" in l)
            creado, caduca = date.fromisoformat(m["creado"]), date.fromisoformat(m["caduca"])
            if caduca < hoy:
                err.append(f"[secretos] '{f.name}' caduco el {caduca} (RNF-21)")
            if f.name == "odoo_bot_api_key" and (caduca - creado).days > politica["clave_api_caducidad_max_dias"]:
                err.append(f"[secretos] la clave de API del bot dura {(caduca - creado).days} dias; maximo "
                           f"{politica['clave_api_caducidad_max_dias']} (A11)")

    # --- T3.9: el factor de escala del reloj debe valer 1 en la configuracion de operacion (R10: un factor olvidado borra evidencia real).
    # D-B4: se revisan TODOS los XML/YAML de datos del modulo, no solo parametros.xml; el valor debe ser un decimal ASCII igual a 1.
    exigida = float(politica.get("escala_tiempo", 1))
    fuentes = valores_escala_en_datos(addon) if addon.is_dir() else []
    if addon.is_dir() and not any(o == "data/parametros.xml" for o, _ in fuentes):
        err.append("[parametros] data/parametros.xml no declara condo.escala_tiempo: debe estar declarado y valer 1 (T3.9)")
    for origen, valor in fuentes:
        v = decimal_estricto(valor)
        if v is None or v != exigida:
            err.append(f"[parametros] condo.escala_tiempo={valor!r} en {origen} distinto de {exigida:g} (o no es un decimal ASCII): el reloj "
                       "acelerado es solo para pruebas y no puede quedar en la configuracion de operacion (T3.9, R10)")

    # --- S1: la base no se crea con los datos de demostracion de Odoo (admin/admin, demo/demo, portal/portal) y la clave de `admin`
    # sale de secrets/odoo_admin_clave. Se revisa el script que crea la base (sin comentarios) y el generador de secretos.
    dbsh = raiz / "scripts" / "odoo_db.sh"
    if dbsh.exists():
        lineas = [l for l in dbsh.read_text().splitlines() if not l.lstrip().startswith("#")]
        texto = "\n".join(lineas)
        if re.search(r"--with-demo\b", texto) or re.search(r"--without-demo(=|\s+)(False|false|0|no|off)\b", texto):
            err.append("[odoo_db] scripts/odoo_db.sh crea la base CON datos de demostracion de Odoo (admin/admin, demo/demo, portal/portal): "
                       "debe usar --without-demo=all (S1)")
        if "rota_credenciales.sh" not in texto:
            err.append("[odoo_db] scripts/odoo_db.sh no llama a rota_credenciales.sh: la clave de `admin` quedaria por defecto (S1)")
        if not (raiz / "scripts" / "rota_credenciales.sh").exists():
            err.append("[odoo_db] falta scripts/rota_credenciales.sh (S1)")
    gen = raiz / "scripts" / "gen_secrets.sh"
    if gen.exists() and "crea odoo_admin_clave" not in gen.read_text():
        err.append("[secretos] scripts/gen_secrets.sh no genera odoo_admin_clave (clave aleatoria del usuario tecnico `admin`) (S1)")

    # --- R-2: el clip sintetico del simulador (no es un MP4) no se tolera en la configuracion de operacion
    if addon.is_dir():
        vals_clip = []
        for ruta_x in sorted(addon.rglob("*.xml")):
            if "tests" in ruta_x.relative_to(addon).parts:
                continue
            try:
                for rec in ET.parse(ruta_x).getroot().iter("record"):
                    campos = {f.get("name"): f for f in rec.findall("field")}
                    k = campos.get("key")
                    if k is not None and (k.text or "").strip() == "condo.clip_tolera_sintetico":
                        v = campos.get("value")
                        vals_clip.append((ruta_x.name, "" if v is None else (v.text or "").strip()))
            except ET.ParseError:
                continue
        if not vals_clip:
            err.append("[parametros] condo.clip_tolera_sintetico no esta declarado en el XML de datos: debe declararse explicitamente en 0 (R-2)")
        for origen, v in vals_clip:
            if v != str(politica.get("clip_tolera_sintetico", 0)):
                err.append(f"[parametros] condo.clip_tolera_sintetico={v!r} en {origen}: en operacion debe valer 0 (el clip sintetico no es un MP4) (R-2)")

    # --- R-4: el proxy no expone el gestor de bases de Odoo (/web/database/*)
    cf = raiz / "servicios" / "proxy" / "Caddyfile"
    if cf.exists():
        sin_comentarios = "\n".join(l for l in cf.read_text().splitlines() if not l.lstrip().startswith("#"))
        if not re.search(r"path(_regexp)?[^\n]*database", sin_comentarios, re.I) or not re.search(r"respond\s+@\w+[^\n]*\s40[34]", sin_comentarios):
            err.append("[proxy] el Caddyfile no bloquea /web/database/* (gestor de bases de Odoo) con 403/404 (R-4)")

    err += verifica_distribuido(raiz, politica)
    return err


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--raiz", default=str(Path(__file__).resolve().parents[2]))
    a = ap.parse_args()
    raiz = Path(a.raiz)
    politica = cargar(Path(__file__).resolve().parent / "politica.yaml")
    err = verifica(raiz, politica)
    try:  # excepciones de Trivy (T0.13), si el modulo existe
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        import excepciones
        err += excepciones.valida_archivo(raiz / "devsecops" / "politica" / "excepciones.yaml")
    except ImportError:
        pass
    for e in err:
        print("INCUMPLE:", e)
    print(f"check_policy: {len(err)} incumplimiento(s)")
    return 1 if err else 0


if __name__ == "__main__":
    sys.exit(main())
