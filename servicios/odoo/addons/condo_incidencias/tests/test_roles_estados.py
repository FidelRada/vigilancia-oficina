from odoo.exceptions import AccessError, ValidationError
from odoo.tests.common import tagged
from odoo.tools import mute_logger

from .comun import CondoCase

MODELOS = ["condo.zona", "condo.regla", "condo.incidencia", "condo.evidencia", "condo.registro_acceso", "condo.consentimiento",
           "condo.vivienda", "condo.bitacora_consulta", "condo.orden_borrado", "condo.alerta", "condo.incidencia.transicion"]
# matriz esperada (leer, escribir, crear, borrar) por modelo y rol; lo no listado = sin acceso
ESPERADA = {
    "admin": {"condo.zona": "rwcd", "condo.regla": "rwcd", "condo.vivienda": "rwcd", "condo.incidencia": "r", "condo.evidencia": "r",
              "condo.consentimiento": "rwc", "condo.bitacora_consulta": "r", "condo.orden_borrado": "r", "condo.alerta": "rwd",
              "condo.incidencia.transicion": "r"},
    "revisor": {"condo.zona": "r", "condo.regla": "r", "condo.vivienda": "r", "condo.incidencia": "rw", "condo.evidencia": "r",
                "condo.incidencia.transicion": "r"},
    "consulta": {"condo.incidencia": "r", "condo.evidencia": "r", "condo.registro_acceso": "r", "condo.bitacora_consulta": "r",
                 "condo.incidencia.transicion": "r"},
    "residente": {"condo.registro_acceso": "r", "condo.consentimiento": "r"},
    "bot": {},
}


