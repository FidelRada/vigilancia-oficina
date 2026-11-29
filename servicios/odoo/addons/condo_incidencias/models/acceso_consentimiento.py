import json
import logging
import os
import time
from datetime import timedelta

from odoo import api, fields, models
from odoo.tools import config
from odoo.exceptions import AccessError, UserError, ValidationError

from .incidencia import G_ADMIN, ctx_limpio

_logger = logging.getLogger(__name__)
# D-M1: tolerancia ante un reloj del conector adelantado; mas alla, la fecha se ajusta a "ahora" (y se avisa). Un acceso mas antiguo que
# el plazo de conservacion (condo.accesos_dias, 30 d) se rechaza: ya estaria vencido y evadiria el criterio con una fecha manipulada.
TOLERANCIA_FUTURO = timedelta(minutes=5)


# S2: libro EXTERNO de revocaciones (fuera de la base y de sus copias de seguridad): una linea JSON por revocacion con SOLO identificadores
# (base, id del consentimiento, id del contacto y fecha); sin nombre, correo ni imagen. restore.sh lo lee tras restaurar una copia anterior
# a la revocacion y la vuelve a aplicar (si no, la copia devuelve consentimiento, imagen de referencia y accesos con nombre).
# Vive en el volumen de datos de Odoo (no en la base). La variable CONDO_LIBRO_REVOCACIONES solo la usan las pruebas.
LIBRO_REVOCACIONES = "condo_libro_revocaciones.jsonl"


def ruta_libro_revocaciones():
    return os.environ.get("CONDO_LIBRO_REVOCACIONES") or os.path.join(config["data_dir"], LIBRO_REVOCACIONES)


