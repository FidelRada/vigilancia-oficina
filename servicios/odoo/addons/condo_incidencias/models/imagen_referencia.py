import base64
import binascii
import re

from odoo import api, fields, models
from odoo.exceptions import ValidationError

MARCA = b"IMAGEN-REFERENCIA-SINTETICA|"   # toda imagen de referencia del MVP lleva este rotulo: son bytes sinteticos, no un rostro
# E-3: el rotulo solo como prefijo no prueba nada (rotulo + un JPEG real pasaba). El contenido COMPLETO debe ser el rotulo seguido de un
# sufijo ASCII imprimible de hasta 1 KB: no cabe ninguna imagen (JPEG, PNG, GIF, WEBP...) y se rechazan ademas sus firmas por si se relaja.
MAX_SUFIJO = 1024
SUFIJO_OK = re.compile(rb"[A-Za-z0-9._:|=,;+/ -]{0,%d}" % MAX_SUFIJO)
FIRMAS_IMAGEN = (b"\xff\xd8\xff", b"\x89PNG", b"GIF8", b"RIFF", b"BM", b"II*\x00", b"MM\x00*")
NOMBRE_OK = re.compile(r"[A-Za-z0-9._-]{1,80}")


class CondoImagenReferencia(models.Model):
    _name = "condo.imagen_referencia"
    _description = "Imagen de referencia SINTETICA (solo con consentimiento; sin reconocimiento facial)"

    consentimiento_id = fields.Many2one("condo.consentimiento", required=True, ondelete="cascade", index=True)
    nombre = fields.Char(required=True)
    # Igual que condo.evidencia.datos: FUERA de ir.attachment y tras un grupo tecnico SIN usuarios; solo el codigo con sudo() lo toca.
    datos = fields.Binary("Datos", attachment=False, groups="condo_incidencias.condo_binario")
    tamano = fields.Integer("Tamano (bytes)", readonly=True)
    fecha_alta = fields.Datetime(default=fields.Datetime.now, readonly=True)

    @api.constrains("nombre", "datos")
    def _check_sintetica(self):
        for r in self.sudo():
            if not isinstance(r.nombre, str) or not NOMBRE_OK.fullmatch(r.nombre):
                raise ValidationError("nombre invalido (1 a 80 caracteres A-Z a-z 0-9 . _ -)")
            try:
                crudo = base64.b64decode(r.datos or b"", validate=True)
            except (binascii.Error, ValueError):
                raise ValidationError("datos no es base64 valido")
            if not crudo.startswith(MARCA):
                raise ValidationError("Solo se admiten bytes sinteticos rotulados (%s...); no se guardan imagenes reales." % MARCA.decode())
            sufijo = crudo[len(MARCA):]
            if sufijo.startswith(FIRMAS_IMAGEN) or not SUFIJO_OK.fullmatch(sufijo):
                raise ValidationError("Tras el rotulo solo se admite texto ASCII imprimible de hasta %d bytes; no se guardan imagenes reales." % MAX_SUFIJO)

    @api.model_create_multi
    def create(self, vals_list):
        for v in vals_list:
            d = v.get("datos")
            if d:
                try:
                    v["tamano"] = len(base64.b64decode(d, validate=True))
                except (binascii.Error, ValueError, TypeError):
                    pass   # la restriccion lo rechaza con un mensaje claro
        return super().create(vals_list)
