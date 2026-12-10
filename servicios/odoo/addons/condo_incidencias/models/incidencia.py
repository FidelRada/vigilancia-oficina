import base64
import binascii
import logging
import math
import time
from zoneinfo import ZoneInfo
from datetime import datetime, timedelta, timezone

from odoo import api, fields, models
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tools import html_escape

_logger = logging.getLogger(__name__)

ESTADOS = [("nueva", "Nueva"), ("en_revision", "En revision"), ("confirmada", "Confirmada"), ("descartada", "Descartada"),
           ("escalada", "Escalada"), ("archivada_sin_revisar", "Archivada sin revisar")]
G_REVISOR = "condo_incidencias.condo_revisor"
G_ADMIN = "condo_incidencias.condo_administrador"
CAMPOS_ENRIQUECE = {"puntaje_max", "tiene_clip", "tiene_foto", "zona", "etiqueta"}
ENTRADA = {"frigate_id", "regla", "camara", "zona", "etiqueta", "puntaje_max", "inicio", "fin", "tiene_foto", "tiene_clip", "foto",
           "detectado_en", "clave_idempotencia", "suprimidos_previos", "actualizar", "suprimidos"}
# Transiciones de estado permitidas (RNF-13). Todo lo no listado se rechaza, incluido reabrir una incidencia cerrada.
TRANSICIONES = {"nueva": {"en_revision", "confirmada", "descartada", "escalada"},
                "en_revision": {"confirmada", "descartada", "escalada"},
                "escalada": {"confirmada", "descartada", "archivada_sin_revisar"},
                "confirmada": set(), "descartada": set(), "archivada_sin_revisar": set()}
ABIERTAS = ("nueva", "en_revision", "escalada")
# Campos que el Revisor puede escribir por write (ORM/JSON-2). El estado solo cambia con las acciones; el resto es de control.
CAMPOS_LIBRES = {"revisor_id", "vivienda_id", "seguimiento", "motivo_descarte", "message_main_attachment_id"}
CTX_PERMITIDO = {"lang", "tz", "uid", "allowed_company_ids"}
MAGIA_IMAGEN = (b"\xff\xd8\xff", b"\x89PNG\r\n\x1a\n")      # JPEG y PNG; se rechaza SVG, HTML, GIF, etc.
MAX_CAMARA = MAX_ETIQUETA = MAX_REGLA = 64
MAX_FRIGATE_ID = 128
MAX_SUPRIMIDOS = 1000000


def ctx_limpio(rec):
    """Descarta del contexto todo lo que el cliente de JSON-2 controla (default_*, force_*, tracking_disable, active_test...) y
    deja solo lo inocuo. Se aplica al entrar en cada metodo publico del bot. Odoo 19 ya quita default_* en sudo(); esto cubre
    el resto (p. ej. active_test, mail_notrack) y no depende de esa conducta del framework."""
    return rec.with_context({k: v for k, v in rec.env.context.items() if k in CTX_PERMITIDO})


class CondoTransicion(models.Model):
    _name = "condo.incidencia.transicion"
    _description = "Registro de transiciones de estado"
    _order = "id"

    incidencia_id = fields.Many2one("condo.incidencia", required=True, ondelete="cascade", index=True)
    fecha = fields.Datetime(default=fields.Datetime.now, readonly=True)
    usuario_id = fields.Many2one("res.users", readonly=True)
    de = fields.Selection(ESTADOS, readonly=True)
    a = fields.Selection(ESTADOS, readonly=True)


