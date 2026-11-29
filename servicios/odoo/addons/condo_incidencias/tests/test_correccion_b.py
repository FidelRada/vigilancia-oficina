"""Correccion del bloque B (T3.3 y T3.4; H1 a H4 del auditor adversarial de la Fase 3).
H1 plazo TOTAL por transmision y concurrencia acotada; H2 las copias irrecuperables no bloquean la cola; H3 el clip debe parecer un MP4
(o ser el clip sintetico del simulador, solo si el parametro lo tolera); H4 si la foto no quedo en Odoo, el original NO se manda borrar."""
import base64
import http.server
import threading
import time
from unittest import mock

import odoo
from odoo.exceptions import AccessError
from odoo.tests.common import tagged
from werkzeug.exceptions import BadRequest, Conflict, NotFound

from ..controllers import clip as ctl
from .comun import CondoCase, CondoHttpCase
from .test_clip_copia import CLIP, vals_de

SINTETICO = b"CLIP-SINTETICO-SIMULADOR\n" * 40
PUNTO = "odoo.addons.condo_incidencias.controllers.clip.pide_al_conector"
PLAZA = "odoo.addons.condo_incidencias.controllers.clip.toma_plaza"
TOKEN = "odoo.addons.condo_incidencias.controllers.clip.lee_token"


class _Gotea(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.send_header("Content-Length", "100000")
        self.end_headers()
        fin = time.time() + 7
        try:
            while time.time() < fin:
                self.wfile.write(b"x")
                self.wfile.flush()
                time.sleep(0.25)
        except OSError:
            pass

    def log_message(self, *a):
        pass


@tagged("post_install", "-at_install")
class TestH1PlazoYConcurrencia(CondoHttpCase):
    def test_pide_al_conector_corta_al_plazo_total_aunque_cada_recv_llegue_a_tiempo(self):
        s = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Gotea)
        s.daemon_threads = True
        threading.Thread(target=s.serve_forever, daemon=True).start()
        self.addCleanup(s.shutdown)
        t0 = time.time()
        with self.assertRaises(OSError):         # TimeoutError es subclase de OSError (el assertRaises de Odoo exige una sola clase)
            ctl.pide_al_conector("e1", base="http://127.0.0.1:%d" % s.server_address[1], token="t", max_bytes=25 * 1024 * 1024, timeout=1.5)
        self.assertLess(time.time() - t0, 4.0, "el plazo debe ser total (1,5 s), no por operacion de socket")

    def test_toma_plaza_respeta_el_maximo_entre_conexiones(self):
        otra = odoo.sql_db.db_connect(self.env.cr.dbname).cursor()
        try:
            otra.execute("SELECT pg_try_advisory_xact_lock(%s, %s)", (ctl.LLAVE_PLAZAS, 0))
            self.assertIsNone(ctl.toma_plaza(self.env.cr, 1), "con 1 plaza y otra transmision en curso no hay plaza")
            self.assertEqual(ctl.toma_plaza(self.env.cr, 2), 1, "con 2 plazas queda la segunda")
        finally:
            otra.rollback()
            otra.close()
        self.assertEqual(ctl.toma_plaza(self.env.cr, 1), 0, "liberada la otra, vuelve a haber plaza")

    def test_sin_plaza_503_sin_llamar_al_conector_y_con_fila(self):
        inc, _ = self.crea(tiene_clip=True)
        with mock.patch(PLAZA, return_value=None), mock.patch(PUNTO) as pide, mock.patch(TOKEN, return_value="t"):
            self.entra("revisor")
            r = self.url_open("/condo/evidencia/%d/clip" % inc.id, allow_redirects=False)
        self.assertEqual(r.status_code, 503)
        self.assertEqual(r.headers.get("Retry-After"), "5")
        pide.assert_not_called()
        f = self.env["condo.bitacora_consulta"].sudo().search([("tipo", "=", "clip"), ("recurso_id", "=", inc.id)])
        self.assertEqual(f.mapped("resultado"), ["denegado"])

    def test_con_plaza_se_transmite(self):
        inc, _ = self.crea(tiene_clip=True)
        with mock.patch(PUNTO, return_value=(200, CLIP)), mock.patch(TOKEN, return_value="t"):
            self.entra("revisor")
            r = self.url_open("/condo/evidencia/%d/clip" % inc.id, allow_redirects=False)
        self.assertEqual((r.status_code, r.content), (200, CLIP))


