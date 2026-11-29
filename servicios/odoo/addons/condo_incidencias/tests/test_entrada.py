import base64

from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tests.common import tagged

from .comun import CondoCase


@tagged("post_install", "-at_install")
class TestEntrada(CondoCase):
    def test_crea_enriquece_cierra_sin_duplicar(self):  # PT-RF-16, PT-RF-21
        inc, v = self.crea()
        n = self.env["condo.incidencia"].search_count([])
        r = self.env["condo.incidencia"].with_user(self.bot).recibir_evento(dict(v, actualizar=True))     # reenvio
        self.assertFalse(r["creada"])
        self.assertEqual(self.env["condo.incidencia"].search_count([]), n)
        self.env["condo.incidencia"].with_user(self.bot).recibir_evento(
            {"frigate_id": v["frigate_id"], "regla": v["regla"], "camara": "cam1", "puntaje_max": 0.9, "actualizar": True})
        self.assertAlmostEqual(inc.puntaje_max, 0.9)
        self.env["condo.incidencia"].with_user(self.bot).recibir_evento(
            {"frigate_id": v["frigate_id"], "regla": v["regla"], "camara": "cam1", "puntaje_max": 0.5,
             "fin": "2031-03-02T23:00:30-04:00", "actualizar": True})
        self.assertAlmostEqual(inc.puntaje_max, 0.9)        # el maximo no baja
        self.assertEqual(str(inc.fin), "2031-03-03 03:00:30")   # -04:00 -> UTC
        self.assertEqual(inc.estado, "nueva")
        self.assertEqual(self.env["condo.incidencia"].search_count([]), n)

    def test_una_incidencia_por_regla(self):
        a, v = self.crea()
        r = self.env["condo.incidencia"].with_user(self.bot).recibir_evento(dict(v, regla="N2_MASCOTAS"))
        self.assertTrue(r["creada"])
        self.assertNotEqual(r["id"], a.id)

    def test_marcas_t4_t5(self):
        _, v = self.crea()
        r = self.env["condo.incidencia"].with_user(self.bot).recibir_evento(self.vals())
        self.assertTrue(r["t4"] > 1e9 and r["t5"] >= r["t4"])

    def test_entrada_rechaza_campos_ajenos_y_estado(self):
        with self.assertRaises(UserError):
            self.env["condo.incidencia"].with_user(self.bot).recibir_evento(dict(self.vals(), estado="confirmada"))
        with self.assertRaises(UserError):
            self.env["condo.incidencia"].with_user(self.bot).recibir_evento(dict(self.vals(), regla="NO_EXISTE"))
        with self.assertRaises(ValidationError):
            self.env["condo.incidencia"].with_user(self.bot).recibir_evento({"regla": "N1_FUERA_HORARIO"})

    def test_solo_servicio_o_admin_usan_el_metodo(self):
        for u in (self.revisor, self.consulta, self.sin_rol, self.residente):
            with self.assertRaises(AccessError):
                self.env["condo.incidencia"].with_user(u).recibir_evento(self.vals())
        self.env["condo.incidencia"].with_user(self.admin).recibir_evento(self.vals())

    def test_foto_bajo_limite_y_sobre_limite(self):  # PT-RF-24 / H12
        self.env["ir.config_parameter"].sudo().set_param("condo.foto_max_mb", "1")
        ok, _ = self.crea(foto=self.foto_b64())
        self.assertFalse(ok.sin_foto)
        self.assertEqual(ok.evidencia_ids.tamano, len(base64.b64decode(self.foto_b64())))
        grande, _ = self.crea(foto=self.foto_b64(2 * 1024 * 1024))
        self.assertTrue(grande.sin_foto)
        self.assertIn("excede_limite", grande.motivo_sin_foto)
        self.assertFalse(grande.evidencia_ids)
        self.assertTrue(grande.message_ids.filtered(lambda m: "excede" in (m.body or "")))   # aviso
        self.env["ir.config_parameter"].sudo().set_param("condo.foto_max_mb", "5")

    def test_foto_posterior_y_base64_invalido(self):
        inc, v = self.crea(tiene_foto=False)
        self.assertTrue(inc.sin_foto)
        self.env["condo.incidencia"].with_user(self.bot).recibir_evento(
            {"frigate_id": v["frigate_id"], "regla": v["regla"], "camara": "cam1", "foto": self.foto_b64(), "actualizar": True})
        self.assertFalse(inc.sin_foto)
        with self.assertRaises(ValidationError):
            self.env["condo.incidencia"].with_user(self.bot).recibir_evento(dict(self.vals(), foto="@@no-es-base64@@"))

    def test_sin_clip_en_odoo_antes_de_confirmar(self):  # A5 / RF-24
        inc, _ = self.crea(tiene_clip=True, foto=self.foto_b64())
        self.assertTrue(inc.tiene_clip)
        self.assertFalse(inc.evidencia_ids.filtered(lambda e: e.tipo == "clip"))

    def test_bot_403_fuera_de_su_permiso(self):  # PT-RF-16 (ORM); la prueba por JSON-2 esta en pruebas/e2e
        Bot = lambda m: self.env[m].with_user(self.bot)
        inc, _ = self.crea()
        for m in ("res.users", "condo.consentimiento", "condo.bitacora_consulta", "condo.incidencia", "condo.evidencia",
                  "condo.orden_borrado"):
            with self.assertRaises(AccessError, msg=m):
                Bot(m).search([], limit=1).read()
        with self.assertRaises(AccessError):
            Bot("condo.incidencia").browse(inc.id).unlink()
        with self.assertRaises(AccessError):
            Bot("condo.incidencia").browse(inc.id).write({"estado": "confirmada"})

    def test_aviso_bandeja_interna_sin_correo(self):  # PT-RF-10, PT-RF-41, PT-RNF-03
        self.assertFalse(self.env["ir.mail_server"].sudo().search([]), "no debe haber servidor de correo saliente")
        antes = self.env["mail.mail"].sudo().search_count([])
        inc, _ = self.crea(foto=self.foto_b64())
        act = self.env["mail.activity"].search([("res_model", "=", "condo.incidencia"), ("res_id", "=", inc.id)])
        self.assertIn(self.revisor, act.user_id)
        self.assertNotIn(self.suplente, act.user_id)      # el suplente solo recibe la escalada
        nota = act.filtered(lambda a: a.user_id == self.revisor).note
        for dato in ("Lugar:", "piscina", "Fecha:", "2031-03-02", "Hora:", "23:00:06", "Foto:", "disponible"):
            self.assertIn(dato, nota + act[0].summary)
        self.assertEqual(self.env["mail.mail"].sudo().search_count([]), antes, "no se genero correo saliente")

    def test_acceso_metodo_unico(self):
        r = self.env["condo.registro_acceso"].with_user(self.bot).recibir_acceso(
            {"camara": "cam1", "fecha_hora": "2031-03-02T10:00:00-04:00", "sentido": "entrada", "desconocido": True})
        self.assertTrue(r["creada"])
        self.assertEqual(self.env["condo.registro_acceso"].browse(r["id"]).nombre, "desconocido")
        with self.assertRaises(UserError):
            self.env["condo.registro_acceso"].with_user(self.bot).recibir_acceso({"camara": "c", "placa": "ABC123"})
