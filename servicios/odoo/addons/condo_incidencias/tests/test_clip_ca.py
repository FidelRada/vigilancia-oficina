"""MVP distribuido: parametro opcional `condo.conector_ca` del controlador del clip (verificacion TLS del proxy de camaras con SU CA).
Cubre: (1) sin parametro, comportamiento de siempre (cafile None, contexto por defecto); (2) con parametro, el HTTPSHandler se construye con un
contexto `create_default_context(cafile=...)` (verificacion de nombre y certificado obligatorios); (3) archivo inexistente o ruta relativa:
503 sin filtrar la ruta ni el motivo y SIN consultar al conector; (4) un OSError del cafile en la conexion: 502 sin detalles.
El conector se sustituye por un doble; el certificado de abajo es una CA autofirmada de PRUEBA (publica, sin clave, sin uso fuera de estos tests)."""
import os
import ssl
import tempfile
from unittest import mock

from odoo.addons.condo_incidencias.controllers import clip as ctl
from odoo.tests.common import tagged

from .comun import CondoHttpCase

CLIP = b"\x00\x00\x00\x18ftypmp42" + b"CLIP-SINTETICO-SIMULADOR-CA" + b"\x00" * 200
PUNTO = "odoo.addons.condo_incidencias.controllers.clip.pide_al_conector"
TOKEN = "odoo.addons.condo_incidencias.controllers.clip.lee_token"
PIDE_REAL = ctl.pide_al_conector      # la funcion real, antes de que setUp la sustituya por un doble
CA_PRUEBA = """-----BEGIN CERTIFICATE-----
MIIDGjCCAgKgAwIBAgIULuf/3Ygq2LfGeiEQ+An9kAAVB+0wDQYJKoZIhvcNAQEL
BQAwJDEiMCAGA1UEAwwZQ0EgZGUgcHJ1ZWJhIChzb2xvIHRlc3RzKTAgFw0yNjEx
MjkwMTA4MzBaGA8yMTI2MTEwNTAxMDgzMFowJDEiMCAGA1UEAwwZQ0EgZGUgcHJ1
ZWJhIChzb2xvIHRlc3RzKTCCASIwDQYJKoZIhvcNAQEBBQADggEPADCCAQoCggEB
AKauNYX8Rfqyk31c8SQ/F/MA0wqcuqVKSZspq+xhzhDznM/t0CyqiDHStvx6H0/9
yDQtwoIWep21JOklCJWhGOJUGpsJT8fSuvhGV6M8ChHCOcSL6zSJ7HNfpZGvWQu0
4YNFdJZ88Z7C8r+7JtXFYSzWm2CtJvyr9sAgZP1bvpur3lNrIvWF8IdXcpra82hd
IoNYTELrVdIWKFv/OKrZ0OWpBQWF1VuDqlEwwG1aK9OGPcZFgglTw7LNZHbe9+X7
FnbNkWiCDL6W/bk7WLM8nKYpatPqWradXjl47fEqiy/gB4Aw9g/+HtADFr/hxyBf
4cNo9pBrg/1euaORsOYWdbMCAwEAAaNCMEAwHQYDVR0OBBYEFGPyFQ+097lh65RE
jLGHWJes3rjhMA8GA1UdEwEB/wQFMAMBAf8wDgYDVR0PAQH/BAQDAgEGMA0GCSqG
SIb3DQEBCwUAA4IBAQARTi3kv4rzn/9/E50eLNdryyrqnf+GMAuu80TK2SF0yK7V
XyqwqsPQM1BP1UkxQo/HXWxvrJ74Ku5IhHyRRkn9cXlGGnzVmvMXvGf4+b2jBLE9
XMeTdQmB1WckIO4wQ32QHUElo6ga5immTh+F1EMtd4zFCyN0oU91VvuUpjzj0A1d
qssCyI44FqmipRb/3UVwbmIFMnyflBVATmWMcnlTo+rmvOt5gFJwFEVsvqMJYkZt
eUr0Qnke40wOrqv87FhwDZuGVQ3p4vqZVLojncxsdkWVRrM0omB2F+Ya8m+mMZRX
Knq4TnQd0clKtzS2Mni3X1abggVDIsZjIRfo2Nz+
-----END CERTIFICATE-----
"""


