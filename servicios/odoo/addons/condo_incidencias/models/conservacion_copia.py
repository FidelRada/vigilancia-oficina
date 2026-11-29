"""T3.4: copia del clip a Odoo al confirmar. El conector sondea `listar_confirmadas_sin_copia`, descarga el clip de su origen y lo envia con
`recibir_clip(vals)`. Ambos metodos son SOLO del usuario de servicio (ni el Administrador tecnico: nadie mas planta evidencia).
D1 del plan: al guardar la copia se crea, en la MISMA transaccion, la orden de borrado `confirmada` del original; asi el original solo se
borra por orden y nunca antes de que Odoo lo tenga (si falla la orden, tampoco queda el clip).
Respuestas para el conector (JSON-2): 400 datos invalidos, 404 incidencia inexistente, 409 no confirmada o ya con clip, 413 sobre el limite.
Una incidencia confirmada se lista solo si el origen tiene clip (`tiene_clip`) y no esta marcada como irrecuperable.
Correccion del bloque B (auditor adversarial):
* H2: `marcar_copia_irrecuperable(incidencia_id, motivo)` (solo el servicio) cierra una copia que ya no se puede hacer (`sin_clip`: el origen no lo tiene
  tras los reintentos; `sobre_limite`: excede el tope). Criterio minimo: el original se CONSERVA (no se crea orden de borrado: queda una orden
  `omitida` con la nota) y hay una alerta explicita al administrador; la incidencia deja de listarse, asi 50 imposibles no bloquean la cola.
* H3: el clip debe tener el contenedor de un MP4 (`ftyp` en los bytes 4-8). Con `condo.clip_tolera_sintetico` = 1 (R-2: el valor por defecto es 0; solo el simulador lo necesita) tambien se acepta el clip sintetico del simulador (empieza por `CLIP-SINTETICO`, NO es un MP4). En produccion, ponerlo en 0.
* H4: si la foto no quedo guardada en Odoo (sobre el limite o formato no valido), se copia el clip pero el original NO se manda borrar
  (el borrado del evento se llevaria tambien la foto): orden `omitida` con nota y alerta al administrador."""
import base64
import binascii
import hashlib
import re

from odoo import api, fields, models
from odoo.exceptions import AccessError
from werkzeug.exceptions import BadRequest, Conflict, NotFound, RequestEntityTooLarge

from .incidencia import ctx_limpio
from .orden_borrado import ID_VALIDO

CLAVES_CLIP = {"incidencia_id", "frigate_id", "mime", "nombre", "tamano", "sha256", "recortado", "datos"}
NOMBRE_VALIDO = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}")
SHA_VALIDO = re.compile(r"[0-9a-f]{64}")
LOTE = 50
MOTIVOS_IRRECUPERABLE = ("sin_clip", "sobre_limite")
MOTIVOS_CADUCADA = ("plazo", "vencida")          # S3: ordenes que indican evidencia caducada por plazo
TEXTO_MOTIVO = {"sin_clip": "el origen no tiene el clip", "sobre_limite": "el clip excede el limite de tamano"}
PREFIJO_SINTETICO = b"CLIP-SINTETICO"          # el clip del simulador (bytes de relleno rotulados; no es un MP4)


def _entero(x):
    return isinstance(x, int) and not isinstance(x, bool)


def parece_mp4(datos, tolera_sintetico):
    """H3: contenedor ISO-BMFF (`ftyp` en 4-8) o, solo si el parametro lo tolera, el clip sintetico del simulador."""
    return (len(datos) >= 12 and datos[4:8] == b"ftyp") or (bool(tolera_sintetico) and datos.startswith(PREFIJO_SINTETICO))


