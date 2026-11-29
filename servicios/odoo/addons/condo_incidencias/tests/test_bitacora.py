"""T3.1 (PT-RF-27, PT-PRI-05, PT-RNF-37): el controlador /condo/evidencia/<id>/foto escribe la bitacora ANTES de servir, tambien al
denegar, y falla cerrado. Una fila es una peticion (no una 'apertura humana')."""
import base64
from unittest import mock

from odoo.tests.common import tagged

from .comun import CondoHttpCase

MARCA = b"FOTO-SINTETICA-T31-MARCA"
FOTO = b"\xff\xd8\xff\xe0" + MARCA + b"\x00" * 100 + b"\xff\xd9"
PNG = b"\x89PNG\r\n\x1a\n" + MARCA + b"\x00" * 50


@tagged("post_install", "-at_install")
class TestBitacoraFoto(CondoHttpCase):
    def setUp(self):
        super().setUp()
        self.inc_a, _ = self.crea(foto=base64.b64encode(FOTO).decode())     # nueva
        self.inc_b, _ = self.crea(foto=base64.b64encode(PNG).decode())      # se confirma
        self.inc_b.vivienda_id = self.vivienda
        self.inc_b.with_user(self.revisor).action_confirmar()
        self.ev_a, self.ev_b = self.inc_a.evidencia_ids, self.inc_b.evidencia_ids
        self.B = self.env["condo.bitacora_consulta"].sudo()

    def filas(self, usuario=None, recurso=None):
        dom = []
        if usuario:
            dom.append(("usuario_id", "=", usuario.id))
        if recurso:
            dom.append(("recurso_id", "=", recurso.id))
        return self.B.search(dom, order="id")

    def abre(self, perfil, ev):
        self.entra(perfil)
        return self.url_open("/condo/evidencia/%d/foto" % ev.id, allow_redirects=False)

    def test_revisor_abre_y_queda_fila_con_los_cuatro_datos(self):
        n = len(self.filas(self.revisor))
        r = self.abre("revisor", self.ev_a)
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.content, FOTO)
        self.assertEqual(r.headers["Content-Type"], "image/jpeg")
        self.assertEqual(r.headers["Cache-Control"], "no-store")
        self.assertEqual(r.headers["X-Content-Type-Options"], "nosniff")
        f = self.filas(self.revisor)
        self.assertEqual(len(f), n + 1)
        f = f[-1]
        self.assertEqual((f.usuario_id, f.recurso_modelo, f.recurso_id, f.tipo, f.resultado), (self.revisor, "condo.evidencia", self.ev_a.id, "foto", "permitido"))
        self.assertTrue(f.fecha)          # fecha y hora
        self.assertEqual(f.ruta, "/condo/evidencia/%d/foto" % self.ev_a.id)

    def test_png_por_firma(self):
        r = self.abre("revisor", self.ev_b)
        self.assertEqual((r.status_code, r.headers["Content-Type"], r.content), (200, "image/png", PNG))

    def test_consulta_solo_confirmadas_y_fila_en_ambos_casos(self):
        r = self.abre("consulta", self.ev_a)         # nueva: denegado, con fila
        self.assertEqual(r.status_code, 403)
        self.assertNotIn(MARCA, r.content)
        fa = self.filas(self.consulta, self.ev_a)
        self.assertEqual([x.resultado for x in fa], ["denegado"])
        r = self.abre("consulta", self.ev_b)         # confirmada: permitido
        self.assertEqual((r.status_code, r.content), (200, PNG))
        self.assertEqual([x.resultado for x in self.filas(self.consulta, self.ev_b)], ["permitido"])

    def test_residente_admin_y_sin_rol_denegados_con_fila(self):
        for perfil in ("residente", "admin", "sin_rol"):
            u = self.perfiles[perfil]
            for ev in (self.ev_a, self.ev_b):
                r = self.abre(perfil, ev)
                self.assertEqual(r.status_code, 403, "%s %s" % (perfil, ev.id))
                self.assertNotIn(MARCA, r.content)
                self.assertEqual([x.resultado for x in self.filas(u, ev)][-1], "denegado", perfil)
            self.assertFalse(self.filas(u).filtered(lambda x: x.resultado == "permitido"), perfil)

    def test_id_inexistente_denegado_con_fila_y_sin_distinguirlo(self):
        r = self.abre("revisor", self.env["condo.evidencia"].browse(99999999))
        self.assertEqual(r.status_code, 403)       # mismo codigo que una denegacion: no enumera ids
        self.assertEqual(self.B.search([("recurso_id", "=", 99999999)]).mapped("resultado"), ["denegado"])

    def test_evidencia_de_tipo_clip_no_sale_por_el_controlador_de_foto(self):
        clip = self.env["condo.evidencia"].sudo().create({"incidencia_id": self.inc_b.id, "tipo": "clip", "datos": base64.b64encode(FOTO)})
        r = self.abre("revisor", clip)
        self.assertEqual(r.status_code, 403)
        self.assertEqual(self.filas(self.revisor, clip).mapped("resultado"), ["denegado"])

    def test_contenido_no_imagen_no_se_sirve(self):
        self.ev_a.sudo().datos = base64.b64encode(b"<html><script>alert(1)</script></html>")
        r = self.abre("revisor", self.ev_a)
        self.assertEqual(r.status_code, 403)
        self.assertNotIn(b"script", r.content)
        self.assertEqual(self.filas(self.revisor, self.ev_a).mapped("resultado"), ["denegado"])

    def test_anonimo_no_recibe_nada(self):
        r = self.abre(None, self.ev_a)
        self.assertNotEqual(r.status_code, 200)
        self.assertNotIn(MARCA, r.content)

    def metodo(self, metodo, ev_id, **kw):
        return self.opener.request(metodo, self.base_url() + "/condo/evidencia/%s/foto" % ev_id, allow_redirects=False, timeout=30, **kw)

    def test_otros_metodos_405_con_fila_y_sin_foto(self):       # H2: solo GET sirve; los demas 405 y dejan fila 'denegado'
        for perfil in ("revisor", "consulta"):
            self.entra(perfil)
            u = self.perfiles[perfil]
            ev = self.ev_a if perfil == "revisor" else self.ev_b
            for m in ("OPTIONS", "HEAD", "POST", "PUT", "DELETE", "PATCH"):
                n = len(self.filas(u, ev))
                r = self.metodo(m, ev.id, data={"x": "1"} if m in ("POST", "PUT", "PATCH") else None)
                self.assertEqual(r.status_code, 405, "%s %s" % (perfil, m))
                self.assertNotIn(MARCA, r.content)
                self.assertEqual(r.headers.get("Content-Type", "").startswith("image/"), False, m)
                f = self.filas(u, ev)
                self.assertEqual(len(f), n + 1, "%s %s sin fila" % (perfil, m))
                self.assertEqual(f[-1].resultado, "denegado")

    def test_id_desbordado_403_con_fila(self):                  # H1: 99999999999999999999 no debe dar 503
        for perfil in ("revisor", "consulta", "residente", "admin"):
            self.entra(perfil)
            u = self.perfiles[perfil]
            n = len(self.filas(u))
            r = self.metodo("GET", "99999999999999999999")
            self.assertEqual(r.status_code, 403, perfil)
            f = self.filas(u)
            self.assertEqual(len(f), n + 1, perfil)
            self.assertEqual((f[-1].resultado, f[-1].recurso_id), ("denegado", 0))

    def test_falla_cerrado_si_la_bitacora_no_se_puede_escribir(self):    # R2
        self.entra("revisor")
        modelo = type(self.env["condo.bitacora_consulta"])
        with mock.patch.object(modelo, "registrar", side_effect=RuntimeError("bitacora caida")):
            r = self.url_open("/condo/evidencia/%d/foto" % self.ev_a.id, allow_redirects=False)
        self.assertEqual(r.status_code, 503)
        self.assertNotIn(MARCA, r.content)
        self.assertNotIn(FOTO, r.content)

    def test_cada_peticion_es_una_fila(self):
        n = len(self.filas(self.revisor, self.ev_a))
        self.abre("revisor", self.ev_a)
        self.abre("revisor", self.ev_a)
        self.assertEqual(len(self.filas(self.revisor, self.ev_a)), n + 2)

    def test_la_bitacora_no_se_edita_ni_se_borra_ni_se_falsifica(self):
        self.abre("revisor", self.ev_a)
        f = self.filas(self.revisor)[-1]
        from odoo.exceptions import AccessError
        for u in (self.admin, self.consulta, self.revisor, self.bot):
            with self.assertRaises(AccessError):
                f.with_user(u).write({"resultado": "denegado"})
            with self.assertRaises(AccessError):
                f.with_user(u).unlink()
            with self.assertRaises(AccessError):
                self.env["condo.bitacora_consulta"].with_user(u).create({"usuario_id": u.id, "tipo": "foto", "resultado": "permitido"})
        # registrar es @api.private: no se puede llamar por JSON-2 (lo prueba test_rutas_alternas.test_32)

    def test_grupo_binario_sin_usuarios_y_sin_adjuntos(self):
        g = self.env.ref("condo_incidencias.condo_binario").sudo()
        self.assertFalse(g.with_context(active_test=False).user_ids)
        self.assertEqual(self.env["ir.attachment"].sudo().with_context(active_test=False).search_count([("res_model", "=", "condo.evidencia")]), 0)

    def test_foto_url_no_lee_el_binario(self):
        with mock.patch.object(type(self.env["condo.evidencia"]), "read", side_effect=AssertionError("no debe leer")) as m:
            self.inc_a.invalidate_recordset(["foto_url"])
            self.assertEqual(self.inc_a.with_user(self.revisor).foto_url, "/condo/evidencia/%d/foto" % self.ev_a.id)