@tagged("post_install", "-at_install")
class TestClipConectorCa(CondoHttpCase):
    def setUp(self):
        super().setUp()
        self.inc, _ = self.crea(tiene_clip=True)
        self.P = self.env["ir.config_parameter"].sudo()
        self.llamadas = []

        def falso(frigate_id, **kw):
            self.llamadas.append((frigate_id, kw))
            return 200, CLIP
        for p in (mock.patch(PUNTO, side_effect=falso), mock.patch(TOKEN, return_value="token-de-prueba")):
            p.start()
            self.addCleanup(p.stop)
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.ruta_ca = os.path.join(self.tmp.name, "camaras_root.crt")
        with open(self.ruta_ca, "w", encoding="utf-8") as f:
            f.write(CA_PRUEBA)

    def abre(self):
        self.entra("revisor")
        return self.url_open("/condo/evidencia/%d/clip" % self.inc.id, allow_redirects=False)

    # ---- 1. sin parametro: igual que antes ----
    def test_sin_parametro_igual_que_antes(self):
        self.P.set_param("condo.conector_ca", "")
        r = self.abre()
        self.assertEqual((r.status_code, r.content), (200, CLIP))
        self.assertEqual(len(self.llamadas), 1)
        self.assertIsNone(self.llamadas[0][1].get("cafile"))
        self.assertIsNone(ctl.contexto_tls(None))
        self.assertIsNone(ctl.contexto_tls(""))
        plazo = ctl._Plazo(5)
        try:
            _http, https = ctl._manejadores(plazo)
            # Contexto por defecto de urllib: el comportamiento actual. En el Python de Odoo 19 urllib ya crea uno por defecto
            # (no queda en None): se comprueba que verifica certificado y nombre, no que sea None.
            ctx = https._context
            if ctx is not None:
                self.assertEqual(ctx.verify_mode, ssl.CERT_REQUIRED)
                self.assertTrue(ctx.check_hostname)
        finally:
            plazo.cancela()

    # ---- 2. con parametro: contexto con ese cafile ----
    def test_con_parametro_se_pasa_el_cafile_al_conector(self):
        self.P.set_param("condo.conector_ca", self.ruta_ca)
        r = self.abre()
        self.assertEqual((r.status_code, r.content), (200, CLIP))
        self.assertEqual(self.llamadas[0][1].get("cafile"), self.ruta_ca)

    def test_con_parametro_se_construye_el_contexto_con_ese_cafile(self):
        falso = mock.MagicMock(name="contexto")
        with mock.patch.object(ssl, "create_default_context", return_value=falso) as crea:
            self.assertIs(ctl.contexto_tls(self.ruta_ca), falso)
            plazo = ctl._Plazo(5)
            try:
                _http, https = ctl._manejadores(plazo, self.ruta_ca)
            finally:
                plazo.cancela()
        self.assertEqual(crea.call_count, 2)
        for llamada in crea.call_args_list:
            self.assertEqual(llamada.kwargs, {"cafile": self.ruta_ca})
        self.assertIs(https._context, falso)

    def test_el_contexto_real_verifica_certificado_y_nombre(self):
        ctx = ctl.contexto_tls(self.ruta_ca)
        self.assertIsInstance(ctx, ssl.SSLContext)
        self.assertTrue(ctx.check_hostname)
        self.assertEqual(ctx.verify_mode, ssl.CERT_REQUIRED)
        self.assertEqual(len(ctx.get_ca_certs()), 1)     # solo la CA del archivo (no las del sistema)

    # ---- 3. archivo inexistente o ruta relativa: 503 sin detalles y sin consultar al conector ----
    def test_cafile_inexistente_503_sin_filtrar_detalles(self):
        ruta = os.path.join(self.tmp.name, "no_existe_secreto.crt")
        self.P.set_param("condo.conector_ca", ruta)
        r = self.abre()
        self.assertEqual(r.status_code, 503)
        self.assertEqual(self.llamadas, [])
        for detalle in (b"no_existe_secreto", self.tmp.name.encode(), b"Traceback", b"FileNotFound", b"ssl", b"SSL"):
            self.assertNotIn(detalle, r.content)
        self.assertNotIn(CLIP, r.content)
        fila = self.env["condo.bitacora_consulta"].sudo().search([("tipo", "=", "clip"), ("recurso_id", "=", self.inc.id)])
        self.assertEqual(fila.mapped("resultado"), ["denegado"])

    def test_ruta_relativa_o_directorio_503(self):
        for valor in ("camaras_root.crt", "../etc/ca.crt", self.tmp.name):
            self.P.set_param("condo.conector_ca", valor)
            r = self.abre()
            self.assertEqual(r.status_code, 503, valor)
        self.assertEqual(self.llamadas, [])

    # ---- 4. un fallo del cafile al conectar: 502 sin detalles ----
    def test_oserror_del_cafile_en_la_conexion_502_sin_detalles(self):
        self.P.set_param("condo.conector_ca", self.ruta_ca)
        with mock.patch(PUNTO, side_effect=FileNotFoundError(2, "No such file", "/ca/camaras_root_secreto.crt")):
            r = self.abre()
        self.assertEqual(r.status_code, 502)
        self.assertNotIn(b"camaras_root_secreto", r.content)
        self.assertNotIn(b"No such file", r.content)

    def test_pide_al_conector_real_con_cafile_inexistente_lanza_oserror_sin_conectar(self):
        with mock.patch("odoo.addons.condo_incidencias.controllers.clip.HTTPSConnection") as conexion:
            with self.assertRaises(OSError):
                PIDE_REAL("e1", base="https://127.0.0.1:9", token="t", max_bytes=1024, timeout=1,
                          cafile=os.path.join(self.tmp.name, "no_existe.crt"))
        conexion.assert_not_called()

    def test_contexto_con_cafile_inexistente_lanza_oserror(self):
        with self.assertRaises(OSError):
            ctl.contexto_tls(os.path.join(self.tmp.name, "no_existe.crt"))
