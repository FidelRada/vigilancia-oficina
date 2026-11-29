"""T3.17: quien no consiente no tiene imagen ni identificacion. 'Residente 02' (demo) y un residente propio t317-."""
import base64

from odoo.tests.common import tagged

from .test_consentimiento import Base, b64


@tagged("post_install", "-at_install")
class TestSinBiometria(Base):
    def _sin_datos_biometricos(self, partner):
        cr = self.env.cr
        self.assertFalse(self.env["condo.consentimiento"].sudo().search([("partner_id", "=", partner.id)]))
        cr.execute("SELECT count(*) FROM condo_imagen_referencia i JOIN condo_consentimiento c ON c.id=i.consentimiento_id "
                   "WHERE c.partner_id=%s", (partner.id,))
        self.assertEqual(cr.fetchone()[0], 0)
        cr.execute("SELECT count(*) FROM condo_registro_acceso WHERE partner_id=%s OR nombre=%s", (partner.id, partner.name))
        self.assertEqual(cr.fetchone()[0], 0)
        cr.execute("SELECT count(*) FROM ir_attachment WHERE res_model LIKE 'condo.%%' AND res_id IN "
                   "(SELECT id FROM condo_imagen_referencia)")
        self.assertEqual(cr.fetchone()[0], 0)

    def test_residente_02_demo_sin_imagen_ni_identificacion(self):
        p2 = self.env.ref("condo_incidencias.demo_partner_residente2", raise_if_not_found=False)
        self.assertTrue(p2, "falta el contacto demo 'Residente 02'")
        self.assertEqual(p2.name, "Residente 02")
        self.acceso("Residente 02")
        self._sin_datos_biometricos(p2)
        # y 'Residente 01' si tiene consentimiento e imagen sinteticas
        p1 = self.env.ref("condo_incidencias.demo_partner_residente")
        c = self.env["condo.consentimiento"].sudo().search([("partner_id", "=", p1.id), ("vigente", "=", True)])
        self.assertEqual(len(c), 1)
        self.assertGreaterEqual(len(c.sudo().imagen_ids), 1)

    def test_residente_sin_consentimiento_no_acumula_nada(self):
        p = self.env["res.partner"].create({"name": "t317-Residente Sin", "email": "t317-sin@example.test"})
        for _ in range(3):
            a = self.acceso("t317-Residente Sin")
            self.assertEqual((a.nombre, bool(a.partner_id)), ("desconocido", False))
        self._sin_datos_biometricos(p)

    def test_ninguna_incidencia_lleva_identidad(self):
        campos = set(self.env["condo.incidencia"].fields_get())
        for f in ("partner_id", "nombre", "sub_label", "identidad", "residente_id", "imagen_ids"):
            self.assertNotIn(f, campos, f)
        ev = set(self.env["condo.evidencia"].fields_get())
        self.assertFalse({"partner_id", "sub_label", "identidad"} & ev)
        inc, _ = self.crea()
        self.assertFalse([c for c in inc.fields_get() if "sub_label" in c])

    def test_sub_label_en_un_evento_se_rechaza(self):
        from odoo.exceptions import UserError
        with self.assertRaises(UserError):
            self.env["condo.incidencia"].with_user(self.bot).recibir_evento(self.vals(sub_label="Residente 01"))

    def test_sin_modulo_facial(self):
        modelos = self.env["ir.model"].sudo().search([("model", "like", "condo.")]).mapped("model")
        self.assertFalse([m for m in modelos if any(p in m for p in ("facial", "rostro", "face", "biometr"))])
