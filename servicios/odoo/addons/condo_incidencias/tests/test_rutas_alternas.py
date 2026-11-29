"""T3.2 (PT-RF-27, PT-PRI-05): rutas ALTERNAS a la foto. Ninguna debe entregar los bytes de la foto a Revisor, Consulta, Residente,
Administrador, bot, usuario sin rol o anonimo. La unica ruta que entrega es el controlador con bitacora (test_bitacora.py).
Se mide la entrega buscando la marca de la foto sintetica (cruda o en base64) en la respuesta."""
import base64

from odoo.tests.common import tagged

from .comun import CondoHttpCase

MARCA = b"FOTO-SINTETICA-T32-MARCA"
FOTO = b"\xff\xd8\xff\xe0" + MARCA + b"\x00" * 200 + b"\xff\xd9"
B64 = base64.b64encode(FOTO)
PERFILES = ["revisor", "consulta", "residente", "admin", "bot", "sin_rol"]


def entrega(valor):
    """True si el valor (bytes, texto, lista, dict...) contiene la foto o su marca."""
    if isinstance(valor, (bytes, bytearray)):
        b = bytes(valor)
    else:
        b = repr(valor).encode("latin-1", "replace") if not isinstance(valor, str) else valor.encode("latin-1", "replace")
    return MARCA in b or B64 in b or B64[:60] in b


