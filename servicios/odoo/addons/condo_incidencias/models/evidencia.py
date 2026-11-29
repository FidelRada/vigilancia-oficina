from odoo import fields, models


class CondoEvidencia(models.Model):
    _name = "condo.evidencia"
    _description = "Evidencia (foto o clip)"

    incidencia_id = fields.Many2one("condo.incidencia", required=True, ondelete="cascade", index=True)
    tipo = fields.Selection([("foto", "Foto"), ("clip", "Clip")], required=True)
    # H7: binario FUERA de ir.attachment y protegido por un grupo tecnico SIN usuarios; solo el codigo con sudo() lo toca.
    datos = fields.Binary("Datos", attachment=False, groups="condo_incidencias.condo_binario")
    tamano = fields.Integer("Tamano (bytes)", readonly=True)
    fecha_alta = fields.Datetime(default=fields.Datetime.now, readonly=True)
    fecha_purga = fields.Datetime("Fecha de purga")
    origen = fields.Selection([("conector", "Conector"), ("export", "Exportacion")], default="conector")
    eliminada_en_frigate = fields.Boolean()
    # T3.4: datos de la copia del clip (el conector los envia con recibir_clip; sha256 y tamano ya verificados)
    nombre = fields.Char(readonly=True)
    sha256 = fields.Char(readonly=True)
    recortado = fields.Boolean(readonly=True, help="El clip se recorto al limite antes de copiarlo (puede no ser reproducible).")
