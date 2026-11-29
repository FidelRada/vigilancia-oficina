"""T3.10 (consentimiento y revocacion) y T3.17 (sin biometria). Datos sinteticos con prefijo t310-/t317-; no dependen de una base limpia."""
import base64
import json
import os
import tempfile
from unittest import mock

from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tests.common import new_test_user, tagged

from .comun import CondoCase, CondoHttpCase

MARCA = b"IMAGEN-REFERENCIA-SINTETICA|"
IMG = MARCA + b"t310|" + b"0" * 32


def b64(b=IMG):
    return base64.b64encode(b).decode()


class Base(CondoCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        P = cls.env["res.partner"]
        cls.p1 = P.create({"name": "t310-Residente Uno", "email": "t310-uno@example.test"})
        cls.p2 = P.create({"name": "t310-Residente Dos", "email": "t310-dos@example.test"})
        cls.admin2 = new_test_user(cls.env, "t310_admin2", groups="base.group_user,condo_incidencias.condo_administrador",
                                   context={"no_reset_password": True})
        cls.c1 = cls.env["condo.consentimiento"].with_user(cls.admin).create({"partner_id": cls.p1.id})

    def acceso(self, sub_label=None, **extra):
        v = {"camara": "cam1", "fecha_hora": "2031-06-02T10:00:00-04:00", "sentido": "entrada"}
        if sub_label is not None:
            v["sub_label"] = sub_label
        v.update(extra)
        r = self.env["condo.registro_acceso"].with_user(self.bot).recibir_acceso(v)
        return self.env["condo.registro_acceso"].sudo().browse(r["id"])

    def alta_img(self, c, nombre="ref1.bin", usuario=None):
        r = c.with_user(usuario or self.admin).agregar_imagen_referencia(nombre, b64())
        return self.env["condo.imagen_referencia"].sudo().browse(r["id"])

    def rechaza(self, fn, desc=""):
        """Ejecuta fn y exige UserError, ValidationError o AccessError (assertRaises de Odoo no admite tuplas)."""
        try:
            with self.env.cr.savepoint():
                fn()
        except (UserError, ValidationError, AccessError):
            return
        self.fail("no se rechazo: %s" % desc)

    def n_img(self, c):
        self.env.cr.execute("SELECT count(*) FROM condo_imagen_referencia WHERE consentimiento_id=%s", (c.id,))
        return self.env.cr.fetchone()[0]


@tagged("post_install", "-at_install")
class TestConsentimiento(Base):
    # ---- permisos
    def test_solo_administrador_crea_edita_revoca(self):
        for u in (self.revisor, self.consulta, self.residente, self.bot, self.sin_rol):
            with self.assertRaises(AccessError, msg=u.login):
                self.env["condo.consentimiento"].with_user(u).create({"partner_id": self.p2.id})
            with self.assertRaises(AccessError, msg=u.login):
                self.c1.with_user(u).action_revocar()
            with self.assertRaises(AccessError, msg=u.login):
                self.c1.with_user(u).write({"vigente": False})
            with self.assertRaises(AccessError, msg=u.login):
                self.c1.with_user(u).agregar_imagen_referencia("x.bin", b64())
        self.assertTrue(self.c1.vigente)
        self.assertEqual(self.n_img(self.c1), 0)

    def test_nadie_borra_un_consentimiento(self):
        for u in (self.admin, self.revisor, self.consulta, self.residente, self.bot):
            with self.assertRaises(AccessError, msg=u.login):
                self.c1.with_user(u).unlink()

    def test_imagen_solo_la_ve_el_administrador_y_sin_binario(self):
        img = self.alta_img(self.c1)
        for u in (self.revisor, self.consulta, self.residente, self.bot, self.sin_rol):
            with self.assertRaises(AccessError, msg=u.login):
                img.with_user(u).read(["nombre"])
        # el administrador lee los metadatos pero NO el binario (grupo tecnico sin usuarios)
        self.assertEqual(img.with_user(self.admin).nombre, "ref1.bin")
        with self.assertRaises(AccessError):
            img.with_user(self.admin).read(["datos"])
        with self.assertRaises(AccessError):
            img.with_user(self.admin).datos
        for u in (self.admin, self.revisor, self.consulta, self.residente, self.bot):
            with self.assertRaises(AccessError, msg=u.login):
                self.env["condo.imagen_referencia"].with_user(u).create({"consentimiento_id": self.c1.id, "nombre": "x"})
            with self.assertRaises(AccessError, msg=u.login):
                img.with_user(u).unlink()
        self.assertFalse(self.env.ref("condo_incidencias.condo_binario").sudo().user_ids)

    def test_imagen_solo_bytes_sinteticos_rotulados(self):
        with self.assertRaises(ValidationError):
            self.c1.with_user(self.admin).agregar_imagen_referencia("real.jpg", base64.b64encode(b"\xff\xd8\xff" + b"\x00" * 50).decode())
        with self.assertRaises(ValidationError):
            self.c1.with_user(self.admin).agregar_imagen_referencia("grande.bin", b64(MARCA + b"\x00" * (70 * 1024)))
        with self.assertRaises(ValidationError):
            self.c1.with_user(self.admin).agregar_imagen_referencia("", b64())
        self.assertEqual(self.n_img(self.c1), 0)

    def test_imagen_exige_consentimiento_vigente(self):
        self.c1.with_user(self.admin).action_revocar()
        with self.assertRaises(UserError):
            self.alta_img(self.c1)
        self.assertEqual(self.n_img(self.c1), 0)

    def test_residente_ve_solo_su_consentimiento(self):
        res_p = self.residente.partner_id
        mio = self.env["condo.consentimiento"].with_user(self.admin).create({"partner_id": res_p.id})
        visibles = self.env["condo.consentimiento"].with_user(self.residente).search([])
        self.assertEqual(visibles, mio)
        self.assertNotIn(self.c1, visibles)
        # la lista de nombres de imagen (y la relacion) no es legible para el residente
        mio.with_user(self.admin).agregar_imagen_referencia("mia.bin", b64())
        for campo in ("imagen_ids", "imagenes_referencia"):
            with self.assertRaises(AccessError, msg=campo):
                mio.with_user(self.residente).read([campo])

    # ---- identidad
    def test_sin_consentimiento_siempre_desconocido(self):
        a = self.acceso("t310-Residente Dos")           # existe como contacto, no consintio
        self.assertEqual((a.nombre, a.partner_id.id), ("desconocido", False))
        a = self.acceso("alguien que no existe")
        self.assertEqual((a.nombre, bool(a.partner_id)), ("desconocido", False))
        for raro in ("", "   ", None, 7, ["t310-Residente Uno"], {"x": 1}, "x" * 5000, "t310-residente uno ", True):
            a = self.acceso(**({"sub_label": raro} if raro is not None else {}))
            self.assertEqual((a.nombre, bool(a.partner_id)), ("desconocido", False), repr(raro))

    def test_con_consentimiento_vigente_se_asigna_el_nombre(self):
        a = self.acceso("t310-Residente Uno")
        self.assertEqual((a.nombre, a.partner_id), ("t310-Residente Uno", self.p1))

    def test_el_conector_no_impone_nombre_ni_partner(self):
        for extra in ({"nombre": "t310-Residente Uno"}, {"partner_id": self.p1.id}, {"identidad": "x"}):
            with self.assertRaises(UserError, msg=str(extra)):
                self.acceso("t310-Residente Dos", **extra)

    def test_nombre_ambiguo_cae_a_desconocido(self):
        otro = self.env["res.partner"].create({"name": "t310-Residente Uno", "email": "t310-otro@example.test"})
        self.env["condo.consentimiento"].with_user(self.admin).create({"partner_id": otro.id})
        a = self.acceso("t310-Residente Uno")
        self.assertEqual((a.nombre, bool(a.partner_id)), ("desconocido", False))

    # ---- revocacion
    def test_revocacion_borra_imagenes_y_anonimiza(self):
        self.alta_img(self.c1, "a.bin")
        self.alta_img(self.c1, "b.bin")
        previo = self.acceso("t310-Residente Uno")
        self.assertEqual(self.n_img(self.c1), 2)
        self.assertEqual(previo.nombre, "t310-Residente Uno")
        self.c1.with_user(self.admin).action_revocar()
        self.assertFalse(self.c1.vigente)
        self.assertEqual(self.n_img(self.c1), 0)
        self.assertEqual(self.c1.usuario_revoca_id, self.admin)
        self.assertTrue(self.c1.fecha_revocacion)
        previo.invalidate_recordset()
        self.assertEqual((previo.nombre, bool(previo.partner_id)), ("desconocido", False))       # D5: tambien los previos
        nuevo = self.acceso("t310-Residente Uno")
        self.assertEqual((nuevo.nombre, bool(nuevo.partner_id)), ("desconocido", False))          # y los nuevos
        # no queda rastro en otras tablas
        cr = self.env.cr
        cr.execute("SELECT count(*) FROM ir_attachment WHERE res_model IN ('condo.imagen_referencia','condo.consentimiento')")
        self.assertEqual(cr.fetchone()[0], 0)
        cr.execute("SELECT count(*) FROM mail_message WHERE model IN ('condo.imagen_referencia','condo.consentimiento')")
        self.assertEqual(cr.fetchone()[0], 0)
        cr.execute("SELECT count(*) FROM condo_registro_acceso WHERE partner_id=%s OR nombre=%s", (self.p1.id, "t310-Residente Uno"))
        self.assertEqual(cr.fetchone()[0], 0)

    def test_revocacion_idempotente_y_no_se_deshace(self):
        self.c1.with_user(self.admin).action_revocar()
        f, u = self.c1.fecha_revocacion, self.c1.usuario_revoca_id
        self.c1.with_user(self.admin2).action_revocar()                        # repetida por otro administrador
        self.assertEqual((self.c1.fecha_revocacion, self.c1.usuario_revoca_id), (f, u))
        self.c1.with_user(self.admin2).write({"vigente": False})
        self.assertEqual((self.c1.fecha_revocacion, self.c1.usuario_revoca_id), (f, u))
        for vals in ({"vigente": True}, {"fecha_revocacion": False}, {"usuario_revoca_id": self.admin2.id},
                     {"partner_id": self.p2.id}, {"fecha": "2000-01-01"}):
            self.rechaza(lambda: self.c1.with_user(self.admin).write(vals), str(vals))
        self.assertFalse(self.c1.vigente)

    def test_revocacion_por_write_directo_tambien_purga(self):
        self.alta_img(self.c1)
        previo = self.acceso("t310-Residente Uno")
        self.c1.with_user(self.admin).write({"vigente": False})
        self.assertEqual(self.n_img(self.c1), 0)
        self.assertTrue(self.c1.fecha_revocacion and self.c1.usuario_revoca_id == self.admin)
        previo.invalidate_recordset()
        self.assertEqual(previo.nombre, "desconocido")

    def test_crear_no_admite_estado_de_revocacion(self):
        for vals in ({"vigente": False}, {"fecha_revocacion": "2031-01-01 00:00:00"}, {"usuario_revoca_id": self.admin.id}):
            self.rechaza(lambda: self.env["condo.consentimiento"].with_user(self.admin).create(dict(vals, partner_id=self.p2.id)), str(vals))

    def test_consentimiento_con_fecha_y_alcance_fijo(self):
        self.assertTrue(self.c1.fecha)
        self.assertEqual(self.c1.alcance, "accesos")
        self.rechaza(lambda: self.c1.with_user(self.admin).write({"alcance": "video"}), "alcance")

    def test_reconsentir_tras_revocar_es_otro_registro(self):
        self.c1.with_user(self.admin).action_revocar()
        c2 = self.env["condo.consentimiento"].with_user(self.admin).create({"partner_id": self.p1.id})
        self.assertTrue(c2.vigente)
        self.assertEqual(self.acceso("t310-Residente Uno").nombre, "t310-Residente Uno")

    # ---- residente y registros ajenos
    def test_residente_no_ve_accesos_ajenos_ni_de_quien_no_consintio(self):
        res_p = self.residente.partner_id
        cons = self.env["condo.consentimiento"].with_user(self.admin).create({"partner_id": res_p.id})
        propio = self.acceso(res_p.name)
        ajeno = self.acceso("t310-Residente Uno")
        anonimo = self.acceso("t310-Residente Dos")
        ve = self.env["condo.registro_acceso"].with_user(self.residente).search([])
        self.assertIn(propio, ve)
        self.assertNotIn(ajeno, ve)
        self.assertNotIn(anonimo, ve)
        cons.with_user(self.admin).action_revocar()
        self.assertFalse(self.env["condo.registro_acceso"].with_user(self.residente).search([]))


@tagged("post_install", "-at_install")
class TestConsentimientoHttp(Base, CondoHttpCase):
    def test_json2_y_web_content(self):
        img = self.alta_img(self.c1)
        for rol in ("revisor", "consulta", "residente", "bot", "sin_rol"):
            for modelo, metodo, cuerpo in (
                    ("condo.consentimiento", "create", {"vals_list": [{"partner_id": self.p2.id}]}),
                    ("condo.consentimiento", "action_revocar", {"ids": [self.c1.id]}),
                    ("condo.consentimiento", "write", {"ids": [self.c1.id], "vals": {"vigente": False}}),
                    ("condo.consentimiento", "agregar_imagen_referencia", {"ids": [self.c1.id], "nombre": "x", "datos": b64()}),
                    ("condo.imagen_referencia", "search_read", {"domain": [], "fields": ["nombre"]}),
                    ("condo.imagen_referencia", "read", {"ids": [img.id], "fields": ["datos"]})):
                cod, txt = self.json2(rol, modelo, metodo, cuerpo)
                self.assertEqual(cod, 403, "%s %s.%s: %s" % (rol, modelo, metodo, txt[:80]))
        self.assertTrue(self.c1.vigente)
        # administrador: no puede leer el binario por JSON-2 ni por /web/content
        cod, txt = self.json2("admin", "condo.imagen_referencia", "read", {"ids": [img.id], "fields": ["datos"]})
        self.assertEqual(cod, 403, txt[:80])
        for perfil in (None, "admin", "revisor", "consulta", "residente", "bot"):
            self.entra(perfil)
            r = self.url_open("/web/content/condo.imagen_referencia/%d/datos" % img.id)
            self.assertNotIn(MARCA, r.content, str(perfil))
            r = self.url_open("/web/image/condo.imagen_referencia/%d/datos" % img.id)
            self.assertNotIn(MARCA, r.content, str(perfil))


@tagged("post_install", "-at_install")
class TestRevocacionRestauracion(Base):
    """S2: restaurar una copia ANTERIOR a la revocacion devolvia consentimiento, imagen de referencia y accesos con nombre. Ahora la revocacion
    queda en un libro externo (solo ids) y reaplicar_revocaciones (solo servidor) la vuelve a aplicar."""

    def copia_anterior(self):
        """Simula la base de una copia hecha ANTES de revocar: consentimiento vigente, imagen y acceso con nombre."""
        self.env.cr.execute("UPDATE condo_consentimiento SET vigente=true, fecha_revocacion=NULL, usuario_revoca_id=NULL WHERE id=%s", (self.c1.id,))
        self.c1.invalidate_recordset()
        self.alta_img(self.c1, "restaurada.bin")
        a = self.acceso("t310-Residente Uno")
        return a

    def reaplica(self, entradas):
        return self.env["condo.consentimiento"].sudo().with_env(self.env(su=True)).reaplicar_revocaciones(entradas)

    def entrada(self, c=None):
        c = c or self.c1
        return {"consentimiento_id": c.id, "partner_id": c.partner_id.id}

    def test_sin_reaplicar_la_copia_devuelve_el_consentimiento(self):      # reproduce el problema
        self.alta_img(self.c1)
        self.c1.with_user(self.admin).action_revocar()
        a = self.copia_anterior()
        self.assertTrue(self.c1.vigente)
        self.assertEqual(self.n_img(self.c1), 1)
        self.assertEqual((a.nombre, a.partner_id), ("t310-Residente Uno", self.p1))

    def test_reaplica_revocacion_tras_restaurar(self):
        self.c1.with_user(self.admin).action_revocar()
        a = self.copia_anterior()
        r = self.reaplica([self.entrada()])
        self.assertEqual((r["revocadas"], r["errores"]), (1, []))
        self.assertFalse(self.c1.vigente)
        self.assertTrue(self.c1.fecha_revocacion)
        self.assertEqual(self.n_img(self.c1), 0)
        a.invalidate_recordset()
        self.assertEqual((a.nombre, bool(a.partner_id)), ("desconocido", False))
        r = self.reaplica([self.entrada()])        # idempotente
        self.assertEqual((r["revocadas"], r["ya_revocadas"]), (0, 1))

    def test_ids_ajenos_se_ignoran_o_son_discordantes(self):
        c2 = self.env["condo.consentimiento"].with_user(self.admin).create({"partner_id": self.p2.id})
        r = self.reaplica([{"consentimiento_id": 99999999, "partner_id": 1},
                           {"consentimiento_id": c2.id, "partner_id": self.p1.id},      # el id existe, pero es de otro contacto
                           {"consentimiento_id": True, "partner_id": 1}, {"nada": 1}, "no es objeto"])
        self.assertEqual((r["revocadas"], r["ignoradas"], r["discordantes"]), (0, [99999999], [c2.id]))
        self.assertEqual(len(r["errores"]), 3)
        self.assertTrue(c2.vigente)
        with self.assertRaises(Exception):
            self.reaplica({"no": "lista"})

    def test_solo_servidor(self):
        for u in (self.bot, self.admin, self.revisor, self.consulta, self.residente, self.sin_rol):
            with self.assertRaises(AccessError, msg=u.login):
                self.env["condo.consentimiento"].with_user(u).reaplicar_revocaciones([self.entrada()])
        self.assertTrue(self.c1.vigente)

    def test_libro_externo_solo_ids_y_no_se_escribe_si_se_revierte(self):
        with tempfile.TemporaryDirectory() as d:
            ruta = os.path.join(d, "libro.jsonl")
            with mock.patch.dict(os.environ, {"CONDO_LIBRO_REVOCACIONES": ruta}):
                self.c1.with_user(self.admin).action_revocar()
                self.assertFalse(os.path.exists(ruta), "antes del commit no se escribe nada")
                self.env.cr.postcommit.run()                  # lo que hace Odoo tras confirmar
                self.env.cr.postcommit.clear()
                self.assertTrue(os.path.exists(ruta))
                self.assertEqual(oct(os.stat(ruta).st_mode & 0o777), "0o600")
                txt = open(ruta).read()
                filas = [json.loads(l) for l in txt.splitlines()]
                self.assertEqual(len(filas), 1)
                self.assertEqual({k for k in filas[0]}, {"v", "bd", "consentimiento_id", "partner_id", "fecha"})
                self.assertEqual((filas[0]["consentimiento_id"], filas[0]["partner_id"]), (self.c1.id, self.p1.id))
                for dato in ("t310", "Residente", "example.test"):
                    self.assertNotIn(dato, txt, "el libro no lleva datos personales")
                self.c1.with_user(self.admin2).action_revocar()      # ya revocada: no agrega
                self.env.cr.postcommit.run()
                self.env.cr.postcommit.clear()
                self.assertEqual(len(open(ruta).read().splitlines()), 1)
                # la reaplicacion NO vuelve a anotar
                self.copia_anterior()
                self.reaplica([self.entrada()])
                self.env.cr.postcommit.run()
                self.env.cr.postcommit.clear()
                self.assertEqual(len(open(ruta).read().splitlines()), 1)

    def test_sin_variable_en_pruebas_no_ensucia_el_libro_real(self):
        with tempfile.TemporaryDirectory() as d:
            ruta = os.path.join(d, "libro.jsonl")
            from ..models.acceso_consentimiento import anota_libro_revocaciones
            self.assertFalse(anota_libro_revocaciones([{"v": 1}], ruta=ruta))      # test_enable y sin variable: no escribe
            self.assertFalse(os.path.exists(ruta))

    def test_fallo_de_escritura_no_deshace_la_revocacion(self):
        from ..models.acceso_consentimiento import anota_libro_revocaciones
        with mock.patch.dict(os.environ, {"CONDO_LIBRO_REVOCACIONES": "/proc/no_se_puede/libro.jsonl"}):
            self.assertFalse(anota_libro_revocaciones([{"v": 1}]))
        self.c1.with_user(self.admin).action_revocar()
        self.assertFalse(self.c1.vigente)


@tagged("post_install", "-at_install")
class TestReaplicarRevocacionesJson2(CondoHttpCase):
    def test_json2_denegado_a_todos(self):
        c = self.env["condo.consentimiento"].create({"partner_id": self.env["res.partner"].create({"name": "t310s2-x"}).id})
        for perfil in ("bot", "admin", "revisor", "consulta", "residente", "sin_rol", None):
            cod, txt = self.json2(perfil, "condo.consentimiento", "reaplicar_revocaciones",
                                  {"entradas": [{"consentimiento_id": c.id, "partner_id": c.partner_id.id}]})
            self.assertIn(cod, (401, 403), "%s: %s %s" % (perfil, cod, txt[:200]))
        self.assertTrue(c.vigente)
