"""T3.1: controlador de la foto con bitacora. Orden: (1) decide con el usuario REAL (grupo y regla de registro), (2) escribe la fila de
condo.bitacora_consulta, (3) SOLO ENTONCES sirve el binario con sudo(). Falla cerrado: si la bitacora no se puede escribir, no se sirve
nada. Una denegacion responde 403 SIN lanzar excepcion para que Odoo confirme la transaccion y la fila 'denegado' persista (R2)."""
import base64
import logging

from odoo import http
from odoo.exceptions import AccessError
from odoo.http import request

_logger = logging.getLogger(__name__)

G_REVISOR = "condo_incidencias.condo_revisor"
G_CONSULTA = "condo_incidencias.condo_consulta"
ID_MAX = 2147483647     # maximo del entero de 32 bits de la columna recurso_id / id de PostgreSQL
FIRMAS = ((b"\xff\xd8\xff", "image/jpeg"), (b"\x89PNG\r\n\x1a\n", "image/png"))
CABECERAS = [("Cache-Control", "no-store"), ("Pragma", "no-cache"), ("X-Content-Type-Options", "nosniff"),
             ("Content-Security-Policy", "default-src 'none'; sandbox"), ("Content-Disposition", "inline")]


def autoriza(usuario, ev):
    """Revisor: toda evidencia. Consulta: solo si la regla de registro de Consulta la deja ver (incidencia confirmada).
    Administrador tecnico, Residente, bot y quien no tenga rol: nunca (aunque el Administrador tenga ACL de lectura de metadatos)."""
    if usuario.has_group(G_REVISOR):
        return True
    if usuario.has_group(G_CONSULTA):
        try:
            ev.with_user(usuario).check_access("read")
            return True
        except AccessError:
            return False
    return False


def respuesta(codigo, texto):
    return request.make_response(texto, headers=[("Content-Type", "text/plain; charset=utf-8"), ("Cache-Control", "no-store"),
                                                 ("X-Content-Type-Options", "nosniff")], status=codigo)


class CondoEvidenciaControlador(http.Controller):
    # Sin `methods`: Odoo no filtra el metodo, lo decide este controlador para que todo rechazo deje fila (H2). csrf=False porque
    # solo GET sirve algo y los demas metodos nunca modifican estado (responden 405).
    @http.route("/condo/evidencia/<int:evid>/foto", type="http", auth="user", csrf=False, readonly=False)
    def foto(self, evid, **_kw):
        usuario = request.env.user
        metodo = request.httprequest.method
        if not 0 < evid <= ID_MAX:      # H1: un id fuera del rango de enteros de PostgreSQL se registra como id 0 y se deniega
            evid = 0
        ev = request.env["condo.evidencia"].sudo().browse(evid).exists() if evid else request.env["condo.evidencia"]
        contenido, mime, ok = b"", None, False
        if metodo == "GET" and ev and ev.tipo == "foto" and autoriza(usuario, ev):
            try:
                contenido = base64.b64decode(ev.sudo().datos or b"")
            except (ValueError, TypeError):
                contenido = b""
            for firma, tipo in FIRMAS:      # tipo de contenido fijado por firma, nunca por el cliente
                if contenido.startswith(firma):
                    mime, ok = tipo, True
        try:
            with request.env.cr.savepoint():
                request.env["condo.bitacora_consulta"].registrar(
                    usuario.id, "condo.evidencia", evid, "foto", "permitido" if ok else "denegado", request.httprequest.path)
        except Exception:       # falla cerrado: sin fila no se sirve nada
            _logger.exception("bitacora no disponible: no se sirve la foto")
            return respuesta(503, "Bitacora no disponible: no se entrega evidencia.")
        if metodo != "GET":
            return request.make_response("Metodo no permitido.", status=405, headers=[
                ("Content-Type", "text/plain; charset=utf-8"), ("Cache-Control", "no-store"), ("Allow", "GET"), ("X-Content-Type-Options", "nosniff")])
        if not ok:
            return respuesta(403, "Acceso denegado.")
        return request.make_response(contenido, headers=[("Content-Type", mime), ("Content-Length", str(len(contenido)))] + CABECERAS)
