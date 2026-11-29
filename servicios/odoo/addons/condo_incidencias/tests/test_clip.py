"""T3.3 (PT-PRI-06, PT-RF-27, PT-RF-30): el controlador /condo/evidencia/<id>/clip (id = de la INCIDENCIA: antes de confirmar no existe
una evidencia de clip) transmite el clip que le entrega el conector, con bitacora ANTES de servir (tambien al denegar) y sin guardarlo.
El `frigate_id` sale del registro, nunca de la URL (SSRF). El conector se sustituye por un doble: aqui se prueba Odoo; el conector real
(token, lista blanca) lo prueban sus unitarias y el e2e t33."""
import base64
from unittest import mock

from odoo.tests.common import tagged

from .comun import CondoHttpCase

MARCA = b"CLIP-SINTETICO-SIMULADOR-T33"
CLIP = b"\x00\x00\x00\x18ftypmp42" + MARCA + b"\x00" * 200
PUNTO = "odoo.addons.condo_incidencias.controllers.clip.pide_al_conector"
TOKEN = "odoo.addons.condo_incidencias.controllers.clip.lee_token"


@tagged("post_install", "-at_install")
class TestClipControlador(CondoHttpCase):
    def setUp(self):
        super().setUp()
        self.inc_a, _ = self.crea(tiene_clip=True)      # nueva
        self.inc_b, _ = self.crea(tiene_clip=True)      # se confirma
        self.inc_b.vivienda_id = self.vivienda
        self.inc_b.with_user(self.revisor).action_confirmar()
        self.B = self.env["condo.bitacora_consulta"].sudo()
        self.llamadas = []

        def falso(frigate_id, **kw):
            self.llamadas.append(frigate_id)
            return 200, CLIP
        self.p1 = mock.patch(PUNTO, side_effect=falso)
        self.p2 = mock.patch(TOKEN, return_value="token-de-prueba")
        self.mock = self.p1.start()
        self.p2.start()
        self.addCleanup(self.p1.stop)
        self.addCleanup(self.p2.stop)

    def filas(self, usuario=None, inc=None):
        dom = [("tipo", "=", "clip")]
        if usuario:
            dom.append(("usuario_id", "=", usuario.id))
        if inc:
            dom.append(("recurso_id", "=", inc.id))
        return self.B.search(dom, order="id")

    def abre(self, perfil, inc, metodo="GET", ruta=None):
        self.entra(perfil)
        url = ruta or "/condo/evidencia/%d/clip" % inc.id
        return self.url_open(url, allow_redirects=False) if metodo == "GET" else self.url_open(url, data={}, allow_redirects=False)

    def test_revisor_ve_el_clip_antes_de_confirmar_con_bytes_exactos_y_bitacora(self):
        r = self.abre("revisor", self.inc_a)
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.content, CLIP)
        self.assertEqual(r.headers["Content-Type"], "video/mp4")
        self.assertEqual(r.headers["Cache-Control"], "no-store")
        self.assertEqual(r.headers["X-Content-Type-Options"], "nosniff")
        f = self.filas(self.revisor, self.inc_a)
        self.assertEqual(len(f), 1)
        self.assertEqual((f.usuario_id, f.recurso_modelo, f.recurso_id, f.tipo, f.resultado),
                         (self.revisor, "condo.incidencia", self.inc_a.id, "clip", "permitido"))
        self.assertTrue(f.fecha)
        self.assertEqual(f.ruta, "/condo/evidencia/%d/clip" % self.inc_a.id)
        self.assertEqual(self.llamadas, [self.inc_a.frigate_id])    # el id sale del registro

    def test_odoo_no_guarda_el_clip(self):
        self.abre("revisor", self.inc_a)
        self.assertFalse(self.env["condo.evidencia"].sudo().search([("tipo", "=", "clip"), ("incidencia_id", "in", (self.inc_a | self.inc_b).ids)]))
        self.assertFalse(self.env["ir.attachment"].sudo().search([("res_model", "=", "condo.evidencia")]))
        self.env.cr.execute("SELECT count(*) FROM condo_evidencia WHERE datos IS NOT NULL AND encode(datos,'escape') LIKE '%%CLIP-SINTETICO%%'")
        self.assertEqual(self.env.cr.fetchone()[0], 0)

    def test_consulta_solo_confirmadas_y_fila_en_ambos_casos(self):
        r = self.abre("consulta", self.inc_a)
        self.assertEqual(r.status_code, 403)
        self.assertNotIn(MARCA, r.content)
        self.assertEqual([x.resultado for x in self.filas(self.consulta, self.inc_a)], ["denegado"])
        self.assertEqual(self.llamadas, [])                # ni siquiera se pregunta al conector
        r = self.abre("consulta", self.inc_b)
        self.assertEqual((r.status_code, r.content), (200, CLIP))
        self.assertEqual([x.resultado for x in self.filas(self.consulta, self.inc_b)], ["permitido"])

    def test_residente_admin_sin_rol_y_bot_denegados_con_fila_y_sin_llamar_al_conector(self):
        for perfil in ("residente", "admin", "sin_rol", "bot"):
            u = self.perfiles[perfil]
            for inc in (self.inc_a, self.inc_b):
                r = self.abre(perfil, inc)
                self.assertEqual(r.status_code, 403, "%s %s" % (perfil, inc.id))
                self.assertNotIn(MARCA, r.content)
                self.assertEqual([x.resultado for x in self.filas(u, inc)][-1], "denegado", perfil)
            self.assertFalse(self.filas(u).filtered(lambda x: x.resultado == "permitido"), perfil)
        self.assertEqual(self.llamadas, [])

    def test_anonimo_no_llega_al_controlador(self):
        n = len(self.filas())
        r = self.abre(None, self.inc_a)
        self.assertNotEqual(r.status_code, 200)
        self.assertNotIn(MARCA, r.content)
        self.assertEqual(len(self.filas()), n)
        self.assertEqual(self.llamadas, [])

    def test_id_inexistente_se_deniega_con_fila_sin_distinguirlo(self):
        r = self.abre("revisor", None, ruta="/condo/evidencia/99999999/clip")
        self.assertEqual(r.status_code, 403)
        self.assertEqual(self.B.search([("recurso_id", "=", 99999999), ("tipo", "=", "clip")]).mapped("resultado"), ["denegado"])
        r = self.abre("revisor", None, ruta="/condo/evidencia/99999999999999999999/clip")
        self.assertEqual(r.status_code, 403)
        self.assertEqual(self.llamadas, [])

    def test_ssrf_la_url_no_decide_el_frigate_id(self):
        """Ningun intento de colar un id por la URL llega al conector con otra cosa que el frigate_id del registro."""
        for ruta in ("/condo/evidencia/%d/clip/../../control/estado" % self.inc_a.id, "/condo/evidencia/%d/clip?frigate_id=../control" % self.inc_a.id,
                     "/condo/evidencia/%d/clip?id=x" % self.inc_a.id, "/condo/evidencia/%%2e%%2e/clip"):
            self.abre("revisor", None, ruta=ruta)
        self.assertTrue(all(x == self.inc_a.frigate_id for x in self.llamadas), self.llamadas)

    def test_frigate_id_del_registro_fuera_de_la_lista_blanca_no_sale_al_conector(self):
        malo = self.crea(tiene_clip=True)[0]
        for valor in ("../control/estado", "a/b", "x\n", "a b", "%2e%2e", "a?b=c"):
            self.env.cr.execute("UPDATE condo_incidencia SET frigate_id=%s WHERE id=%s", (valor, malo.id))
            malo.invalidate_recordset()
            r = self.abre("revisor", malo)
            self.assertNotEqual(r.status_code, 200, repr(valor))
        self.assertEqual(self.llamadas, [])
        self.assertTrue(set(self.filas(self.revisor, malo).mapped("resultado")) == {"denegado"})

    def test_conector_caido_502_con_fila_denegada_y_sin_bytes(self):
        self.mock.side_effect = OSError("sin conector")
        r = self.abre("revisor", self.inc_a)
        self.assertEqual(r.status_code, 502)
        self.assertNotIn(MARCA, r.content)
        self.assertEqual([x.resultado for x in self.filas(self.revisor, self.inc_a)], ["denegado"])

    def test_conector_sin_clip_o_sobre_el_limite(self):
        for codigo, esperado in ((404, 404), (413, 413), (401, 502), (500, 502)):
            self.mock.side_effect = lambda fid, _c=codigo, **kw: (_c, b"")
            r = self.abre("revisor", self.inc_a)
            self.assertEqual(r.status_code, esperado, codigo)
        self.assertEqual(set(self.filas(self.revisor, self.inc_a).mapped("resultado")), {"denegado"})

    def test_sin_token_configurado_falla_cerrado_sin_llamar(self):
        with mock.patch(TOKEN, return_value=""):
            r = self.abre("revisor", self.inc_a)
        self.assertEqual(r.status_code, 503)
        self.assertEqual(self.llamadas, [])
        self.assertEqual([x.resultado for x in self.filas(self.revisor, self.inc_a)], ["denegado"])

    def test_falla_cerrado_si_no_se_puede_escribir_la_bitacora(self):
        """Si la fila no se puede escribir no se entrega el clip (el conector si se consulto, pero los bytes no salen)."""
        with mock.patch("odoo.addons.condo_incidencias.models.bitacora_orden.CondoBitacora.registrar", side_effect=RuntimeError("sin bitacora")):
            r = self.abre("revisor", self.inc_a)
        self.assertEqual(r.status_code, 503)
        self.assertNotIn(MARCA, r.content)

    def test_solo_get_los_demas_metodos_405_con_fila_y_sin_llamar(self):
        self.entra("revisor")
        for m in ("post", "put", "delete", "options", "head"):
            n = len(self.filas(self.revisor))
            r = getattr(self.opener, m)(self.base_url() + "/condo/evidencia/%d/clip" % self.inc_a.id, allow_redirects=False)
            self.assertNotEqual(r.status_code, 200, m)
            self.assertNotIn(MARCA, r.content)
        self.assertEqual(self.llamadas, [])

    def test_estados_sin_original_no_consultan_al_conector(self):
        self.inc_a.with_user(self.revisor).action_descartar()
        r = self.abre("revisor", self.inc_a)
        self.assertEqual(r.status_code, 404)
        self.assertEqual(self.llamadas, [])
        self.assertEqual(self.filas(self.revisor, self.inc_a)[-1].resultado, "denegado")

    def test_con_copia_en_odoo_se_sirve_desde_odoo_con_bitacora(self):
        """Tras confirmar y copiar, el clip sale de Odoo (no del conector) y tambien deja fila."""
        self.env["condo.evidencia"].sudo().create({"incidencia_id": self.inc_b.id, "tipo": "clip", "datos": base64.b64encode(CLIP), "tamano": len(CLIP)})
        r = self.abre("consulta", self.inc_b)
        self.assertEqual((r.status_code, r.content, r.headers["Content-Type"]), (200, CLIP, "video/mp4"))
        r = self.abre("revisor", self.inc_b)
        self.assertEqual((r.status_code, r.content), (200, CLIP))
        self.assertEqual(self.llamadas, [])
        self.assertEqual(len(self.filas(None, self.inc_b)), 2)

    def test_s3_evidencia_vencida_no_se_transmite_el_original(self):
        """S3: con una orden `vencida` (el DELETE del origen fallo y el original sigue ahi) el controlador no transmite el original."""
        self.env["condo.orden_borrado"].sudo()._crea_orden_para(self.inc_b, "vencida")
        r = self.abre("revisor", self.inc_b)
        self.assertEqual(r.status_code, 404)
        self.assertNotIn(MARCA, r.content)
        self.assertEqual(self.llamadas, [], "no se consulto al conector")
        self.assertEqual(self.filas(self.revisor, self.inc_b)[-1].resultado, "denegado")
