"""T3.3: controlador del clip /condo/evidencia/<id>/clip (id = de la INCIDENCIA: antes de confirmar no existe evidencia de clip en Odoo).
Mismo orden que la foto (T3.1): (1) decide con el usuario REAL (grupo y regla de registro), (2) obtiene el clip, (3) escribe la fila de
condo.bitacora_consulta (tambien al denegar, sin lanzar excepcion para que la fila persista) y (4) SOLO ENTONCES entrega los bytes. Falla
cerrado: sin fila no se entrega nada.
Origen del clip: si Odoo ya tiene la copia (tras confirmar, T3.4) sale de Odoo; si no, se TRANSMITE desde el conector (GET /clip/<frigate_id> con
el token de servicio Odoo -> conector de solo lectura, montado como secreto en /run/secrets) y NO se guarda en ningun sitio.
SSRF (R3): el `frigate_id` sale del REGISTRO, nunca de la URL ni de la query, y se valida con lista blanca antes de salir; la URL del conector sale
del parametro condo.conector_url (solo http/https). Sin redirecciones; tope de tamano y de tiempo. El token jamas se registra ni se devuelve.
MVP distribuido: parametro OPCIONAL `condo.conector_ca` = ruta de un archivo con la CA publica del proxy de camaras (montado de solo lectura).
Si esta fijado, el HTTPS hacia el conector se verifica SOLO con esa CA y con verificacion de nombre (create_default_context(cafile=...)); si el
archivo no existe se falla cerrado (503, sin detalles). Sin el parametro el comportamiento es el de siempre (contexto TLS por defecto).
H1 (auditor adversarial): el plazo es TOTAL por transmision (reloj de pared; un origen que gotea no lo burla) y solo hay `condo.clip_max_concurrentes`
(1 por defecto) transmisiones a la vez en todo Odoo (cerrojo consultivo de PostgreSQL, valido entre procesos): con `workers = 2`, nunca ocupan todos."""
import base64
import logging
import os
import re
import socket
import ssl
import threading
import time
import urllib.error
import urllib.request
from http.client import HTTPConnection, HTTPException, HTTPSConnection    # `http` es el de Odoo (from odoo import http)
from urllib.parse import urlsplit

from odoo import http
from odoo.http import request

from .evidencia import CABECERAS, ID_MAX, autoriza, respuesta

_logger = logging.getLogger(__name__)

RUTA_SECRETO = "/run/secrets/token_clip_servicio"
# Misma lista blanca que el conector (clip_api.py) y la orden de borrado (orden_borrado.py); fullmatch, nunca `$`.
ID_VALIDO = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}")
ESTADOS_CON_ORIGINAL = ("nueva", "en_revision", "escalada", "confirmada")
URL_POR_DEFECTO = "http://conector:8000"


def lee_token():
    """Token de servicio Odoo -> conector. Vacio si no esta montado (entonces el controlador falla cerrado)."""
    try:
        with open(RUTA_SECRETO, encoding="utf-8") as f:
            return f.read().strip()
    except OSError:
        return ""


class _SinRedireccion(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):
        return None


class _Plazo:
    """Plazo TOTAL (reloj de pared) de una transmision. El `timeout` de urllib vale por operacion de socket y un origen que entrega
    1 byte cada pocos segundos lo burla (H1). Un temporizador corta (shutdown) los sockets abiertos al vencer el plazo."""
    def __init__(self, total):
        self.total = float(total)
        self.vencido = False
        self._socks = []
        self._t = threading.Timer(self.total, self._corta)
        self._t.daemon = True
        self._t.start()

    def registra(self, s):
        self._socks.append(s)
        if self.vencido:
            self._corta()

    def _corta(self):
        self.vencido = True
        for s in self._socks:
            try:
                s.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass

    def cancela(self):
        self._t.cancel()


def contexto_tls(cafile):
    """Contexto TLS para el HTTPS hacia el conector. Sin `cafile`: None (urllib usa el contexto por defecto, como siempre). Con `cafile`: contexto
    que confia SOLO en esa CA y verifica el nombre del servidor (check_hostname y CERT_REQUIRED, los valores de create_default_context)."""
    return ssl.create_default_context(cafile=cafile) if cafile else None