@tagged("post_install", "-at_install")
class TestH2Irrecuperables(CondoCase):
    def setUp(self):
        super().setUp()
        self.I = self.env["condo.incidencia"]

    def confirmada(self, **kw):
        inc, _ = self.crea(tiene_clip=True, **kw)
        inc.vivienda_id = self.vivienda
        inc.with_user(self.revisor).action_confirmar()
        return inc

    def ids(self):
        return [x["id"] for x in self.I.with_user(self.bot).listar_confirmadas_sin_copia()]

    def test_las_irrecuperables_no_bloquean_la_cola_y_la_siguiente_se_copia(self):
        malas = [self.confirmada() for _ in range(3)]
        real = self.confirmada()
        with mock.patch("odoo.addons.condo_incidencias.models.conservacion_copia.LOTE", 3):
            self.assertNotIn(real.id, self.ids(), "sin marcar, las 3 primeras (lote 3) tapan a la real")
            for m in malas:
                self.assertTrue(self.I.with_user(self.bot).marcar_copia_irrecuperable(m.id, "sin_clip"))
            self.assertEqual(self.ids(), [real.id], "marcadas las 3, la real sale en la lista")
        self.I.with_user(self.bot).recibir_clip(vals_de(real))
        self.assertEqual(real.evidencia_ids.filtered(lambda e: e.tipo == "clip").mapped("tamano"), [len(CLIP)])

    def test_marcar_deja_orden_omitida_con_motivo_y_alerta_y_no_ordena_borrar(self):
        inc = self.confirmada()
        self.I.with_user(self.bot).marcar_copia_irrecuperable(inc.id, "sobre_limite")
        inc.invalidate_recordset()
        self.assertEqual(inc.copia_irrecuperable, "sobre_limite")
        o = self.env["condo.orden_borrado"].sudo().search([("incidencia_id", "=", inc.id)])
        self.assertEqual((o.motivo, o.estado), ("confirmada", "omitida"))
        self.assertIn("sobre_limite", o.nota)
        self.assertTrue(o.alertada)
        self.assertEqual(self.env["condo.alerta"].sudo().search_count([("detalle", "like", "(incidencia %d)" % inc.id)]), 1)
        self.assertNotIn(inc.id, [x["incidencia_id"][0] for x in self.env["condo.orden_borrado"].with_user(self.bot).listar_pendientes()])

    def test_es_idempotente_y_cierra_la_puerta_a_un_clip_tardio(self):
        inc = self.confirmada()
        self.I.with_user(self.bot).marcar_copia_irrecuperable(inc.id, "sin_clip")
        self.assertTrue(self.I.with_user(self.bot).marcar_copia_irrecuperable(inc.id, "sin_clip"))
        self.assertEqual(self.env["condo.orden_borrado"].sudo().search_count([("incidencia_id", "=", inc.id)]), 1)
        with self.assertRaises(Conflict):
            self.I.with_user(self.bot).recibir_clip(vals_de(inc))

    def test_solo_el_servicio_y_con_datos_validos(self):
        inc = self.confirmada()
        for u in (self.revisor, self.consulta, self.admin, self.residente):
            with self.assertRaises(AccessError):
                self.I.with_user(u).marcar_copia_irrecuperable(inc.id, "sin_clip")
        for mal in ("otro", "", None, 3, "sin_clip\n"):
            with self.assertRaises(BadRequest):
                self.I.with_user(self.bot).marcar_copia_irrecuperable(inc.id, mal)
        for mal in (True, "1", 1.5, None, 0, -1):
            with self.assertRaises(BadRequest):
                self.I.with_user(self.bot).marcar_copia_irrecuperable(mal, "sin_clip")
        with self.assertRaises(NotFound):
            self.I.with_user(self.bot).marcar_copia_irrecuperable(99999999, "sin_clip")
        nueva, _ = self.crea(tiene_clip=True)
        with self.assertRaises(Conflict):
            self.I.with_user(self.bot).marcar_copia_irrecuperable(nueva.id, "sin_clip")
        con = self.confirmada()
        self.I.with_user(self.bot).recibir_clip(vals_de(con))
        with self.assertRaises(Conflict):
            self.I.with_user(self.bot).marcar_copia_irrecuperable(con.id, "sin_clip")
        self.assertEqual(self.env["condo.orden_borrado"].sudo().search([("incidencia_id", "=", con.id)]).mapped("estado"), ["pendiente"])


