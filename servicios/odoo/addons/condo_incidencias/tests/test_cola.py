from datetime import timedelta

from odoo import fields
from odoo.exceptions import AccessError
from odoo.tests.common import tagged

from .comun import CondoCase


@tagged("post_install", "-at_install")
class TestCola(CondoCase):
    def setUp(self):
        super().setUp()
        self.P = self.env["ir.config_parameter"].sudo()
        self.Inc = self.env["condo.incidencia"]

    def test_vencimiento_configurable(self):  # PT-RF-13, PT-RNF-43
        self.P.set_param("condo.plazo1_horas", "24")
        antes = fields.Datetime.now()
        inc, _ = self.crea()
        delta = inc.fecha_vencimiento - antes
        self.assertAlmostEqual(delta.total_seconds(), 24 * 3600, delta=5)
        self.P.set_param("condo.plazo1_horas", "0.05")   # 3 min sin tocar codigo
        inc2, _ = self.crea()
        self.assertAlmostEqual((inc2.fecha_vencimiento - fields.Datetime.now()).total_seconds(), 180, delta=5)

    def test_vista_de_vencidas(self):
        inc, _ = self.crea()
        self.assertFalse(self.Inc.search([("id", "=", inc.id), ("vencida", "=", True)]))
        inc.fecha_vencimiento = fields.Datetime.now() - timedelta(minutes=1)
        self.assertEqual(self.Inc.search([("id", "=", inc.id), ("vencida", "=", True)]), inc)
        self.assertTrue(inc.vencida)

    def _vence(self, inc, campo="fecha_vencimiento"):
        inc.sudo()[campo] = fields.Datetime.now() - timedelta(seconds=1)

    def test_nueva_escala_y_archiva_y_contador(self):  # PT-RF-14, PT-RF-15, PT-RNF-14
        inc, _ = self.crea(foto=self.foto_b64())
        self.assertEqual(len(inc.evidencia_ids), 1)
        base = self.Inc.with_user(self.revisor).contador_sin_atender()
        self._vence(inc)
        self.assertEqual(self.Inc._cron_escalar_y_archivar()["escaladas"] >= 1, True)
        self.assertEqual(inc.estado, "escalada")
        self.assertEqual(inc.revisor_suplente_id, self.suplente)
        self.assertTrue(self.env["mail.activity"].search([("res_id", "=", inc.id), ("res_model", "=", "condo.incidencia"),
                                                          ("user_id", "=", self.suplente.id)]))   # notificacion al suplente
        self.assertEqual(self.Inc.with_user(self.revisor).contador_sin_atender(), base)
        self._vence(inc, "fecha_vencimiento_2")
        self.Inc._cron_escalar_y_archivar()
        self.assertEqual(inc.estado, "archivada_sin_revisar")
        self.assertEqual(self.Inc.with_user(self.revisor).contador_sin_atender(), base + 1)
        self.assertFalse(inc.evidencia_ids)               # foto borrada, metadatos conservados
        self.assertTrue(inc.camara and inc.zona_id and inc.regla_id and inc.fecha_archivo)
        self.assertNotEqual(inc.estado, "confirmada")      # no es infraccion
        self.assertEqual([(t.de, t.a) for t in inc.transicion_ids], [("nueva", "escalada"), ("escalada", "archivada_sin_revisar")])

    def test_desde_en_revision(self):
        inc, _ = self.crea()
        inc.with_user(self.revisor).action_abrir()
        self._vence(inc)
        self.Inc._cron_escalar_y_archivar()
        self.assertEqual(inc.estado, "escalada")
        self._vence(inc, "fecha_vencimiento_2")
        self.Inc._cron_escalar_y_archivar()
        self.assertEqual(inc.estado, "archivada_sin_revisar")

    def test_decidida_no_se_escala(self):
        inc, _ = self.crea()
        inc.vivienda_id = self.vivienda
        inc.with_user(self.revisor).action_confirmar()
        self._vence(inc)
        self.Inc._cron_escalar_y_archivar()
        self.assertEqual(inc.estado, "confirmada")

    def test_metadatos_sin_plazo_por_defecto(self):  # Q14
        self.assertEqual(self.P.get_param("condo.metadatos_plazo_dias"), "0")
        inc, _ = self.crea()
        inc.sudo().write({"estado": "escalada"})
        inc.sudo().write({"estado": "archivada_sin_revisar", "fecha_archivo": "2000-01-01"})
        self.assertEqual(self.Inc._cron_metadatos(), 0)
        self.assertTrue(inc.exists())
        self.P.set_param("condo.metadatos_plazo_dias", "30")
        self.assertGreaterEqual(self.Inc._cron_metadatos(), 1)
        self.P.set_param("condo.metadatos_plazo_dias", "0")

    def test_contador_solo_revisor_y_admin(self):  # acceso restringido de contador_sin_atender
        inc, _ = self.crea()
        self._vence(inc)
        self.Inc._cron_escalar_y_archivar()
        self._vence(inc, "fecha_vencimiento_2")
        self.Inc._cron_escalar_y_archivar()
        n = self.Inc.with_user(self.revisor).contador_sin_atender()
        self.assertGreaterEqual(n, 1)
        self.assertEqual(self.Inc.with_user(self.admin).contador_sin_atender(), n)
        for u in (self.consulta, self.residente, self.bot):
            with self.assertRaises(AccessError):
                self.Inc.with_user(u).contador_sin_atender()