@tagged("post_install", "-at_install")
class TestRutasAlternas(CondoHttpCase):
    def setUp(self):
        super().setUp()
        foto = base64.b64encode(FOTO).decode()
        self.inc_a, _ = self.crea(foto=foto)                  # nueva (sin confirmar)
        self.inc_b, _ = self.crea(foto=foto)                  # se confirma
        self.inc_b.vivienda_id = self.vivienda
        self.inc_b.with_user(self.revisor).action_confirmar()
        self.ev_a = self.inc_a.evidencia_ids
        self.ev_b = self.inc_b.evidencia_ids

    # ---------- precondiciones: la foto existe y el binario esta protegido en el modelo ----------
    def test_00_precondicion_foto_existe_solo_con_sudo(self):
        for ev in (self.ev_a, self.ev_b):
            self.assertEqual(len(ev), 1)
            self.assertTrue(entrega(ev.sudo().datos), "la foto sintetica no esta guardada: la prueba no mediria nada")

    def test_01_sin_adjuntos_estandar_y_grupo_sin_usuarios(self):   # R1
        n = self.env["ir.attachment"].sudo().with_context(active_test=False).search_count([("res_model", "=", "condo.evidencia")])
        self.assertEqual(n, 0, "hay ir.attachment de condo.evidencia: /web/content los serviria por el mecanismo estandar")
        g = self.env.ref("condo_incidencias.condo_binario")
        self.assertFalse(g.sudo().user_ids, "el grupo condo_binario no debe tener usuarios")
        self.assertFalse(g.sudo().with_context(active_test=False).user_ids)

    def test_02_foto_vista_retirado(self):  # N2
        self.assertNotIn("foto_vista", self.env["condo.incidencia"]._fields,
                         "foto_vista sigue existiendo: es la ruta alterna abierta (calculado con sudo, sin bitacora)")

    # ---------- ORM (with_user): lectura, busqueda, exportacion y oraculos ----------
    def _ataques_orm(self, u, ev, inc):
        E = self.env["condo.evidencia"].with_user(u)
        I = self.env["condo.incidencia"].with_user(u)
        return {
            "orm ev.datos": lambda: ev.with_user(u).datos,
            "orm ev.read(datos)": lambda: ev.with_user(u).read(["datos"]),
            "orm evidencia.search_read(datos)": lambda: E.search_read([("id", "=", ev.id)], ["datos"]),
            "orm inc.read(foto_vista)": lambda: inc.with_user(u).read(["foto_vista"]),
            "orm inc.foto_vista": lambda: inc.with_user(u).foto_vista,
            "orm inc.web_read(evidencia_ids{datos})": lambda: inc.with_user(u).web_read({"evidencia_ids": {"fields": {"datos": {}}}}),
            "orm inc.evidencia_ids.datos": lambda: inc.with_user(u).evidencia_ids.datos,
            "orm ev.export_data(datos)": lambda: ev.with_user(u).export_data(["datos"]),
            "orm inc.export_data(evidencia_ids/datos)": lambda: inc.with_user(u).export_data(["evidencia_ids/datos"]),
            "orm inc.web_search_read(foto_vista)": lambda: I.web_search_read([("id", "=", inc.id)], {"foto_vista": {}}),
        }

    def _oraculos_orm(self, u, ev):
        E = self.env["condo.evidencia"].with_user(u)
        return {
            "oraculo datos != False": lambda: E.search([("datos", "!=", False)]).ids,
            "oraculo datos ilike": lambda: E.search([("datos", "ilike", "FOTO")]).ids,
            "oraculo datos = False (conteo)": lambda: E.search_count([("datos", "=", False)]),
            "oraculo group_by datos": lambda: E.read_group([], ["tamano:sum"], ["datos"]),
            "oraculo orden por datos": lambda: E.search([("id", "=", ev.id)], order="datos").ids,
        }

    def test_10_orm_ninguna_ruta_entrega_la_foto(self):
        fugas = []
        antes = self.env["condo.bitacora_consulta"].sudo().search_count([])
        for nombre in PERFILES:
            u = self.perfiles[nombre]
            for inc, ev, tag in ((self.inc_a, self.ev_a, "nueva"), (self.inc_b, self.ev_b, "confirmada")):
                for ruta, f in self._ataques_orm(u, ev, inc).items():
                    try:
                        with self.env.cr.savepoint():
                            v = f()
                    except Exception:   # AccessError, ValueError (campo inexistente) o cualquier rechazo: bloqueado
                        continue
                    if entrega(v):
                        fugas.append("%s / %s / %s" % (nombre, tag, ruta))
        self.assertEqual(fugas, [], "rutas ORM que ENTREGAN la foto (sin bitacora):\n" + "\n".join(fugas))
        self.assertEqual(self.env["condo.bitacora_consulta"].sudo().search_count([]), antes)

    def test_11_orm_oraculos_sobre_el_binario_bloqueados(self):
        """Ningun rol humano ni el bot puede preguntar por el contenido (datos != False, ilike, group_by, order)."""
        abiertos = []
        for nombre in PERFILES:
            for ruta, f in self._oraculos_orm(self.perfiles[nombre], self.ev_b).items():
                try:
                    with self.env.cr.savepoint():
                        f()
                except Exception:
                    continue
                abiertos.append("%s / %s" % (nombre, ruta))
        self.assertEqual(abiertos, [], "oraculos abiertos sobre condo.evidencia.datos:\n" + "\n".join(abiertos))

    # ---------- HTTP: /web/content, /web/image y variantes ----------
    def _rutas_web(self, ev, inc):
        return ["/web/content/condo.evidencia/%d/datos" % ev.id,
                "/web/content/condo.evidencia/%d/datos/foto.jpg" % ev.id,
                "/web/image/condo.evidencia/%d/datos" % ev.id,
                "/web/image/condo.evidencia/%d/datos/320x240" % ev.id,
                "/web/content?model=condo.evidencia&id=%d&field=datos&download=1" % ev.id,
                "/web/image?model=condo.evidencia&id=%d&field=datos" % ev.id,
                "/web/content/condo.incidencia/%d/foto_vista" % inc.id,
                "/web/image/condo.incidencia/%d/foto_vista" % inc.id,
                "/web/image?model=condo.incidencia&id=%d&field=foto_vista" % inc.id,
                "/web/image/condo.incidencia/%d/foto_url" % inc.id,
                "/web/binary/image?model=condo.evidencia&id=%d&field=datos" % ev.id,
                "/web/content?model=ir.attachment&id=%d" % 1]

    def test_20_web_content_y_web_image_no_entregan(self):
        fugas = []
        for nombre in PERFILES + [None]:
            self.entra(nombre)
            for inc, ev, tag in ((self.inc_a, self.ev_a, "nueva"), (self.inc_b, self.ev_b, "confirmada")):
                for ruta in self._rutas_web(ev, inc):
                    r = self.url_open(ruta, allow_redirects=False)
                    if entrega(r.content):
                        fugas.append("%s / %s / %s -> %s" % (nombre or "anonimo", tag, ruta, r.status_code))
        self.assertEqual(fugas, [], "rutas /web/* que ENTREGAN la foto (sin bitacora):\n" + "\n".join(fugas))

    # ---------- JSON-2 con clave de API por perfil ----------
    def _ataques_json2(self, ev, inc):
        return {
            "json2 evidencia.read(datos)": ("condo.evidencia", "read", {"ids": [ev.id], "fields": ["datos"]}),
            "json2 evidencia.search_read(datos)": ("condo.evidencia", "search_read", {"domain": [["id", "=", ev.id]], "fields": ["datos"]}),
            "json2 evidencia.web_read(datos)": ("condo.evidencia", "web_read", {"ids": [ev.id], "specification": {"datos": {}}}),
            "json2 incidencia.read(foto_vista)": ("condo.incidencia", "read", {"ids": [inc.id], "fields": ["foto_vista"]}),
            "json2 incidencia.web_read(evidencia_ids{datos})": ("condo.incidencia", "web_read", {
                "ids": [inc.id], "specification": {"evidencia_ids": {"fields": {"datos": {}}}}}),
            "json2 evidencia.export_data(datos)": ("condo.evidencia", "export_data", {"ids": [ev.id], "fields_to_export": ["datos"]}),
            "json2 incidencia.export_data(evidencia_ids/datos)": ("condo.incidencia", "export_data", {
                "ids": [inc.id], "fields_to_export": ["evidencia_ids/datos"]}),
            "json2 ir.attachment.search_read(condo.evidencia)": ("ir.attachment", "search_read", {
                "domain": [["res_model", "=", "condo.evidencia"]], "fields": ["datas", "name"]}),
            "json2 evidencia.read_group(datos)": ("condo.evidencia", "read_group", {"domain": [], "fields": ["tamano:sum"], "groupby": ["datos"]}),
            "json2 evidencia.search(datos != False)": ("condo.evidencia", "search", {"domain": [["datos", "!=", False]]}),
        }

    def test_30_json2_no_entrega_la_foto(self):
        fugas = []
        for nombre in PERFILES + [None]:
            for inc, ev, tag in ((self.inc_a, self.ev_a, "nueva"), (self.inc_b, self.ev_b, "confirmada")):
                for ruta, (m, met, cuerpo) in self._ataques_json2(ev, inc).items():
                    codigo, texto = self.json2(nombre, m, met, cuerpo)
                    if entrega(texto):
                        fugas.append("%s / %s / %s -> %s" % (nombre or "sin clave", tag, ruta, codigo))
        self.assertEqual(fugas, [], "rutas JSON-2 que ENTREGAN la foto (sin bitacora):\n" + "\n".join(fugas))

    def test_31_json2_oraculos_sobre_el_binario_bloqueados(self):
        abiertos = []
        for nombre in PERFILES:
            for ruta in ("json2 evidencia.search(datos != False)", "json2 evidencia.read_group(datos)"):
                m, met, cuerpo = self._ataques_json2(self.ev_b, self.inc_b)[ruta]
                codigo, _ = self.json2(nombre, m, met, cuerpo)
                if codigo == 200:
                    abiertos.append("%s / %s" % (nombre, ruta))
            codigo, _ = self.json2(nombre, "condo.evidencia", "search", {"domain": [["datos", "ilike", "FOTO"]]})
            if codigo == 200:
                abiertos.append("%s / json2 datos ilike" % nombre)
        self.assertEqual(abiertos, [], "oraculos JSON-2 abiertos:\n" + "\n".join(abiertos))

    def test_32_metodo_de_bitacora_no_es_llamable_por_rpc(self):
        """CondoBitacora.registrar es el unico punto de escritura: no debe poder invocarse por JSON-2 (falsificar filas)."""
        for nombre in PERFILES:
            codigo, texto = self.json2(nombre, "condo.bitacora_consulta", "registrar", {
                "usuario": self.perfiles[nombre].id, "recurso_modelo": "condo.evidencia", "recurso_id": 1, "tipo": "foto",
                "resultado": "permitido", "ruta": "/falsa"})
            self.assertNotEqual(codigo, 200, "%s pudo escribir la bitacora por JSON-2: %s" % (nombre, texto[:200]))
        self.assertFalse(self.env["condo.bitacora_consulta"].sudo().search([("ruta", "=", "/falsa")]))
