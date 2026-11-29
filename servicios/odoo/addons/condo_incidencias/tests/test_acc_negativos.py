"""T4.7: sin campo de placa, sin exportacion ni agrupacion por persona, y los accesos no crean incidencias."""
import re

from odoo import fields
from odoo.exceptions import UserError
from odoo.tests.common import tagged

from .comun import CondoCase, iso

PLACA = re.compile(r"placa|plate|matricula|licence|license", re.I)
CONTEOS = ("condo.acceso_conteo_dia", "condo.acceso_conteo_sentido", "condo.acceso_conteo_camara")
PERSONA = {"nombre", "partner_id", "sub_label", "residente_id", "persona_id", "usuario_id", "clave_idempotencia"}


@tagged("post_install", "-at_install")
class TestNegativosAccesos(CondoCase):
    """T4.7: sin placa, sin exportacion ni agrupacion por persona, y los accesos no crean incidencias."""

    def test_sin_campo_de_placa_en_registro_ni_en_conteos(self):
        for m in ("condo.registro_acceso",) + CONTEOS:
            for nombre, f in self.env[m].sudo().fields_get().items():
                self.assertNotRegex(nombre, PLACA, "%s.%s" % (m, nombre))
                self.assertNotRegex(f.get("string") or "", PLACA, "%s.%s" % (m, nombre))

    def test_recibir_acceso_rechaza_placa_y_cualquier_campo_extra(self):
        base = {"camara": "t4-cam", "fecha_hora": iso(fields.Datetime.now()), "sentido": "entrada"}
        for extra in ("placa", "plate", "license_plate", "matricula", "etiqueta", "nombre", "partner_id", "foto", "label"):
            with self.assertRaisesRegex(UserError, "no permitidos"):
                self.env["condo.registro_acceso"].with_user(self.bot).recibir_acceso(dict(base, **{extra: "ABC123"}))

    def test_los_conteos_no_tienen_campos_de_persona(self):
        for m in CONTEOS:
            campos = set(self.env[m].sudo().fields_get())
            self.assertFalse(campos & PERSONA, "%s expone %s" % (m, campos & PERSONA))

    def test_conteos_sin_exportacion_filtro_ni_informe(self):
        for m in CONTEOS:
            self.assertFalse(self.env["ir.exports"].sudo().search([("resource", "=", m)]), m)
            self.assertFalse(self.env["ir.filters"].sudo().with_context(active_test=False).search([("model_id", "=", m)]), m)
            self.assertFalse(self.env["ir.actions.report"].sudo().search([("model", "=", m)]), m)
            self.assertFalse(self.env["ir.actions.server"].sudo().search([("model_id.model", "=", m)]), m)
            for a in self.env["ir.actions.act_window"].sudo().search([("res_model", "=", m)]):
                self.assertEqual(a.view_mode, "list")
                self.assertNotRegex(a.context or "", r"group_?by|groupby", m)
            for v in self.env["ir.ui.view"].sudo().with_context(active_test=False).search([("model", "=", m)]):
                self.assertNotRegex(v.arch_db or "", r"group_?by|groupby|expand|<pivot|<graph", "%s %s" % (m, v.name))

    def test_los_conteos_no_se_pueden_agrupar_por_persona(self):
        """read_group por un campo de persona en un conteo: no existe el campo, asi que el ORM lo rechaza."""
        for m in CONTEOS:
            for campo in ("nombre", "partner_id", "sub_label"):
                with self.assertRaises(Exception):
                    self.env[m].with_user(self.consulta).read_group([], ["total"], [campo])

    def test_generar_accesos_no_crece_la_tabla_de_incidencias(self):
        Inc = self.env["condo.incidencia"].sudo().with_context(active_test=False)
        antes = Inc.search_count([])
        base = fields.Datetime.now()
        for i in range(25):
            self.env["condo.registro_acceso"].with_user(self.bot).recibir_acceso({
                "camara": "t4-cam", "fecha_hora": iso(base), "sentido": "entrada" if i % 2 else "salida", "desconocido": True,
                "clave_idempotencia": "acceso|t47|%d" % i})
        self.assertEqual(Inc.search_count([]), antes)
        self.assertEqual(self.env["condo.evidencia"].sudo().search_count([("incidencia_id.name", "like", "t47")]), 0)
        self.assertEqual(self.env["condo.orden_borrado"].sudo().search_count([("evidencia_ref", "like", "t47")]), 0)

    def test_mutacion_el_detector_de_placa_se_activa(self):
        """Prueba de la prueba: un campo `placa_vehiculo` nuevo en un conteo seria detectado por la regex."""
        self.assertRegex("placa_vehiculo", PLACA)
        self.assertRegex("License Plate", PLACA)