def _manejadores(plazo, cafile=None):
    def conexion(base):
        class C(base):
            def connect(self):
                super().connect()
                plazo.registra(self.sock)
        return C
    CH, CS = conexion(HTTPConnection), conexion(HTTPSConnection)

    class H(urllib.request.HTTPHandler):
        def http_open(self, req):
            return self.do_open(CH, req)

    class S(urllib.request.HTTPSHandler):
        def https_open(self, req):
            return self.do_open(CS, req, context=self._context)
    return H(), S(context=contexto_tls(cafile))


def pide_al_conector(frigate_id, *, base, token, max_bytes, timeout, cafile=None):
    """GET base/clip/<frigate_id> con el token. Devuelve (codigo, bytes); 413 si excede `max_bytes`. Solo lectura, sin redirecciones.
    `timeout` es el plazo TOTAL de la transmision (no por operacion de socket): al vencer lanza TimeoutError.
    `cafile` (opcional): CA publica del proxy de camaras para verificar el HTTPS; un archivo ilegible lanza OSError (el llamador responde 502)."""
    plazo = _Plazo(timeout)
    try:
        op = urllib.request.build_opener(_SinRedireccion, *_manejadores(plazo, cafile))
        req = urllib.request.Request("%s/clip/%s" % (base, frigate_id), method="GET", headers={"Authorization": "Bearer " + token})
        try:
            with op.open(req, timeout=plazo.total) as x:
                trozos, n = [], 0
                while n <= max_bytes:
                    b = x.read1(min(65536, max_bytes + 1 - n))
                    if not b:
                        break
                    trozos.append(b)
                    n += len(b)
                datos = b"".join(trozos)
                largo = x.headers.get("Content-Length")
                completo = n > max_bytes or (largo is not None and largo.isdigit() and len(datos) == int(largo)) or (largo is None and not plazo.vencido)
                if plazo.vencido and not completo:
                    raise TimeoutError("plazo total agotado")
                if not completo and largo is not None and largo.isdigit() and len(datos) < int(largo):
                    raise OSError("respuesta incompleta del conector")
                return (413, b"") if len(datos) > max_bytes else (x.status, datos)
        except urllib.error.HTTPError as e:
            return e.code, b""
        except HTTPException as e:
            raise OSError("respuesta HTTP invalida: %s" % type(e).__name__) from e
        except OSError:
            if plazo.vencido:
                raise TimeoutError("plazo total agotado") from None
            raise
    finally:
        plazo.cancela()


# Cerrojo consultivo de PostgreSQL (valido entre los procesos worker de Odoo): a lo sumo `maximo` transmisiones de clip a la vez.
# Es de TRANSACCION: se libera solo al terminar la peticion, haya error o no. Un hilo Python no serviria: cada worker es otro proceso.
LLAVE_PLAZAS = 7330304
OCUPADO = 5031        # codigo interno de `_obtiene`: sin plaza (se responde 503 con Retry-After)


def toma_plaza(cr, maximo):
    """Indice de la plaza tomada (0..maximo-1) o None si las `maximo` plazas estan ocupadas por otras transmisiones."""
    for i in range(max(1, int(maximo))):
        cr.execute("SELECT pg_try_advisory_xact_lock(%s, %s)", (LLAVE_PLAZAS, i))
        if cr.fetchone()[0]:
            return i
    return None


def _param(nombre, defecto):
    return request.env["ir.config_parameter"].sudo().get_param(nombre, defecto)


def _numero(nombre, defecto):
    try:
        return float(_param(nombre, defecto))
    except (TypeError, ValueError):
        return float(defecto)


