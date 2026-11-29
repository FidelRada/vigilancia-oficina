from psycopg2 import IntegrityError

from odoo.exceptions import ValidationError
from odoo.tests.common import tagged
from odoo.tools import mute_logger

from .comun import CondoCase


@tagged("post_install", "-at_install")
class TestModelos(CondoCase):
    def test_zona_con_poligono_objetos_franja(self):  # PT-RF-01
        z = self.env["condo.zona"].create({"name": "z_t1", "camara": "camT", "finalidad": "prueba", "objetos": "person",
                                           "poligono": "0,0 1,0 1,1 0,1", "franja_desde": 8.0, "franja_hasta": 20.0})
        z2 = self.env["condo.zona"].search([("name", "=", "z_t1")])
        self.assertEqual(z, z2)
        self.assertEqual((z2.franja_desde, z2.franja_hasta, z2.objetos), (8.0, 20.0, "person"))
        sin = self.env["condo.zona"].create({"name": "z_t2", "camara": "camT", "finalidad": "prueba"})
        self.assertFalse(sin.poligono)

    def test_poligono_invalido(self):
        with self.assertRaises(ValidationError):
            self.env["condo.zona"].create({"name": "z_x", "camara": "camT", "finalidad": "p", "poligono": "0,0 1,1"})

    def test_finalidad_obligatoria_y_unica(self):  # RNF-33
        with self.assertRaises(Exception), mute_logger("odoo.sql_db"):
            self.env["condo.zona"].create({"name": "z_sinfin", "camara": "camT"})
        self.env["condo.zona"].create({"name": "z_u", "camara": "camT", "finalidad": "p"})
        with self.assertRaises(IntegrityError), mute_logger("odoo.sql_db"):
            self.env["condo.zona"].create({"name": "z_u", "camara": "camT", "finalidad": "p"})

    def test_regla_valores_positivos(self):
        with self.assertRaises(ValidationError):
            self.env["condo.regla"].create({"codigo": "R_NEG", "zona_id": self.regla.zona_id.id, "etiquetas": "person", "permanencia_s": -1})

    def test_duplicado_frigate_regla_error_de_restriccion(self):  # PT-RF-09 / H2
        vals = {"frigate_id": "dup-1", "regla_id": self.regla.id, "camara": "cam1"}
        self.env["condo.incidencia"].create(vals)
        with self.assertRaises(IntegrityError), mute_logger("odoo.sql_db"):
            self.env["condo.incidencia"].create(vals)

    def test_los_seis_modelos_y_vivienda_existen(self):  # PT-RF-09
        for m in ("condo.zona", "condo.regla", "condo.incidencia", "condo.evidencia", "condo.registro_acceso",
                  "condo.consentimiento", "condo.vivienda", "condo.bitacora_consulta", "condo.orden_borrado", "condo.imagen_referencia"):
            self.assertIn(m, self.env, m)
            self.env[m].search([], limit=1)
        inc, _ = self.crea()
        self.assertTrue(inc.regla_id and inc.zona_id and "evidencia_ids" in inc._fields)

    def test_consentimiento_un_solo_vigente_y_revocacion(self):
        p = self.residente.partner_id
        c = self.env["condo.consentimiento"].create({"partner_id": p.id})
        with self.assertRaises(ValidationError):
            self.env["condo.consentimiento"].create({"partner_id": p.id})
        c.with_user(self.admin).action_revocar()
        self.assertFalse(c.vigente)
        self.assertEqual(c.usuario_revoca_id, self.admin)
        self.assertTrue(c.fecha_revocacion)
