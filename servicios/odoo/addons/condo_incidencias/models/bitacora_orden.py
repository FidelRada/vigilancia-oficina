from odoo import api, fields, models
from odoo.exceptions import AccessError, UserError



class CondoBitacora(models.Model):
    _name = "condo.bitacora_consulta"
    _description = "Bitacora de consultas de evidencia (sin plazo en el MVP)"
    _order = "fecha desc, id desc"

    usuario_id = fields.Many2one("res.users", required=True, readonly=True)
    recurso_modelo = fields.Char(readonly=True)
    recurso_id = fields.Integer(readonly=True)
    tipo = fields.Selection([("foto", "Foto"), ("clip", "Clip")], readonly=True)
    fecha = fields.Datetime(default=fields.Datetime.now, readonly=True)
    resultado = fields.Selection([("permitido", "Permitido"), ("denegado", "Denegado")], readonly=True)
    ruta = fields.Char(readonly=True)

    @api.model
    @api.private
    def registrar(self, usuario_id, recurso_modelo, recurso_id, tipo, resultado, ruta):
        """UNICO punto de escritura de la bitacora (T3.1). Es privado (no se puede llamar por RPC ni JSON-2: falsificaria filas) y solo
        lo invocan los controladores de evidencia. La bitacora sigue sin write/unlink desde la interfaz."""
        if tipo not in ("foto", "clip") or resultado not in ("permitido", "denegado"):
            raise UserError("registro de bitacora invalido")
        return self.sudo().create({"usuario_id": int(usuario_id), "recurso_modelo": str(recurso_modelo)[:64], "recurso_id": int(recurso_id),
                                   "tipo": tipo, "resultado": resultado, "ruta": str(ruta)[:200]})

    def write(self, vals):
        raise AccessError("La bitacora no es editable.")

    def unlink(self):
        raise AccessError("La bitacora no se borra desde la interfaz.")