@tagged("post_install", "-at_install")
class TestH3FirmaDelClip(CondoCase):
    def setUp(self):
        super().setUp()
        self.I = self.env["condo.incidencia"]
        self.inc, _ = self.crea(tiene_clip=True)
        self.inc.vivienda_id = self.vivienda
        self.inc.with_user(self.revisor).action_confirmar()

    def intenta(self, datos):
        try:
            self.I.with_user(self.bot).recibir_clip(vals_de(self.inc, datos))
            return 200
        except BadRequest:
            return 400

    def test_bytes_arbitrarios_no_son_un_clip(self):
        for datos in (b"basura arbitraria de un bot comprometido" * 5, b"<html>" * 30, b"\x00" * 200, b"MZ" + b"\x00" * 100):
            self.assertEqual(self.intenta(datos), 400, datos[:12])
        self.assertFalse(self.inc.evidencia_ids.filtered(lambda e: e.tipo == "clip"))
        self.assertFalse(self.env["condo.orden_borrado"].sudo().search([("incidencia_id", "=", self.inc.id)]), "sin clip no hay orden de borrado")

    def test_un_contenedor_mp4_pasa(self):
        self.assertEqual(self.intenta(CLIP), 200)

    def test_el_clip_sintetico_del_simulador_pasa_solo_si_el_parametro_lo_tolera(self):
        self.env["ir.config_parameter"].sudo().set_param("condo.clip_tolera_sintetico", "0")
        self.assertEqual(self.intenta(SINTETICO), 400, "en produccion (parametro 0) el clip sintetico no entra")
        self.env["ir.config_parameter"].sudo().set_param("condo.clip_tolera_sintetico", "1")
        self.assertEqual(self.intenta(SINTETICO), 200, "con el simulador (parametro 1) pasa")

    def test_r2_sin_parametro_el_clip_sintetico_se_rechaza(self):
        """R-2: el valor por defecto del codigo es 0 (antes 1: un bot con CLIP-SINTETICO + HTML obtenia 200 y una orden de borrado)."""
        self.env["ir.config_parameter"].sudo().search([("key", "=", "condo.clip_tolera_sintetico")]).unlink()
        self.assertEqual(self.intenta(SINTETICO), 400)
        self.assertEqual(self.intenta(b"CLIP-SINTETICO<html>alert(1)</html>" * 5), 400)
        self.assertFalse(self.env["condo.orden_borrado"].sudo().search([("incidencia_id", "=", self.inc.id)]))

    def test_r2_el_parametro_se_instala_en_0(self):
        self.assertEqual(self.env.ref("condo_incidencias.param_clip_tolera_sintetico").value, "0")

    def test_con_el_parametro_en_1_la_basura_sigue_rechazada(self):
        self.env["ir.config_parameter"].sudo().set_param("condo.clip_tolera_sintetico", "1")
        self.assertEqual(self.intenta(b"basura arbitraria" * 10), 400)


@tagged("post_install", "-at_install")
class TestH4FotoNoGuardada(CondoCase):
    def setUp(self):
        super().setUp()
        self.I = self.env["condo.incidencia"]

    def confirmada(self, foto):
        inc, _ = self.crea(tiene_clip=True, foto=foto)
        inc.vivienda_id = self.vivienda
        inc.with_user(self.revisor).action_confirmar()
        return inc

    def orden(self, inc):
        return self.env["condo.orden_borrado"].sudo().search([("incidencia_id", "=", inc.id)])

    def test_foto_sobre_el_limite_conserva_el_original_y_alerta(self):
        self.env["ir.config_parameter"].sudo().set_param("condo.foto_max_mb", "0.0001")
        inc = self.confirmada(self.foto_b64(500))
        self.assertTrue(inc.motivo_sin_foto.startswith("excede_limite"), inc.motivo_sin_foto)
        self.I.with_user(self.bot).recibir_clip(vals_de(inc))
        self.assertTrue(inc.evidencia_ids.filtered(lambda e: e.tipo == "clip"), "el clip si se copia")
        o = self.orden(inc)
        self.assertEqual((o.motivo, o.estado, o.alertada), ("confirmada", "omitida", True), "el original NO se manda borrar")
        self.assertIn("foto", o.nota)
        self.assertNotIn(inc.id, [x["incidencia_id"][0] for x in self.env["condo.orden_borrado"].with_user(self.bot).listar_pendientes()])
        self.assertEqual(self.env["condo.alerta"].sudo().search_count([("detalle", "like", "(incidencia %d)" % inc.id)]), 1)

    def test_foto_de_formato_no_valido_tambien_conserva_el_original(self):
        inc = self.confirmada(base64.b64encode(b"%PDF-1.4 no es una imagen" * 5).decode())
        self.assertEqual(inc.motivo_sin_foto, "formato_no_valido")
        self.I.with_user(self.bot).recibir_clip(vals_de(inc))
        self.assertEqual(self.orden(inc).estado, "omitida")

    def test_con_la_foto_guardada_el_original_se_borra_como_antes(self):
        inc = self.confirmada(self.foto_b64())
        self.assertFalse(inc.sin_foto)
        self.I.with_user(self.bot).recibir_clip(vals_de(inc))
        self.assertEqual(self.orden(inc).mapped("estado"), ["pendiente"])

    def test_sin_foto_porque_el_origen_no_tenia_no_frena_el_borrado(self):
        inc, _ = self.crea(tiene_clip=True, tiene_foto=False)
        inc.vivienda_id = self.vivienda
        inc.with_user(self.revisor).action_confirmar()
        self.assertEqual(inc.motivo_sin_foto, "sin_foto_al_avisar")
        self.I.with_user(self.bot).recibir_clip(vals_de(inc))
        self.assertEqual(self.orden(inc).mapped("estado"), ["pendiente"])