class CondoClipControlador(http.Controller):
    @http.route("/condo/evidencia/<int:inc_id>/clip", type="http", auth="user", csrf=False, readonly=False)
    def clip(self, inc_id, **_kw):
        usuario = request.env.user
        metodo = request.httprequest.method
        if not 0 < inc_id <= ID_MAX:
            inc_id = 0
        inc = request.env["condo.incidencia"].sudo().browse(inc_id).exists() if inc_id else request.env["condo.incidencia"]
        contenido, codigo = b"", 403
        if metodo == "GET" and inc and autoriza(usuario, inc):
            contenido, codigo = self._obtiene(inc)
        ok = codigo == 200 and bool(contenido)
        try:
            with request.env.cr.savepoint():
                request.env["condo.bitacora_consulta"].registrar(
                    usuario.id, "condo.incidencia", inc_id, "clip", "permitido" if ok else "denegado", request.httprequest.path)
        except Exception:       # falla cerrado: sin fila no se entrega nada
            _logger.exception("bitacora no disponible: no se entrega el clip")
            return respuesta(503, "Bitacora no disponible: no se entrega evidencia.")
        if metodo != "GET":
            return request.make_response("Metodo no permitido.", status=405, headers=[
                ("Content-Type", "text/plain; charset=utf-8"), ("Cache-Control", "no-store"), ("Allow", "GET"), ("X-Content-Type-Options", "nosniff")])
        if codigo == OCUPADO:
            resp = respuesta(503, "Hay otra transmision de clip en curso: reintente en unos segundos.")
            resp.headers["Retry-After"] = "5"
            return resp
        if not ok:
            return respuesta(codigo if codigo != 200 else 404, {403: "Acceso denegado.", 404: "Sin clip.", 413: "El clip excede el limite.",
                                                                400: "Identificador no valido.", 503: "Clip no disponible."}.get(codigo, "Origen no disponible."))
        return request.make_response(contenido, headers=[("Content-Type", "video/mp4"), ("Content-Length", str(len(contenido)))] + CABECERAS)

    def _obtiene(self, inc):
        """(codigo, bytes) sin tocar la bitacora. 200 con bytes, 404 sin clip, 413 sobre el limite, 400 id invalido, 502 origen caido,
        503 sin token o sin URL valida (falla cerrado)."""
        copia = inc.sudo().evidencia_ids.filtered(lambda e: e.tipo == "clip")[:1]
        if copia:
            try:
                return base64.b64decode(copia.sudo().datos or b""), 200
            except (ValueError, TypeError):
                return b"", 404
        if inc.sudo()._evidencia_vencida():       # S3: la evidencia caduco por plazo; no se transmite el original aunque siga en el origen
            return b"", 404
        if inc.sudo().estado not in ESTADOS_CON_ORIGINAL:       # descartada o archivada: el original ya se mando borrar
            return b"", 404
        fid = inc.sudo().frigate_id or ""
        if not ID_VALIDO.fullmatch(fid) or ".." in fid:
            _logger.warning("clip: frigate_id de la incidencia %s fuera de la lista blanca; no se consulta al conector", inc.id)
            return b"", 400
        token = lee_token()
        base = (_param("condo.conector_url", URL_POR_DEFECTO) or "").strip().rstrip("/")
        partes = urlsplit(base)
        if not token or partes.scheme not in ("http", "https") or not partes.hostname or partes.username or partes.query or partes.fragment:
            return b"", 503
        ca = (_param("condo.conector_ca", "") or "").strip()
        if ca and (not os.path.isabs(ca) or not os.path.isfile(ca) or not os.access(ca, os.R_OK)):
            _logger.warning("clip: condo.conector_ca no apunta a un archivo legible; no se consulta al conector (falla cerrado)")
            return b"", 503
        max_bytes = int(_numero("condo.clip_max_mb", 25) * 1024 * 1024)
        if toma_plaza(request.env.cr, _numero("condo.clip_max_concurrentes", 1)) is None:
            return b"", OCUPADO
        try:
            codigo, datos = pide_al_conector(fid, base=base, token=token, max_bytes=max_bytes, timeout=_numero("condo.clip_timeout_s", 15),
                                             cafile=ca or None)
        except (urllib.error.URLError, OSError, TimeoutError, ValueError):
            _logger.warning("clip: el conector no respondio para la incidencia %s", inc.id)
            return b"", 502
        if codigo == 200 and datos:
            return datos, 200
        return b"", codigo if codigo in (404, 413) else 502