class CondoIncidenciaCopia(models.Model):
    _inherit = "condo.incidencia"

    copia_irrecuperable = fields.Char("Copia del clip imposible (motivo)", readonly=True, copy=False)

    @api.model
    def _chequea_servicio_estricto(self):
        """Solo el usuario de servicio del conector (a diferencia de `_chequea_servicio`, tampoco el Administrador tecnico)."""
        login = self.env["ir.config_parameter"].sudo().get_param("condo.usuario_servicio", "bot_conector")
        if self.env.user.login != login:
            raise AccessError("Solo el usuario de servicio del conector puede usar este metodo.")

    def _evidencia_vencida(self):
        """S3: True si la incidencia ya tiene una orden de borrado por plazo (`plazo`) o vencimiento (`vencida`): su evidencia caduco y no debe
        volver a Odoo ni servirse desde el original, aunque el DELETE en el origen haya fallado y el original siga existiendo."""
        self.ensure_one()
        return bool(self.env["condo.orden_borrado"].sudo().search_count(
            [("incidencia_id", "=", self.id), ("motivo", "in", MOTIVOS_CADUCADA)], limit=1))

    @api.model
    def _ids_evidencia_vencida(self):
        return self.env["condo.orden_borrado"].sudo().search([("motivo", "in", MOTIVOS_CADUCADA)]).mapped("incidencia_id").ids

    @api.model
    def _clip_max_bytes(self):
        return int(self._param_float("condo.clip_max_mb", 25) * 1024 * 1024)

    @api.model
    def listar_confirmadas_sin_copia(self):
        """[{id, frigate_id}] de incidencias confirmadas con clip en el origen y sin copia en Odoo (hasta 50 por ronda), sin las marcadas
        como irrecuperables (H2: no bloquean a las siguientes)."""
        self = ctx_limpio(self)
        self._chequea_servicio_estricto()
        pend = self.sudo().search([("estado", "=", "confirmada"), ("tiene_clip", "=", True), ("copia_irrecuperable", "=", False),
                                   ("id", "not in", self._ids_evidencia_vencida()),       # S3: una vencida o purgada por plazo no se vuelve a copiar
                                   ("evidencia_ids", "not any", [("tipo", "=", "clip")])], order="id", limit=LOTE)
        return [{"id": r.id, "frigate_id": r.frigate_id} for r in pend]

    @api.model
    def _valida_clip(self, vals):
        """Devuelve los bytes del clip ya verificados o lanza BadRequest/RequestEntityTooLarge. No toca la base."""
        if not isinstance(vals, dict):
            raise BadRequest("vals debe ser un diccionario")
        faltan, sobran = CLAVES_CLIP - set(vals), set(vals) - CLAVES_CLIP
        if faltan or sobran:
            raise BadRequest("claves invalidas (faltan %s, sobran %s)" % (sorted(faltan), sorted(sobran)))
        if not _entero(vals["incidencia_id"]) or vals["incidencia_id"] <= 0:
            raise BadRequest("incidencia_id debe ser un entero positivo")
        if not isinstance(vals["frigate_id"], str) or not ID_VALIDO.fullmatch(vals["frigate_id"]) or ".." in vals["frigate_id"]:
            raise BadRequest("frigate_id invalido")
        if vals["mime"] != "video/mp4":
            raise BadRequest("mime no permitido")
        if not isinstance(vals["nombre"], str) or not NOMBRE_VALIDO.fullmatch(vals["nombre"]) or ".." in vals["nombre"]:
            raise BadRequest("nombre invalido")
        if not _entero(vals["tamano"]) or vals["tamano"] <= 0:
            raise BadRequest("tamano debe ser un entero positivo")
        if not isinstance(vals["recortado"], bool):
            raise BadRequest("recortado debe ser booleano")
        if not isinstance(vals["sha256"], str) or not SHA_VALIDO.fullmatch(vals["sha256"]):
            raise BadRequest("sha256 invalido")
        if not isinstance(vals["datos"], str) or not vals["datos"]:
            raise BadRequest("datos debe ser base64 (texto)")
        limite = self._clip_max_bytes()
        if vals["tamano"] > limite or len(vals["datos"]) > (limite // 3 + 2) * 4:     # antes de decodificar: no se reserva memoria de mas
            raise RequestEntityTooLarge("el clip excede el limite (%d bytes)" % limite)
        try:
            datos = base64.b64decode(vals["datos"], validate=True)
        except (binascii.Error, ValueError):
            raise BadRequest("datos no es base64 valido")
        if len(datos) != vals["tamano"]:
            raise BadRequest("tamano no coincide con los datos")
        tolera = self.env["ir.config_parameter"].sudo().get_param("condo.clip_tolera_sintetico", "0") in ("1", "true", "True")
        if not parece_mp4(datos, tolera):
            raise BadRequest("los datos no tienen el contenedor de un MP4")
        if hashlib.sha256(datos).hexdigest() != vals["sha256"]:
            raise BadRequest("sha256 no coincide con los datos")
        return datos

    @api.model
    def recibir_clip(self, vals):
        """Guarda la copia del clip de una incidencia CONFIRMADA sin clip y crea en la misma transaccion la orden de borrado del original."""
        self = ctx_limpio(self)
        self._chequea_servicio_estricto()
        datos = self._valida_clip(vals)
        iid = vals["incidencia_id"]
        # bloqueo de fila: dos envios simultaneos no duplican el clip ni la orden (el segundo ve el clip y recibe 409)
        self.env["condo.incidencia"].flush_model(["estado", "frigate_id"])
        self.env.cr.execute("SELECT estado, frigate_id FROM condo_incidencia WHERE id = %s FOR UPDATE", (iid,))
        fila = self.env.cr.fetchone()
        if not fila:
            raise NotFound("incidencia inexistente")
        estado, frigate_id = fila
        if estado != "confirmada":
            raise Conflict("la incidencia no esta confirmada")
        if frigate_id != vals["frigate_id"]:
            raise BadRequest("frigate_id no corresponde a la incidencia")
        if self.sudo().browse(iid).copia_irrecuperable:
            raise Conflict("la copia de esta incidencia se cerro como irrecuperable")
        inc = self.sudo().browse(iid)
        if inc._evidencia_vencida():
            raise Conflict("la evidencia de esta incidencia vencio por plazo: no se vuelve a copiar")      # S3
        if inc.evidencia_ids.filtered(lambda e: e.tipo == "clip"):
            raise Conflict("la incidencia ya tiene clip")
        # sudo(): el bot no tiene permiso de creacion sobre condo.evidencia ni condo.orden_borrado (revision_sudo_fase2.md, seccion Fase 3)
        ctx_limpio(self.env["condo.evidencia"]).sudo().create({
            "incidencia_id": iid, "tipo": "clip", "datos": vals["datos"], "tamano": len(datos), "origen": "conector",
            "fecha_alta": fields.Datetime.now(), "fecha_purga": False, "eliminada_en_frigate": False, "nombre": vals["nombre"], "sha256": vals["sha256"], "recortado": vals["recortado"]})
        inc.write({"tiene_clip": True})
        orden = self.env["condo.orden_borrado"].sudo()._crea_orden_para(inc, "confirmada")      # misma transaccion (D1)
        motivo_foto = inc.motivo_sin_foto or ""
        if orden.estado == "pendiente" and inc.sin_foto and (motivo_foto.startswith("excede_limite") or motivo_foto == "formato_no_valido"):
            # H4: el borrado del evento se llevaria tambien la foto, que Odoo NO tiene. El original se conserva y se avisa.
            orden.write({"estado": "omitida", "alertada": True,
                         "nota": "la foto no quedo en Odoo (%s): el original (clip y foto) se conserva" % motivo_foto[:60]})
            orden._alerta_al_administrador(
                "Original conservado: la foto no esta en Odoo (incidencia %d)" % iid,
                "Se copio el clip pero la foto no quedo en Odoo (%s): el original NO se mando borrar. Revisarlo y borrarlo a mano si procede "
                "(incidencia %d)." % (motivo_foto[:60], iid))
        return True

    @api.model
    def marcar_copia_irrecuperable(self, incidencia_id, motivo):
        """H2: cierra una copia que ya no se puede hacer. Solo el servicio. Idempotente. El original se conserva (orden `omitida`, sin borrado) y se
        alerta al administrador. 400 datos invalidos, 404 inexistente, 409 no confirmada o con clip."""
        self = ctx_limpio(self)
        self._chequea_servicio_estricto()
        if not _entero(incidencia_id) or incidencia_id <= 0:
            raise BadRequest("incidencia_id debe ser un entero positivo")
        if not isinstance(motivo, str) or motivo not in MOTIVOS_IRRECUPERABLE:
            raise BadRequest("motivo no permitido")
        self.env["condo.incidencia"].flush_model(["estado", "copia_irrecuperable"])
        self.env.cr.execute("SELECT estado, copia_irrecuperable FROM condo_incidencia WHERE id = %s FOR UPDATE", (incidencia_id,))
        fila = self.env.cr.fetchone()
        if not fila:
            raise NotFound("incidencia inexistente")
        if fila[0] != "confirmada":
            raise Conflict("la incidencia no esta confirmada")
        inc = self.sudo().browse(incidencia_id)
        if inc.evidencia_ids.filtered(lambda e: e.tipo == "clip"):
            raise Conflict("la incidencia ya tiene clip")
        if fila[1]:
            return True
        # sudo(): el bot no escribe la incidencia ni crea ordenes (revision_sudo_fase2.md, F3-B6)
        inc.write({"copia_irrecuperable": motivo})
        Orden = self.env["condo.orden_borrado"].sudo()
        if not Orden.search_count([("incidencia_id", "=", incidencia_id), ("motivo", "=", "confirmada")]):
            ref = inc.frigate_id or ""
            with self.env.cr.savepoint():
                orden = Orden.create({"incidencia_id": incidencia_id, "motivo": "confirmada", "estado": "omitida", "alertada": True,
                                      "evidencia_ref": ref if ID_VALIDO.fullmatch(ref) and ".." not in ref else False,
                                      "nota": "copia imposible (%s): %s; el original se conserva" % (motivo, TEXTO_MOTIVO[motivo])})
            orden._alerta_al_administrador(
                "Copia del clip imposible: original conservado (incidencia %d)" % incidencia_id,
                "La copia del clip no se pudo hacer (%s) y el original se conserva en el origen; requiere decision manual (incidencia %d)." % (
                    TEXTO_MOTIVO[motivo], incidencia_id))
        return True
