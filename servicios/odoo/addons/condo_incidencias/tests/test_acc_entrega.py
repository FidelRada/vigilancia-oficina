"""T4.3: `recibir_acceso` del conector: un cruce = un registro, idempotencia propia, «desconocido», ninguna incidencia."""
from odoo import fields
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tests.common import tagged

from .comun import CondoCase, iso


@tagged("post_install", "-at_install")
class TestEntregaAcceso(CondoCase):
    """T4.3: `recibir_acceso` del conector."""

    def setUp(self):
        super().setUp()
        self.Acc = self.env["condo.registro_acceso"]
        self.Inc = self.env["condo.incidencia"]
        self.ahora = fields.Datetime.now()

    def manda(self, **kw):
        v = {"camara": "t4-cam", "fecha_hora": iso(self.ahora), "sentido": "entrada", "desconocido": True,
             "clave_idempotencia": "acceso|t4-cam|a|b|acceso_exterior>acceso_interior"}
        v.update(kw)
        return self.Acc.with_user(self.bot).recibir_acceso(v)

    def test_un_cruce_un_registro_y_ninguna_incidencia(self):
        antes_i = self.Inc.sudo().with_context(active_test=False).search_count([])
        r = self.manda()
        self.assertTrue(r["creada"])
        rec = self.Acc.sudo().browse(r["id"])
        self.assertEqual((rec.sentido, rec.camara, rec.nombre, bool(rec.partner_id)), ("entrada", "t4-cam", "desconocido", False))
        self.assertEqual(self.Inc.sudo().with_context(active_test=False).search_count([]), antes_i)

    def test_idempotencia_propia_el_reenvio_no_duplica(self):
        r1, r2, r3 = self.manda(), self.manda(), self.manda()
        self.assertEqual((r1["creada"], r2["creada"], r3["creada"]), (True, False, False))
        self.assertEqual(r1["id"], r2["id"])
        self.assertEqual(self.Acc.sudo().search_count([("clave_idempotencia", "=", "acceso|t4-cam|a|b|acceso_exterior>acceso_interior")]), 1)

    def test_claves_distintas_dos_registros(self):
        a, b = self.manda(), self.manda(clave_idempotencia="acceso|t4-cam|c|d|acceso_interior>acceso_exterior", sentido="salida")
        self.assertNotEqual(a["id"], b["id"])

    def test_la_clave_invalida_se_rechaza(self):
        for mala in ("", "x" * 201, 5, "a\x00b", "a\nb"):
            with self.assertRaises(UserError):
                self.manda(clave_idempotencia=mala)

    def test_desconocido_ignora_sub_label_y_sin_el_campo_se_usa_la_compuerta(self):
        """Operacion normal: `desconocido: true` y sin sub_label. Aun si llegara un sub_label con desconocido, no se atribuye."""
        p = self.env["res.partner"].create({"name": "Residente Sintetico T4"})
        self.env["condo.consentimiento"].sudo().create({"partner_id": p.id})
        r = self.manda(sub_label="Residente Sintetico T4", clave_idempotencia="acceso|t4|1")
        self.assertEqual(self.Acc.sudo().browse(r["id"]).nombre, "desconocido")
        r = self.manda(sub_label="Residente Sintetico T4", desconocido=False, clave_idempotencia="acceso|t4|2")   # solo perfil core
        rec = self.Acc.sudo().browse(r["id"])
        self.assertEqual((rec.nombre, rec.partner_id), ("Residente Sintetico T4", p))
        with self.assertRaises(ValidationError):
            self.manda(desconocido="si", clave_idempotencia="acceso|t4|3")

    def test_sin_consentimiento_el_sub_label_no_atribuye(self):
        r = self.manda(sub_label="Nadie Sintetico", desconocido=False, clave_idempotencia="acceso|t4|4")
        self.assertEqual(self.Acc.sudo().browse(r["id"]).nombre, "desconocido")

    def test_solo_el_usuario_de_servicio(self):
        # El Administrador tecnico SI puede llamarlo: limite ya declarado en LIMITES.md («el Administrador fabrica accesos»); no se afirma lo contrario.
        for u in (self.revisor, self.consulta, self.residente, self.sin_rol):
            with self.assertRaises(AccessError, msg=u.login):
                self.Acc.with_user(u).recibir_acceso({"camara": "t4-cam", "fecha_hora": iso(self.ahora), "sentido": "entrada"})

    def test_r3_la_clave_de_idempotencia_no_la_lee_nadie_salvo_por_sudo(self):
        """R-3 (revision de la Fase 4): la clave enlaza con ids de Frigate; Consulta y el Residente leen el registro pero no ese campo."""
        r = self.manda(clave_idempotencia="acceso|t4-r3|a|b|acceso_exterior>acceso_interior|1")
        for u in (self.consulta, self.residente):
            with self.assertRaises(AccessError, msg=u.login):
                self.Acc.with_user(u).browse(r["id"]).clave_idempotencia
            with self.assertRaises(AccessError, msg=u.login):
                self.Acc.with_user(u).search_read([("id", "=", r["id"])], ["clave_idempotencia"])
        # el resto del registro sigue legible para Consulta (los conteos y la lista no cambian)
        self.assertEqual(self.Acc.with_user(self.consulta).browse(r["id"]).sentido, "entrada")
        # y el reenvio sigue siendo idempotente (la busqueda por clave la hace el servicio con sudo)
        self.assertFalse(self.manda(clave_idempotencia="acceso|t4-r3|a|b|acceso_exterior>acceso_interior|1")["creada"])