@tagged("post_install", "-at_install")
class TestRolesYEstados(CondoCase):
    def test_cuatro_grupos(self):  # PT-RF-25
        for g in ("condo_administrador", "condo_revisor", "condo_consulta", "condo_residente"):
            self.assertTrue(self.env.ref("condo_incidencias.%s" % g))

    def test_matriz_acl_por_modelo(self):  # PT-RNF-35: una celda = modelo x operacion x rol
        usuarios = {"admin": self.admin, "revisor": self.revisor, "consulta": self.consulta, "residente": self.residente, "bot": self.bot}
        letra = {"read": "r", "write": "w", "create": "c", "unlink": "d"}
        for rol, u in usuarios.items():
            for m in MODELOS:
                for op, l in letra.items():
                    esperado = l in ESPERADA[rol].get(m, "")
                    real = self.env[m].with_user(u).check_access_rights(op, raise_exception=False)
                    self.assertEqual(bool(real), esperado, "%s %s %s: esperado %s" % (rol, m, op, esperado))

    def test_bot_es_portal_y_sin_grupos_condo(self):
        self.assertTrue(self.bot.share)
        self.assertFalse(self.bot.group_ids.filtered(lambda g: g.get_external_id().get(g.id, "").startswith("condo_incidencias.")))

    def test_binario_protegido_por_grupo(self):  # H7
        inc, _ = self.crea(foto=self.foto_b64())
        ev = inc.evidencia_ids
        self.assertEqual(len(ev), 1)
        for u in (self.revisor, self.consulta, self.admin, self.residente):
            with self.assertRaises(AccessError):
                ev.with_user(u).datos
        # T3.1: ya no existe foto_vista (ruta alterna abierta); el revisor solo ve el ENLACE al controlador con bitacora, el admin tecnico ni eso (Anexo B)
        self.assertNotIn("foto_vista", inc._fields)
        self.assertEqual(inc.with_user(self.revisor).foto_url, "/condo/evidencia/%d/foto" % ev.id)
        with self.assertRaises(AccessError):
            inc.with_user(self.admin).foto_url

    def test_clip_url_solo_para_revision(self):
        """El formulario muestra «Ver clip» con el enlace al controlador; el admin tecnico no lo ve y al descartar desaparece."""
        inc, _ = self.crea(tiene_clip=True)
        self.assertEqual(inc.with_user(self.revisor).clip_url, "/condo/evidencia/%d/clip" % inc.id)
        with self.assertRaises(AccessError):
            inc.with_user(self.admin).clip_url
        sin, _ = self.crea()
        self.assertFalse(sin.with_user(self.revisor).clip_url)
        inc.with_user(self.revisor).action_descartar()
        inc.invalidate_recordset(["clip_url"])
        self.assertFalse(inc.with_user(self.revisor).clip_url)

    def test_ciclo_confirmar_registra_transiciones(self):  # PT-RF-11
        inc, _ = self.crea()
        i = inc.with_user(self.revisor)
        i.action_abrir()
        self.assertEqual(inc.estado, "en_revision")
        with self.assertRaises(ValidationError):     # sin vivienda no se confirma
            i.action_confirmar()
        inc.vivienda_id = self.vivienda
        i.action_confirmar()
        self.assertEqual(inc.estado, "confirmada")
        self.assertEqual([(t.de, t.a) for t in inc.transicion_ids], [("nueva", "en_revision"), ("en_revision", "confirmada")])
        self.assertTrue(self.vivienda.message_ids.filtered(lambda m: "confirm" in (m.body or "")))   # aviso a la vivienda
        self.assertIn("Pendiente de seguimiento", inc.seguimiento)

    def test_descartar(self):
        inc, _ = self.crea()
        inc.with_user(self.revisor).action_descartar()
        self.assertEqual(inc.estado, "descartada")

    def test_sin_rol_revisor_no_decide(self):  # PT-RF-11 / PT-RNF-13
        inc, _ = self.crea()
        for u in (self.sin_rol, self.admin, self.consulta):
            with self.assertRaises(AccessError):
                inc.with_user(u).write({"estado": "confirmada"})
            with self.assertRaises(AccessError):
                inc.with_user(u).action_descartar()
        self.assertEqual(inc.estado, "nueva")

    def test_bot_y_cron_no_llegan_a_confirmada(self):  # PT-RF-12 / PT-RNF-13
        inc, _ = self.crea()
        inc.vivienda_id = self.vivienda
        with self.assertRaises(AccessError):
            inc.with_user(self.bot).write({"estado": "confirmada"})      # sin ACL: 403
        with self.assertRaises(AccessError):
            inc.with_user(self.bot).sudo().write({"estado": "confirmada"})   # ni con sudo: el usuario sigue siendo el bot
        with self.assertRaises(AccessError):
            inc.sudo().write({"estado": "confirmada"})  # el cron escala/archiva, no confirma
        self.env["ir.config_parameter"].sudo().set_param("condo.plazo1_horas", "0")
        inc.fecha_vencimiento = "2000-01-01"
        self.env["condo.incidencia"]._cron_escalar_y_archivar()
        self.assertNotEqual(inc.estado, "confirmada")
        with self.assertRaises(AccessError):
            inc.with_user(self.revisor).write({"estado": "archivada_sin_revisar"})   # el revisor tampoco archiva a mano

    def test_consulta_solo_confirmadas_y_no_archivadas(self):  # Anexo B / A4
        a, _ = self.crea(foto=self.foto_b64())
        b, _ = self.crea(foto=self.foto_b64())
        c = self.env["condo.incidencia"]
        self.assertFalse(c.with_user(self.consulta).search([("id", "in", (a | b).ids)]))
        b.vivienda_id = self.vivienda
        b.with_user(self.revisor).action_confirmar()
        vistas = c.with_user(self.consulta).search([("id", "in", (a | b).ids)])
        self.assertEqual(vistas, b)
        self.assertTrue(vistas.foto_url)
        # archivada: ni consulta ni metadato; revisor y admin si
        a.sudo().write({"estado": "escalada"})
        a.sudo().write({"estado": "archivada_sin_revisar"})
        self.assertFalse(c.with_user(self.consulta).search([("id", "=", a.id)]))
        self.assertEqual(c.with_user(self.revisor).search([("id", "=", a.id)]), a)
        self.assertEqual(c.with_user(self.admin).search([("id", "=", a.id)]), a)

    def test_residente_no_ve_incidencias_ni_evidencia(self):
        inc, _ = self.crea()
        with self.assertRaises(AccessError):
            inc.with_user(self.residente).read(["name"])
