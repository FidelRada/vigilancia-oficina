import time

from odoo import api, fields, models
from odoo.exceptions import UserError, ValidationError
from odoo.tools import html_escape

from .incidencia import ctx_limpio


class CondoAlerta(models.Model):
    _name = "condo.alerta"
    _description = "Alerta del conector al administrador tecnico"
    _inherit = ["mail.thread", "mail.activity.mixin"]
    _order = "id desc"

    name = fields.Char("Resumen", required=True)
    detalle = fields.Text()
    fecha = fields.Datetime(default=fields.Datetime.now)

    @api.model
    def recibir_alerta(self, vals):
        self = ctx_limpio(self)
        self.env["condo.incidencia"]._chequea_servicio()
        if not isinstance(vals, dict) or set(vals) - {"summary", "note", "res_model", "activity_type"}:
            raise UserError("campos no permitidos")
        for c in ("summary", "note"):
            if vals.get(c) is not None and not isinstance(vals[c], str):
                raise ValidationError("%s debe ser texto" % c)
        a = self.sudo().create({"name": (vals.get("summary") or "alerta")[:200], "detalle": (vals.get("note") or "")[:2000],
                                "fecha": fields.Datetime.now()})
        admins = self.env.ref("condo_incidencias.condo_administrador").sudo().user_ids.filtered("active")
        nota = html_escape(a.detalle or "")      # el texto lo envia el conector: nunca como HTML (sin enlaces ni imagenes)
        for u in admins:
            a.activity_schedule("mail.mail_activity_data_todo", user_id=u.id, summary=a.name, note=nota)
        return {"id": a.id, "t": time.time()}
