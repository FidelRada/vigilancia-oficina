from odoo import fields, models


class CondoVivienda(models.Model):
    _name = "condo.vivienda"
    _description = "Vivienda"
    _inherit = ["mail.thread"]

    name = fields.Char("Nombre", required=True)
    residente_ids = fields.Many2many("res.partner", string="Residentes (contactos de usuarios portal)")
    responsable_id = fields.Many2one("res.partner", string="Responsable")
    seguimiento_ids = fields.One2many("condo.incidencia", "vivienda_id", string="Incidencias confirmadas")

    _nombre_unico = models.Constraint("UNIQUE (name)", "El nombre de la vivienda debe ser unico.")