def anota_libro_revocaciones(entradas, ruta=None):
    """Agrega las entradas (lista de dicts) al libro. Se llama DESPUES del commit de la revocacion (cr.postcommit): si la transaccion se
    revierte no queda rastro. Un fallo de escritura se registra en el log, no deshace la revocacion (la privacidad del residente no puede
    depender del disco del libro); queda declarado en LIMITES.md. En modo de pruebas solo escribe si se fija CONDO_LIBRO_REVOCACIONES."""
    if config["test_enable"] and not os.environ.get("CONDO_LIBRO_REVOCACIONES"):
        return False
    ruta = ruta or ruta_libro_revocaciones()
    try:
        os.makedirs(os.path.dirname(ruta), exist_ok=True)
        fd = os.open(ruta, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
        with os.fdopen(fd, "a", encoding="utf-8") as f:
            f.write("".join(json.dumps(e, sort_keys=True) + "\n" for e in entradas))
        return True
    except OSError:
        _logger.error("condo: NO se pudo anotar la revocacion en el libro externo (%s); una restauracion no la reaplicaria", ruta)
        return False


def _sin_control(texto):
    """True si el texto lleva caracteres de control (NUL, saltos, tabuladores...): PostgreSQL rechaza NUL con un 500."""
    return any(ord(c) < 32 or ord(c) == 127 for c in texto)


class CondoRegistroAcceso(models.Model):
    _name = "condo.registro_acceso"
    _description = "Registro de acceso (solo conteo; sin placa)"
    _order = "fecha_hora desc"

    camara = fields.Char(required=True)
    fecha_hora = fields.Datetime(required=True)
    sentido = fields.Selection([("entrada", "Entrada"), ("salida", "Salida")], required=True)
    nombre = fields.Char(default="desconocido", required=True)
    partner_id = fields.Many2one("res.partner", string="Residente (solo con consentimiento)")
    clave_idempotencia = fields.Char("Clave de idempotencia", index=True, readonly=True, copy=False,
                                     groups="condo_incidencias.condo_administrador",      # R-3: enlaza con ids de Frigate; Consulta y Residente no la leen
                                     help="T4.3: la fija el conector (camara|ids del cruce|zonas); un reenvio con la misma clave no crea otro registro.")

    _clave_idempotencia_unica = models.Constraint("UNIQUE (clave_idempotencia)", "clave_idempotencia_unica")

    @api.model
    def _resuelve_identidad(self, sub_label):
        """Compuerta de identidad (T3.10). Devuelve (nombre, partner_id). Solo si sub_label coincide EXACTAMENTE con el nombre de un
        unico residente con consentimiento vigente; en cualquier otro caso (sin consentimiento, revocado, ambiguo, tipo raro) falla
        cerrado a ("desconocido", False), sin excepcion y sin dato biometrico."""
        if not isinstance(sub_label, str) or not sub_label or len(sub_label) > 128 or _sin_control(sub_label):
            return "desconocido", False        # E-7: NUL y demas caracteres de control no son un nombre (antes: 500 y acceso perdido)
        # E-6: la identidad es por nombre; si hay mas de un res.partner con ese nombre (activo o archivado) es ambigua, y un partner
        # archivado no se atribuye.
        homonimos = self.env["res.partner"].sudo().with_context(active_test=False).search_count([("name", "=", sub_label)])
        cons = self.env["condo.consentimiento"].sudo().search([("vigente", "=", True), ("partner_id.name", "=", sub_label)])
        if homonimos != 1 or len(cons) != 1 or cons.partner_id.name != sub_label or not cons.partner_id.active:
            return "desconocido", False
        # E-4: serializa contra la revocacion. Un UPDATE (aunque no cambie el valor) crea una version nueva de la fila del consentimiento:
        # si una revocacion concurrente ya la cambio (o la cambia antes de que este acceso confirme) la transaccion que llega segunda
        # falla por serializacion (REPEATABLE READ) y el conector reintenta: nunca se inserta un acceso con nombre despues de revocar.
        self.env["condo.consentimiento"].flush_model(["vigente"])
        self.env.cr.execute("UPDATE condo_consentimiento SET vigente = vigente WHERE id = %s AND vigente RETURNING id", (cons.id,))
        if not self.env.cr.fetchone():
            return "desconocido", False
        return cons.partner_id.name, cons.partner_id.id

    @api.model
    def recibir_acceso(self, vals):
        """Metodo unico de entrada del conector para accesos (RF-16, T4.3). Un cruce = un registro: `clave_idempotencia` repetida devuelve
        el existente (`creada: False`) sin crear otro. `desconocido: true` (operacion normal) fija «desconocido» sin consultar identidad."""
        self = ctx_limpio(self)
        self.env["condo.incidencia"]._chequea_servicio()
        if not isinstance(vals, dict):
            raise ValidationError("vals debe ser un objeto")
        permitidos = {"camara", "fecha_hora", "sentido"}
        extra = set(vals) - permitidos - {"desconocido", "sub_label", "clave_idempotencia"}
        if extra:
            raise UserError("campos no permitidos: %s" % ",".join(sorted(extra)))
        if not all(vals.get(k) for k in permitidos):
            raise ValidationError("faltan campos: camara, fecha_hora, sentido")
        if "desconocido" in vals and not isinstance(vals["desconocido"], bool):
            raise ValidationError("desconocido debe ser verdadero o falso")
        clave = vals.get("clave_idempotencia")
        if clave is not None and (not isinstance(clave, str) or not clave or len(clave) > 200 or _sin_control(clave)):
            raise ValidationError("clave_idempotencia debe ser texto de hasta 200 caracteres, sin caracteres de control")
        if not isinstance(vals["camara"], str) or len(vals["camara"]) > 64 or _sin_control(vals["camara"]):
            raise ValidationError("camara debe ser texto de hasta 64 caracteres, sin caracteres de control")
        if vals["sentido"] not in ("entrada", "salida"):
            raise ValidationError("sentido debe ser 'entrada' o 'salida'")
        if not isinstance(vals["fecha_hora"], str):
            raise ValidationError("fecha_hora debe ser texto ISO 8601")
        fh = self.env["condo.incidencia"]._parsea_fecha(vals["fecha_hora"])
        # D-M1: la edad de un acceso (30 dias) se mide desde fecha_hora, que aporta el conector. Una fecha futura la haria inmortal
        # (2099 nunca se purga): mas alla de la tolerancia se ajusta a "ahora" con aviso; una anterior al plazo se rechaza.
        ahora = fields.Datetime.now()
        ajustada = False
        if fh > ahora + TOLERANCIA_FUTURO:
            _logger.warning("condo acceso: fecha_hora %s en el futuro (ahora %s); se ajusta a la hora del servidor", fh, ahora)
            fh, ajustada = ahora, True
        dias = self.env["condo.incidencia"]._dias_conservacion("condo.accesos_dias", 30)
        if fh < ahora - timedelta(days=dias):
            raise ValidationError("fecha_hora anterior al plazo de conservacion de %g dias: el acceso ya estaria vencido" % dias)
        # T3.10: la identidad solo se asigna con consentimiento vigente (sin el, "desconocido" y sin partner; Q06).
        # nombre y partner_id nunca vienen del conector: los fija la compuerta.
        if clave:
            previo = self.sudo().search([("clave_idempotencia", "=", clave)], limit=1)
            if previo:
                return {"id": previo.id, "creada": False, "t4": time.time(), "t5": time.time()}
        nombre, partner_id = ("desconocido", False) if vals.get("desconocido") is True else self._resuelve_identidad(vals.get("sub_label"))
        rec = self.sudo().create({"camara": vals["camara"], "fecha_hora": fh, "sentido": vals["sentido"],
                                  "nombre": nombre, "partner_id": partner_id, "clave_idempotencia": clave or False})
        res = {"id": rec.id, "creada": True, "t4": time.time(), "t5": time.time()}
        if ajustada:
            res["fecha_ajustada"] = True
        return res


class CondoConsentimiento(models.Model):
    _name = "condo.consentimiento"
    _description = "Consentimiento de residente (alcance fijo: registro de accesos)"

    partner_id = fields.Many2one("res.partner", string="Residente", required=True)
    fecha = fields.Date(default=fields.Date.context_today, required=True)
    alcance = fields.Selection([("accesos", "Solo registro de accesos")], default="accesos", required=True, readonly=True)
    vigente = fields.Boolean(default=True)
    imagen_ids = fields.One2many("condo.imagen_referencia", "consentimiento_id", string="Imagenes de referencia (sinteticas)",
                                 groups="condo_incidencias.condo_administrador")
    imagenes_referencia = fields.Char("Imagenes de referencia sinteticas (nombres)", compute="_compute_imagenes_referencia",
                                      groups="condo_incidencias.condo_administrador")
    fecha_revocacion = fields.Datetime(readonly=True)
    usuario_revoca_id = fields.Many2one("res.users", readonly=True)

    # campos que ninguna escritura directa puede tocar: la fecha y el usuario de la revocacion los fija solo la revocacion
    _INMUTABLES = ("partner_id", "fecha", "alcance", "fecha_revocacion", "usuario_revoca_id")

    @api.depends("imagen_ids.nombre")
    def _compute_imagenes_referencia(self):
        for c in self:
            c.imagenes_referencia = ", ".join(c.imagen_ids.mapped("nombre"))

    @api.constrains("partner_id", "vigente")
    def _check_unico_vigente(self):
        for c in self.filtered("vigente"):
            if self.search_count([("partner_id", "=", c.partner_id.id), ("vigente", "=", True), ("id", "!=", c.id)]):
                raise ValidationError("El residente ya tiene un consentimiento vigente.")

    @api.model_create_multi
    def create(self, vals_list):
        self = ctx_limpio(self)     # E-5: default_vigente / default_fecha_revocacion / default_usuario_revoca_id del cliente no cuentan
        for v in vals_list:
            if v.get("vigente") is False or v.get("fecha_revocacion") or v.get("usuario_revoca_id"):
                raise UserError("Un consentimiento nace vigente: la revocacion deja su propia fecha y usuario.")
        return super().create(vals_list)

    def write(self, vals):
        self = ctx_limpio(self)
        vals = dict(vals)
        if any(k in vals for k in self._INMUTABLES):
            raise UserError("Fecha, alcance, residente y datos de la revocacion no se editan.")
        if "vigente" in vals:
            if vals["vigente"]:
                if self.filtered(lambda c: not c.vigente):
                    raise UserError("Un consentimiento revocado no se reactiva: se otorga uno nuevo.")
            else:
                vals.pop("vigente")
                self._revoca()
        return super().write(vals) if vals else True

    def _revoca(self, anota=True):
        """Revocacion (T3.10): solo Administrador, idempotente (una ya revocada no se toca), atomica (una transaccion).
        Deja fecha y usuario en el propio consentimiento, borra las imagenes de referencia y pasa a «desconocido» el nombre de TODOS los
        accesos del residente, previos y nuevos (D5). Las copias de seguridad la retienen hasta su purga (Q07)."""
        if not (self.env.su or self.env.user.has_group(G_ADMIN)):
            raise AccessError("Solo el Administrador tecnico revoca un consentimiento.")
        nuevas = []
        for c in self.filtered("vigente"):
            super(CondoConsentimiento, c).write({"vigente": False, "fecha_revocacion": fields.Datetime.now(),
                                                  "usuario_revoca_id": self.env.user.id})
            nuevas.append({"v": 1, "bd": self.env.cr.dbname, "consentimiento_id": c.id, "partner_id": c.partner_id.id,
                           "fecha": fields.Datetime.to_string(fields.Datetime.now())})
            c.flush_recordset(["vigente", "fecha_revocacion", "usuario_revoca_id"])   # E-4: toma el bloqueo de la fila ya (no al confirmar)
            c.sudo().imagen_ids.unlink()
            self.env["condo.registro_acceso"].sudo().search([("partner_id", "=", c.partner_id.id)]).write(
                {"nombre": "desconocido", "partner_id": False})
        if nuevas and anota:
            self.env.cr.postcommit.add(lambda: anota_libro_revocaciones(nuevas))      # S2: libro externo, solo si la transaccion se confirma

    @api.model
    def reaplicar_revocaciones(self, entradas):
        """S2: tras restaurar una copia ANTERIOR a una revocacion, vuelve a revocar lo que el libro externo dice que se revoco (borra las
        imagenes de referencia y pasa a «desconocido» los accesos). Solo servidor (env.su: `odoo shell`, como reaplicar_desde_libro).
        entradas = [{consentimiento_id, partner_id}]. Idempotente. Un id inexistente se ignora; si el contacto no coincide (un id de otra
        base) NO se toca ('discordantes'). No vuelve a anotar en el libro."""
        if not self.env.su:
            raise AccessError("La reaplicacion de revocaciones solo la ejecuta el servidor (restore.sh con odoo shell).")
        if not isinstance(entradas, list):
            raise UserError("entradas debe ser una lista")
        S = ctx_limpio(self)      # sin .sudo(): env.su ya esta garantizado por la guarda de arriba
        res = {"revocadas": 0, "ya_revocadas": 0, "ignoradas": [], "discordantes": [], "errores": []}
        for i, e in enumerate(entradas):
            try:
                cid, pid = e["consentimiento_id"], e["partner_id"]
                if any(isinstance(x, bool) or not isinstance(x, int) for x in (cid, pid)):
                    raise UserError("ids invalidos")
                c = S.browse(cid).exists()
                if not c:
                    res["ignoradas"].append(cid)
                elif c.partner_id.id != pid:
                    res["discordantes"].append(cid)
                elif not c.vigente:
                    res["ya_revocadas"] += 1
                else:
                    with self.env.cr.savepoint():
                        c._revoca(anota=False)
                    res["revocadas"] += 1
            except Exception as ex:      # noqa: BLE001  una entrada mala no impide las demas; restore.sh falla cerrado si hay errores
                _logger.exception("condo reaplicar_revocaciones: entrada %d", i)
                res["errores"].append("entrada %d: %s" % (i, type(ex).__name__))
        return res

    def action_revocar(self):
        self = ctx_limpio(self)
        self._revoca()
        return True

    def agregar_imagen_referencia(self, nombre, datos):
        """Alta de una imagen de referencia SINTETICA (solo Administrador, solo con consentimiento vigente). El binario nunca pasa por
        create del ORM: lo guarda este metodo con sudo() porque el campo esta protegido por el grupo tecnico sin usuarios."""
        self = ctx_limpio(self)
        if not self.env.user.has_group(G_ADMIN):
            raise AccessError("Solo el Administrador tecnico agrega imagenes de referencia.")
        self.ensure_one()
        if not self.vigente:
            raise UserError("El consentimiento esta revocado: no se agregan imagenes.")
        if len(self.sudo().imagen_ids) >= 5:
            raise UserError("Maximo 5 imagenes de referencia por consentimiento.")
        img = self.env["condo.imagen_referencia"].sudo().create({"consentimiento_id": self.id, "nombre": nombre, "datos": datos})
        return {"id": img.id}