class CondoIncidencia(models.Model):
    _name = "condo.incidencia"
    _description = "Incidencia de videovigilancia"
    _inherit = ["mail.thread", "mail.activity.mixin"]
    _order = "id desc"

    name = fields.Char(compute="_compute_name", store=True)
    frigate_id = fields.Char("Id de Frigate", required=True, index=True, readonly=True)
    regla_id = fields.Many2one("condo.regla", required=True, ondelete="restrict", readonly=True)
    zona_id = fields.Many2one("condo.zona", related="regla_id.zona_id", store=True)
    camara = fields.Char(required=True, readonly=True)
    etiqueta = fields.Char(readonly=True)
    puntaje_max = fields.Float(readonly=True)
    inicio = fields.Datetime(readonly=True)
    fin = fields.Datetime("Fin (fecha_fin)", readonly=True)
    detectado_en = fields.Datetime(readonly=True)
    estado = fields.Selection(ESTADOS, default="nueva", required=True, index=True, tracking=True)
    fecha_vencimiento = fields.Datetime("Vencimiento (plazo 1)", readonly=True)
    fecha_escalada = fields.Datetime(readonly=True)
    fecha_vencimiento_2 = fields.Datetime("Vencimiento (plazo 2)", readonly=True)
    fecha_archivo = fields.Datetime(readonly=True)
    revisor_id = fields.Many2one("res.users", string="Revisor", tracking=True)
    revisor_suplente_id = fields.Many2one("res.users", string="Revisor suplente", readonly=True)
    vivienda_id = fields.Many2one("condo.vivienda", string="Vivienda responsable")
    seguimiento = fields.Text("Seguimiento")
    motivo_descarte = fields.Text()
    sin_foto = fields.Boolean("Sin foto", default=True, readonly=True)
    motivo_sin_foto = fields.Char(readonly=True)
    tiene_clip = fields.Boolean(readonly=True)
    suprimidos_previos = fields.Integer(readonly=True)
    vencida = fields.Boolean(compute="_compute_vencida", search="_search_vencida")
    evidencia_ids = fields.One2many("condo.evidencia", "incidencia_id")
    transicion_ids = fields.One2many("condo.incidencia.transicion", "incidencia_id", string="Transiciones")
    # T3.1: ya no hay campo binario calculado (foto_vista era la ruta alterna abierta, N2). Solo una URL al controlador con bitacora.
    foto_url = fields.Char("Foto (enlace)", compute="_compute_foto_url", compute_sudo=True,
                           groups="condo_incidencias.condo_revisor,condo_incidencias.condo_consulta")
    # Enlace al controlador del clip (mismo control de acceso y bitacora que el acceso directo); sin el, el revisor no tenia como abrirlo.
    clip_url = fields.Char("Clip", compute="_compute_clip_url",
                           groups="condo_incidencias.condo_revisor,condo_incidencias.condo_consulta")

    _clave_unica = models.Constraint("UNIQUE (frigate_id, regla_id)", "clave_idempotencia_unica: ya existe (frigate_id, regla)")

    # ---------- calculados ----------
    @api.depends("regla_id", "frigate_id")
    def _compute_name(self):
        for r in self:
            r.name = "%s / %s" % (r.regla_id.codigo or "?", (r.frigate_id or "")[:24])

    def _compute_vencida(self):
        ahora = fields.Datetime.now()
        for r in self:
            r.vencida = r.estado in ("nueva", "en_revision") and bool(r.fecha_vencimiento) and r.fecha_vencimiento < ahora

    def _search_vencida(self, operator, value):
        ahora = fields.Datetime.now()
        dom = [("estado", "in", ["nueva", "en_revision"]), ("fecha_vencimiento", "<", ahora)]
        valor = bool(value[0] if isinstance(value, (list, tuple, set)) and value else value)
        if (operator in ("=", "in")) == valor:
            return dom
        return ["|", ("estado", "not in", ["nueva", "en_revision"]), ("fecha_vencimiento", ">=", ahora)]

    @api.depends("evidencia_ids.tipo")
    def _compute_foto_url(self):
        """Apunta al controlador /condo/evidencia/<id>/foto. No lee el binario (solo id y tipo de la evidencia)."""
        for r in self:
            ev = r.evidencia_ids.filtered(lambda e: e.tipo == "foto")[:1]
            r.foto_url = "/condo/evidencia/%d/foto" % ev.id if ev else False

    @api.depends("tiene_clip", "estado")
    def _compute_clip_url(self):
        """Apunta al controlador /condo/evidencia/<id de la incidencia>/clip; descartada o archivada ya no tiene clip."""
        for r in self:
            vigente = r.tiene_clip and r.estado not in ("descartada", "archivada_sin_revisar")
            r.clip_url = "/condo/evidencia/%d/clip" % r.id if vigente and r.id else False

    @api.constrains("estado", "vivienda_id")
    def _check_vivienda(self):
        for r in self:
            if r.estado == "confirmada" and not r.vivienda_id:
                raise ValidationError("Para confirmar hay que indicar la vivienda responsable (RF-12).")

    # ---------- parametros ----------
    @api.model
    def _param_float(self, clave, defecto):
        try:
            return float(self.env["ir.config_parameter"].sudo().get_param(clave, defecto))
        except ValueError:
            return float(defecto)

    @api.model
    def _plazo1(self):
        return timedelta(hours=self._param_float("condo.plazo1_horas", 24)) / self._escala()   # T3.9: factor de escala (1 = reloj real)

    @api.model
    def _plazo2(self):
        return timedelta(hours=self._param_float("condo.plazo2_horas", 24)) / self._escala()

    # ---------- permisos de transicion (RNF-13) ----------
    @api.model
    def _chequea_servicio(self):
        """El metodo de entrada solo lo usa el usuario de servicio del conector (o el administrador tecnico)."""
        u = self.env.user
        login = self.env["ir.config_parameter"].sudo().get_param("condo.usuario_servicio", "bot_conector")
        if u.login != login and not u.has_group(G_ADMIN):
            raise AccessError("Solo el usuario de servicio del conector puede usar este metodo.")

    def _chequea_transicion(self, nuevo):
        u = self.env.user
        if nuevo in ("confirmada", "descartada"):
            if not u.has_group(G_REVISOR):
                raise AccessError("Solo el grupo Revisor puede confirmar o descartar una incidencia (RF-11, RNF-13).")
        elif nuevo == "en_revision":
            if not u.has_group(G_REVISOR):
                raise AccessError("Solo el Revisor abre una incidencia.")
        elif nuevo in ("escalada", "archivada_sin_revisar"):
            if not self.env.su and not u.has_group("base.group_system"):   # su: solo codigo del servidor; el contexto de JSON-2 lo controla el cliente
                raise AccessError("Solo el cron del sistema escala o archiva.")

    @api.model_create_multi
    def create(self, vals_list):
        for v in vals_list:
            if v.get("estado", "nueva") != "nueva":
                if not self.env.su:
                    raise AccessError("Una incidencia solo se crea en estado 'nueva'.")
                self._chequea_transicion(v["estado"])
        return super().create(vals_list)

    def write(self, vals):
        # Por ORM/JSON-2 el estado y los campos de control no se escriben: solo el codigo del servidor (env.su: entrada del
        # conector y cron) o las acciones del Revisor (_escribe(interno=True)). El contexto del cliente no habilita nada.
        return self._escribe(vals, interno=self.env.su)

    def _escribe(self, vals, interno=False):
        if not interno:
            if "estado" in vals:
                raise AccessError("El estado solo cambia con las acciones (abrir, confirmar, descartar) o el cron.")
            extra = set(vals) - CAMPOS_LIBRES
            if extra:
                raise AccessError("Campos de control no editables: %s." % ", ".join(sorted(extra)))
        antes = {}
        if "estado" in vals:
            self._chequea_transicion(vals["estado"])
            antes = {r.id: r.estado for r in self}
            for r in self:
                if r.estado != vals["estado"] and vals["estado"] not in TRANSICIONES.get(r.estado, ()):
                    raise UserError("Transicion no permitida: %s -> %s." % (r.estado, vals["estado"]))
        res = super().write(vals)
        if antes:
            ahora = fields.Datetime.now()
            for r in self:
                if antes[r.id] != r.estado:
                    ctx_limpio(self.env["condo.incidencia.transicion"]).sudo().create(
                        {"incidencia_id": r.id, "usuario_id": self.env.user.id, "de": antes[r.id], "a": r.estado, "fecha": ahora})
        return res

    # ---------- acciones del revisor ----------
    def _exige_revisor(self):
        if not self.env.user.has_group(G_REVISOR):
            raise AccessError("Solo el grupo Revisor decide sobre una incidencia (RF-11, RNF-13).")

    def action_abrir(self):
        self._exige_revisor()
        for r in self.filtered(lambda x: x.estado == "nueva"):
            r._escribe({"estado": "en_revision", "revisor_id": self.env.user.id}, interno=True)
        return True

    def action_confirmar(self):
        self._exige_revisor()
        for r in self:
            if r.estado not in ("nueva", "en_revision", "escalada"):
                raise UserError("Solo se confirma una incidencia abierta.")
            if not r.vivienda_id:
                raise ValidationError("Para confirmar hay que indicar la vivienda responsable (RF-12).")
            r._escribe({"estado": "confirmada", "revisor_id": self.env.user.id,
                        "seguimiento": (r.seguimiento or "") + "Confirmada por %s el %s. Pendiente de seguimiento por la vivienda.\n" % (
                            self.env.user.name, fields.Datetime.now())}, interno=True)
            r.vivienda_id.sudo().message_post(
                body="Se confirmo la incidencia %s (zona %s, %s). Seguimiento abierto." % (
                    html_escape(r.name), html_escape(r.zona_id.name or ""), r.detectado_en or r.inicio),
                message_type="notification", subtype_xmlid="mail.mt_note")
            r.activity_ids.sudo().action_feedback(feedback="Decidida")
        return True

    def action_descartar(self):
        self._exige_revisor()
        for r in self:
            if r.estado not in ("nueva", "en_revision", "escalada"):
                raise UserError("Solo se descarta una incidencia abierta.")
            r._escribe({"estado": "descartada", "revisor_id": self.env.user.id}, interno=True)
            r._borra_evidencia_y_ordena("descartada")      # N4: misma transaccion; si falla la orden, no se descarta
            r.activity_ids.sudo().action_feedback(feedback="Descartada")
        return True

    def _borra_evidencia_y_ordena(self, motivo):
        """T3.5: borra foto y clip de Odoo y crea la orden de borrado del original (busqueda-o-creacion idempotente). Siempre se
        crea la orden, aunque no hubiera evidencia en Odoo: el original sigue en Frigate. sudo(): el Revisor no tiene permiso de
        borrado sobre condo.evidencia ni de creacion sobre condo.orden_borrado (revision_sudo_fase2.md, seccion Fase 3)."""
        for r in self:
            r.sudo().evidencia_ids.unlink()
            r.sudo().write({"sin_foto": True})
            self.env["condo.orden_borrado"].sudo()._crea_orden_para(r, motivo)

    # ---------- entrada del conector ----------
    @api.model
    def _parsea_fecha(self, s):
        if not s:
            return False
        try:
            d = datetime.fromisoformat(s)
        except (TypeError, ValueError):
            raise ValidationError("fecha invalida: %r" % (s,))
        if d.tzinfo is not None:
            d = d.astimezone(timezone.utc).replace(tzinfo=None)
        return d

    @staticmethod
    def _valida_texto(vals, clave, maximo, obligatorio=False):
        v = vals.get(clave)
        if v is None:
            if obligatorio:
                raise ValidationError("faltan campos: %s" % clave)
            return
        if not isinstance(v, str) or len(v) > maximo:
            raise ValidationError("%s debe ser texto de hasta %d caracteres" % (clave, maximo))

    @api.model
    def _valida_entrada(self, vals):
        """Tipos y longitudes de la entrada del conector: lo que no cumple se rechaza antes de tocar la base."""
        if not isinstance(vals, dict):
            raise ValidationError("vals debe ser un objeto")
        for c, m in (("frigate_id", MAX_FRIGATE_ID), ("regla", MAX_REGLA), ("camara", MAX_CAMARA), ("etiqueta", MAX_ETIQUETA),
                     ("zona", MAX_CAMARA), ("clave_idempotencia", 2 * MAX_FRIGATE_ID)):
            self._valida_texto(vals, c, m, obligatorio=c in ("frigate_id", "regla", "camara"))
        p = vals.get("puntaje_max")
        if p is not None and (isinstance(p, bool) or not isinstance(p, (int, float)) or not math.isfinite(p) or not 0 <= p <= 1):
            raise ValidationError("puntaje_max debe ser un numero entre 0 y 1")
        sp = vals.get("suprimidos_previos")
        if sp is not None and (isinstance(sp, bool) or not isinstance(sp, int) or not 0 <= sp <= MAX_SUPRIMIDOS):
            raise ValidationError("suprimidos_previos debe ser un entero entre 0 y %d" % MAX_SUPRIMIDOS)
        for c in ("tiene_foto", "tiene_clip", "actualizar"):
            if vals.get(c) is not None and not isinstance(vals[c], bool):
                raise ValidationError("%s debe ser booleano" % c)
        for c in ("inicio", "fin", "detectado_en"):
            if vals.get(c) is not None and not isinstance(vals[c], str):
                raise ValidationError("%s debe ser texto ISO 8601" % c)
        if vals.get("foto") is not None and not isinstance(vals["foto"], str):
            raise ValidationError("foto debe ser texto base64")

    @api.model
    def recibir_evento(self, vals):
        """Metodo unico de entrada (H2): buscar o crear por (frigate_id, regla), enriquecer, fijar fecha_fin, adjuntar foto.
        Usa sudo() acotado a este metodo; el estado nunca se toma de la entrada (RNF-13)."""
        self = ctx_limpio(self)
        self._chequea_servicio()
        if not isinstance(vals, dict):
            raise ValidationError("vals debe ser un objeto")
        extra = set(vals) - ENTRADA
        if extra:
            raise UserError("campos no permitidos: %s" % ",".join(sorted(extra)))
        faltan = [c for c in ("frigate_id", "regla", "camara") if not vals.get(c)]
        if faltan:
            raise ValidationError("faltan campos: %s" % ",".join(faltan))
        self._valida_entrada(vals)
        S = self.sudo()
        regla = S.env["condo.regla"].search([("codigo", "=", vals["regla"])], limit=1)
        if not regla:
            raise UserError("regla desconocida: %s" % vals["regla"])
        if not regla.activa:
            raise UserError("regla inactiva: %s" % vals["regla"])
        inc = S.search([("frigate_id", "=", vals["frigate_id"]), ("regla_id", "=", regla.id)], limit=1)
        if inc and inc.estado not in ABIERTAS:
            # evento tardio o repetido sobre una incidencia ya decidida o archivada: no se toca nada (la evidencia no resucita)
            _logger.info("condo evento ignorado: incidencia %s en estado %s", inc.id, inc.estado)
            return {"id": inc.id, "creada": False, "ignorada": inc.estado, "t4": time.time(), "t5": time.time()}
        creada = False
        if not inc:
            base = {"frigate_id": vals["frigate_id"], "regla_id": regla.id, "camara": vals["camara"], "estado": "nueva",
                    "etiqueta": vals.get("etiqueta"), "puntaje_max": vals.get("puntaje_max") or 0.0,
                    "inicio": self._parsea_fecha(vals.get("inicio")), "detectado_en": self._parsea_fecha(vals.get("detectado_en")),
                    "tiene_clip": bool(vals.get("tiene_clip")), "suprimidos_previos": int(vals.get("suprimidos_previos") or 0),
                    "fecha_vencimiento": fields.Datetime.now() + self._plazo1()}
            try:
                with self.env.cr.savepoint():
                    inc = S.create(base)
                creada = True
            except Exception as e:  # carrera: otro proceso la creo (clave unica)
                inc = S.search([("frigate_id", "=", vals["frigate_id"]), ("regla_id", "=", regla.id)], limit=1)
                if not inc:
                    raise e
        t4 = time.time()
        if not creada:
            cambios = {}
            if vals.get("puntaje_max") is not None and vals["puntaje_max"] > inc.puntaje_max:
                cambios["puntaje_max"] = vals["puntaje_max"]
            if vals.get("tiene_clip"):
                cambios["tiene_clip"] = True
            if vals.get("fin"):
                cambios["fin"] = self._parsea_fecha(vals["fin"])
            if cambios:
                inc.write(cambios)
        elif vals.get("fin"):
            inc.write({"fin": self._parsea_fecha(vals["fin"])})
        if vals.get("foto") and inc._foto_ya_purgada():
            # R-1: la foto de ESTA incidencia ya se purgo por plazo (o se descarto/archivo): un reintento no la resucita aunque el origen la conserve
            inc.write({"sin_foto": True, "motivo_sin_foto": "original_borrado"})
        elif vals.get("foto") and inc._original_ordenado_a_borrar():
            # H1 (conexo): otra incidencia con el mismo frigate_id ya ordeno borrar el original; no se resucita su evidencia
            inc.write({"sin_foto": True, "motivo_sin_foto": "original_borrado"})
        elif vals.get("foto"):
            inc._adjunta_foto(vals["foto"])
        elif creada and vals.get("tiene_foto") is False:
            inc.write({"motivo_sin_foto": "sin_foto_al_avisar"})
        if creada:
            inc._avisa_revisores()
        return {"id": inc.id, "creada": creada, "t4": t4, "t5": time.time()}

    def _foto_ya_purgada(self):
        """True si ESTA incidencia tiene una orden de borrado propia (plazo, descarte, archivo o vencimiento): su evidencia ya se purgo."""
        self.ensure_one()
        return bool(self.env["condo.orden_borrado"].sudo().search_count(
            [("incidencia_id", "=", self.id), ("motivo", "in", ("plazo", "vencida", "descartada", "archivada"))], limit=1))

    def _original_ordenado_a_borrar(self):
        """True si OTRA incidencia con el mismo frigate_id tiene una orden de borrado real (no omitida) del original."""
        self.ensure_one()
        return bool(self.env["condo.orden_borrado"].sudo().search_count(
            [("incidencia_id.frigate_id", "=", self.frigate_id), ("incidencia_id", "!=", self.id), ("estado", "!=", "omitida"),
             ("evidencia_ref", "!=", False)], limit=1))

    def _adjunta_foto(self, b64):
        """H12: limite de tamano configurable. Sobre el limite no se guarda y se deja aviso en la incidencia (controlado)."""
        limite = int(self._param_float("condo.foto_max_mb", 5) * 1024 * 1024)
        try:
            datos = base64.b64decode(b64, validate=True)
        except (binascii.Error, ValueError):
            raise ValidationError("foto no es base64 valido")
        if len(datos) > limite:
            self.write({"motivo_sin_foto": "excede_limite(%d>%d)" % (len(datos), limite)})
            self.message_post(body="La foto (%d bytes) excede el limite de %d bytes y no se guardo." % (len(datos), limite),
                              message_type="notification", subtype_xmlid="mail.mt_note")
            return False
        if self.estado not in ABIERTAS:
            return False
        if not datos.startswith(MAGIA_IMAGEN):
            self.write({"motivo_sin_foto": "formato_no_valido"})
            self.message_post(body="El archivo recibido no es una imagen JPEG o PNG y no se guardo.",
                              message_type="notification", subtype_xmlid="mail.mt_note")
            return False
        previa = self.evidencia_ids.filtered(lambda e: e.tipo == "foto")
        if previa:
            previa.write({"datos": b64, "tamano": len(datos)})
        else:
            ctx_limpio(self.env["condo.evidencia"]).sudo().create(
                {"incidencia_id": self.id, "tipo": "foto", "datos": b64, "tamano": len(datos), "origen": "conector",
                 "fecha_alta": fields.Datetime.now(), "fecha_purga": False, "eliminada_en_frigate": False})
        self.write({"sin_foto": False, "motivo_sin_foto": False})
        return True

    def _revisores(self):
        sup = self.env["ir.config_parameter"].sudo().get_param("condo.revisor_suplente", "")
        return self.env.ref(G_REVISOR).sudo().user_ids.filtered(lambda u: u.active and not u.share and u.login != sup)

    def _avisa_revisores(self):
        """RF-10, RF-41: aviso por la bandeja interna (mail.activity), sin correo saliente."""
        for r in self:
            tz = self.env["ir.config_parameter"].sudo().get_param("condo.huso", "America/La_Paz")
            hora = (r.detectado_en or r.inicio or fields.Datetime.now()).replace(tzinfo=timezone.utc).astimezone(ZoneInfo(tz))
            lugar = "%s (%s)" % (r.zona_id.name or "?", r.camara)
            resumen = "Aviso %s: %s, %s" % (r.regla_id.codigo, lugar, hora.strftime("%Y-%m-%d %H:%M:%S"))
            nota = ("<p><b>Lugar:</b> %s<br/><b>Fecha:</b> %s<br/><b>Hora:</b> %s<br/><b>Foto:</b> %s (se ve al abrir la incidencia)</p>" % (
                html_escape(lugar), hora.strftime("%Y-%m-%d"), hora.strftime("%H:%M:%S"),
                "disponible" if not r.sin_foto else "aun sin foto"))
            for u in self._revisores():
                r.sudo().activity_schedule("mail.mail_activity_data_todo", user_id=u.id, summary=resumen, note=nota,
                                           date_deadline=fields.Date.context_today(r))

    # ---------- cola con plazo, escalado y archivo (RF-13..15) ----------
    @api.model
    def contador_sin_atender(self):
        self = ctx_limpio(self)
        u = self.env.user
        if not (u.has_group(G_REVISOR) or u.has_group(G_ADMIN)):
            raise AccessError("Solo los grupos Revisor y Administrador pueden consultar el contador de incidencias sin atender.")
        return ctx_limpio(self).search_count([("estado", "=", "archivada_sin_revisar")])

    @api.model
    def _cron_escalar_y_archivar(self):
        """Plazo 1 vencido (nueva o en_revision) -> escalada al suplente con plazo 2; plazo 2 vencido -> archivada_sin_revisar,
        sin ser infraccion, con foto y clip borrados y metadatos minimos (A1, A4). Configurable por parametros."""
        S = self.sudo()
        ahora = fields.Datetime.now()
        sup_login = self.env["ir.config_parameter"].sudo().get_param("condo.revisor_suplente", "")
        suplente = self.env["res.users"].sudo().search([("login", "=", sup_login)], limit=1) if sup_login else self.env["res.users"]
        if suplente and not (suplente.active and not suplente.share and suplente.has_group(G_REVISOR)):
            _logger.warning("condo cron: el suplente '%s' no es un usuario interno activo del grupo Revisor; se escala sin suplente",
                            sup_login)
            suplente = self.env["res.users"]
        n_esc = n_arc = 0
        for r in S.search([("estado", "in", ("nueva", "en_revision")), ("fecha_vencimiento", "<=", ahora)]):
            r.write({"estado": "escalada", "fecha_escalada": ahora, "fecha_vencimiento_2": ahora + self._plazo2(),
                     "revisor_suplente_id": suplente.id or False})
            r.message_post(body="Plazo 1 vencido sin decision: escalada%s." % (" al suplente %s" % suplente.name if suplente else ""),
                           message_type="notification", subtype_xmlid="mail.mt_note")
            if suplente:
                r.activity_schedule("mail.mail_activity_data_todo", user_id=suplente.id,
                                    summary="Escalada: %s" % r.name, note="Plazo 1 vencido; decidir antes del plazo 2.")
            n_esc += 1
        for r in S.search([("estado", "=", "escalada"), ("fecha_vencimiento_2", "<=", ahora)]):
            try:
                with self.env.cr.savepoint():       # una incidencia con fallo no aborta el lote (R7); queda para el siguiente ciclo
                    r._borra_evidencia_y_ordena("archivada")
                    r.write({"estado": "archivada_sin_revisar", "fecha_archivo": ahora, "sin_foto": True})
                    r.activity_ids.unlink()
                    r.message_post(body="Plazo 2 vencido sin decision: archivada sin revisar (no es infraccion). Evidencia eliminada.",
                                   message_type="notification", subtype_xmlid="mail.mt_note")
                n_arc += 1
            except Exception:
                _logger.exception("condo cron: no se pudo archivar la incidencia %s; se reintenta en el siguiente ciclo", r.id)
        _logger.info("condo cron: escaladas=%d archivadas=%d", n_esc, n_arc)
        return {"escaladas": n_esc, "archivadas": n_arc}

    @api.model
    def _cron_metadatos(self):
        """Q14: sin plazo de metadatos por defecto (parametro 0 = apagado)."""
        dias = self._param_float("condo.metadatos_plazo_dias", 0)
        if dias <= 0:
            return 0
        limite = fields.Datetime.now() - timedelta(days=dias)
        viejas = self.sudo().search([("estado", "=", "archivada_sin_revisar"), ("fecha_archivo", "<", limite)])
        # R8: ondelete=cascade arrastraria las ordenes; no se purga una incidencia con orden pendiente o fallida
        vivas = self.env["condo.orden_borrado"].sudo().search([("incidencia_id", "in", viejas.ids), ("estado", "in", ("pendiente", "fallida"))])
        viejas = viejas - vivas.mapped("incidencia_id")
        n = len(viejas)
        viejas.unlink()
        return n
