from odoo import api, fields, models
from odoo.exceptions import ValidationError


class CondoZona(models.Model):
    _name = "condo.zona"
    _description = "Zona vigilada"
    _order = "camara, name"

    name = fields.Char("Nombre", required=True)
    camara = fields.Char("Camara", required=True)
    finalidad = fields.Text("Finalidad declarada", required=True, help="RNF-33: toda camara declara su finalidad.")
    tipo = fields.Selection([("norma", "Norma"), ("acceso_exterior", "Acceso exterior"), ("acceso_interior", "Acceso interior")],
                            default="norma", required=True)
    objetos = fields.Char("Objetos vigilados", help="Etiquetas separadas por coma (person, dog, cat, car)")
    poligono = fields.Text("Poligono", help="Puntos x,y normalizados separados por espacio; opcional")
    franja_desde = fields.Float("Franja desde (h)", help="Opcional. Hora local, p. ej. 8.0")
    franja_hasta = fields.Float("Franja hasta (h)")
    regla_ids = fields.One2many("condo.regla", "zona_id", string="Reglas")
    contigua_id = fields.Many2one("condo.zona", string="Zona contigua (par del cruce)", ondelete="restrict",
                                  help="T4.1: solo para zonas de acceso. La zona del otro lado del cruce: misma camara, tipo opuesto y reciproca.")

    _nombre_camara_unico = models.Constraint("UNIQUE (name, camara)", "Ya existe una zona con ese nombre en la camara.")
    _contigua_unica = models.Constraint("UNIQUE (contigua_id)", "Esa zona ya es la contigua de otra: un par de acceso son solo dos zonas.")

    @api.model_create_multi
    def create(self, vals_list):
        zonas = super().create(vals_list)
        zonas._refleja_contigua()
        return zonas

    def write(self, vals):
        previas = self.mapped("contigua_id") if "contigua_id" in vals else self.browse()
        res = super().write(vals)
        if "contigua_id" in vals:
            for o in previas:          # la zona que dejo de ser par ya no apunta de vuelta
                if o.contigua_id in self and o.contigua_id.contigua_id != o:
                    o.with_context(condo_sin_reflejo=True).contigua_id = False
            self._refleja_contigua()
        return res

    def _refleja_contigua(self):
        """T4.1: el par es reciproco por construccion: si A declara a B como contigua (y B no apunta a otra, lo valida la restriccion),
        B queda apuntando a A. Se aplica despues de validar."""
        if self.env.context.get("condo_sin_reflejo"):
            return
        for z in self:
            o = z.contigua_id
            if o and o.contigua_id != z:
                o.with_context(condo_sin_reflejo=True).contigua_id = z

    @api.constrains("contigua_id", "tipo", "camara")
    def _check_contigua(self):
        """T4.1: dos zonas declaradas como par deben ser de acceso, de la misma camara, de tipo opuesto y reciprocas. Tambien se revisan
        las zonas que apuntan a esta (si se cambia su tipo o camara despues)."""
        for z in self | self.search([("contigua_id", "in", self.ids)]):
            o = z.contigua_id
            if not o:
                continue
            if o == z:
                raise ValidationError("Una zona no puede ser contigua de si misma.")
            if z.tipo == "norma" or o.tipo == "norma":
                raise ValidationError("Solo las zonas de acceso (exterior e interior) pueden declararse como par.")
            if z.tipo == o.tipo:
                raise ValidationError("Un par de acceso necesita tipos opuestos (exterior e interior).")
            if z.camara != o.camara:
                raise ValidationError("Las dos zonas de un par deben ser de la misma camara: no son contiguas.")
            if o.contigua_id and o.contigua_id != z:
                raise ValidationError("El par no es reciproco: %s ya es contigua de otra zona." % o.name)

    @api.constrains("franja_desde", "franja_hasta")
    def _check_franja(self):
        for z in self:
            for v in (z.franja_desde, z.franja_hasta):
                if not 0.0 <= v <= 24.0:
                    raise ValidationError("La franja horaria debe estar entre 0 y 24 horas.")

    @api.constrains("poligono")
    def _check_poligono(self):
        for z in self.filtered("poligono"):
            try:
                pts = [tuple(float(c) for c in p.split(",")) for p in z.poligono.split()]
            except ValueError:
                raise ValidationError("Poligono invalido: use puntos 'x,y' separados por espacio.")
            if len(pts) < 3 or any(len(p) != 2 for p in pts):
                raise ValidationError("Un poligono necesita al menos 3 puntos 'x,y'.")


class CondoRegla(models.Model):
    _name = "condo.regla"
    _description = "Regla de deteccion"
    _order = "codigo"

    codigo = fields.Char("Codigo", required=True)
    zona_id = fields.Many2one("condo.zona", string="Zona", required=True, ondelete="restrict")
    etiquetas = fields.Char("Etiquetas", required=True, help="person, dog, cat, car")
    inercia = fields.Integer("Inercia (cuadros)", default=3)
    permanencia_s = fields.Integer("Permanencia (s)")
    t_min = fields.Integer("T (min)")
    ventana_s = fields.Integer("Ventana (s)")
    antirrebote_s = fields.Integer("Antirrebote (s)", default=120)
    activa = fields.Boolean(default=True)

    _codigo_unico = models.Constraint("UNIQUE (codigo)", "El codigo de regla debe ser unico.")

    @api.constrains("inercia", "permanencia_s", "t_min", "ventana_s", "antirrebote_s")
    def _check_positivos(self):
        for r in self:
            if min(r.inercia, r.permanencia_s, r.t_min, r.ventana_s, r.antirrebote_s) < 0:
                raise ValidationError("Los valores de la regla deben ser positivos.")
