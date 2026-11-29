"""T3.11 (PT-RF-26, PT-RNF-35, PT-RNF-38): recorre tests/matriz_roles.yaml (Anexo B) celda a celda por ORM, JSON-2 y controlador, y
comprueba la prueba misma: alterar cualquier celda en una copia la hace fallar (mutacion). Una celda 'pendiente' no se evalua: se
cuenta y se informa. Lector: PyYAML del contenedor de Odoo; si no esta, FALLA (no se salta)."""
import base64
import copy
import logging
import os

from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tests.common import tagged

from .comun import CondoHttpCase

_logger = logging.getLogger(__name__)
RUTA = os.path.join(os.path.dirname(__file__), "matriz_roles.yaml")
ROLES = ["admin", "revisor", "consulta", "residente", "bot", "sin_rol"]
MARCA = b"FOTO-SINTETICA-T311-MARCA"
FOTO = b"\xff\xd8\xff\xe0" + MARCA + b"\x00" * 100 + b"\xff\xd9"
CLIP = b"CLIP-SINTETICO-T311-MARCA" + b"\x00" * 100


# metodos del bot medidos: recurso -> (modelo, metodo, argumentos inocuos que se rechazan, si acaso, despues de autorizar)
METODOS = {
    "orden_listar_pendientes": ("condo.orden_borrado", "listar_pendientes", ()),
    "orden_marcar_resultado": ("condo.orden_borrado", "marcar_resultado", (0, "fallida")),
    "orden_reaplicar_desde_libro": ("condo.orden_borrado", "reaplicar_desde_libro", ([],)),
    "bot_clip_listar_confirmadas_sin_copia": ("condo.incidencia", "listar_confirmadas_sin_copia", ()),
    "bot_clip_recibir_clip": ("condo.incidencia", "recibir_clip", ({},)),
    "bot_clip_marcar_copia_irrecuperable": ("condo.incidencia", "marcar_copia_irrecuperable", (0, "no_valido")),
}
PARAMS = {"listar_pendientes": (), "marcar_resultado": ("orden_id", "resultado"), "reaplicar_desde_libro": ("entradas",),
          "listar_confirmadas_sin_copia": (), "recibir_clip": ("vals",), "marcar_copia_irrecuperable": ("incidencia_id", "motivo")}


def carga_matriz(ruta=RUTA):
    import yaml        # sin PyYAML la prueba falla: la matriz no se salta en silencio
    with open(ruta, encoding="utf-8") as f:
        return yaml.safe_load(f)


def compara(matriz, real):
    """Devuelve la lista de celdas cuyo valor esperado difiere del medido (pendiente y fuera_de_odoo se comparan aparte)."""
    dif = []
    for rec, d in matriz["recursos"].items():
        for via, celdas in d["vias"].items():
            for rol, esperado in celdas.items():
                if esperado == "pendiente":
                    continue
                if real.get((rec, via, rol)) != esperado:
                    dif.append((rec, via, rol, esperado, real.get((rec, via, rol))))
    return dif


@tagged("post_install", "-at_install")
class TestMatrizRoles(CondoHttpCase):
    def setUp(self):
        super().setUp()
        b64 = base64.b64encode(FOTO).decode()
        self.inc_n, _ = self.crea(foto=b64)
        self.inc_c, _ = self.crea(foto=b64)
        self.inc_c.vivienda_id = self.vivienda
        self.inc_c.with_user(self.revisor).action_confirmar()
        self.ev_n, self.ev_c = self.inc_n.evidencia_ids, self.inc_c.evidencia_ids
        self.clip = self.env["condo.evidencia"].sudo().create({"incidencia_id": self.inc_c.id, "tipo": "clip", "datos": base64.b64encode(CLIP)})
        Acc = self.env["condo.registro_acceso"].sudo()
        self.acc_propio = Acc.create({"camara": "camT", "fecha_hora": "2031-03-02 10:00:00", "sentido": "entrada", "partner_id": self.residente.partner_id.id})
        self.acc_ajeno = Acc.create({"camara": "camT", "fecha_hora": "2031-03-02 10:05:00", "sentido": "entrada"})
        self.zona = self.regla.zona_id
        # fixtures de la pasada final (Ola 5): una orden y una imagen de referencia sintetica
        self.orden = self.env["condo.orden_borrado"].sudo().create({"incidencia_id": self.inc_n.id, "motivo": "descartada", "evidencia_ref": "t311-ref"})
        cons = self.env["condo.consentimiento"].sudo().create({"partner_id": self.residente.partner_id.id})
        self.imagen = self.env["condo.imagen_referencia"].sudo().create({
            "consentimiento_id": cons.id, "nombre": "t311.bin", "datos": base64.b64encode(b"IMAGEN-REFERENCIA-SINTETICA|t311|" + b"0" * 16).decode()})

    # ---------- medicion de cada celda ----------
    def _si(self, f):
        try:
            with self.env.cr.savepoint():
                return "si" if f() else "no"
        except (AccessError, UserError, ValidationError, ValueError, KeyError, AttributeError, TypeError):
            return "no"

    def _entrega(self, valor):
        s = repr(valor).encode("latin-1", "replace") if not isinstance(valor, (bytes, str)) else (valor if isinstance(valor, bytes) else valor.encode())
        return MARCA in s or base64.b64encode(FOTO)[:60] in s or CLIP[:20] in s or base64.b64encode(CLIP)[:20] in s

    def _decidible(self):
        inc, _ = self.crea()
        inc.vivienda_id = self.vivienda
        inc.with_user(self.revisor).action_abrir()
        return inc

    def mide(self, recurso, via, rol):
        u = self.perfiles[rol]
        ev = {"foto_nueva": self.ev_n, "foto_confirmada": self.ev_c, "clip": self.clip}.get(recurso)
        if recurso == "video_en_vivo":
            return "fuera_de_odoo" if not self._odoo_ofrece_video() else "si"
        if recurso in ("foto_nueva", "foto_confirmada", "clip"):
            if via == "orm":
                return self._si(lambda: self._entrega(ev.with_user(u).read(["datos"])))
            if via == "json2":
                cod, txt = self.json2(rol, "condo.evidencia", "read", {"ids": [ev.id], "fields": ["datos"]})
                return "si" if cod == 200 and self._entrega(txt) else "no"
            if via == "controlador":
                self.entra(rol)
                if recurso == "clip":
                    r = self.url_open("/condo/evidencia/%d/clip" % self.inc_c.id, allow_redirects=False)
                    return "si" if r.status_code == 200 and CLIP[:20] in r.content else "no"
                r = self.url_open("/condo/evidencia/%d/foto" % ev.id, allow_redirects=False)
                return "si" if r.status_code == 200 and MARCA in r.content else "no"
        if recurso in ("metadatos_incidencia_nueva", "metadatos_incidencia_confirmada"):
            inc = self.inc_n if recurso.endswith("nueva") else self.inc_c
            if via == "orm":
                return self._si(lambda: inc.with_user(u).read(["name", "estado"]))
            cod, txt = self.json2(rol, "condo.incidencia", "read", {"ids": [inc.id], "fields": ["name", "estado"]})
            return "si" if cod == 200 and "estado" in txt else "no"
        if recurso == "decidir_incidencia":
            inc = self._decidible()
            if via == "orm":
                return self._si(lambda: inc.with_user(u).action_confirmar() is not None and inc.estado == "confirmada")
            cod, _ = self.json2(rol, "condo.incidencia", "action_confirmar", {"ids": [inc.id]})
            inc.invalidate_recordset()
            return "si" if cod == 200 and inc.estado == "confirmada" else "no"
        if recurso in ("accesos_propio", "accesos_ajeno"):
            a = self.acc_propio if recurso.endswith("propio") else self.acc_ajeno
            if via == "orm":
                return self._si(lambda: a.with_user(u).read(["camara"]))
            cod, txt = self.json2(rol, "condo.registro_acceso", "read", {"ids": [a.id], "fields": ["camara"]})
            return "si" if cod == 200 and "camT" in txt else "no"
        if recurso == "accesos_conteo":
            modelos = ("condo.acceso_conteo_dia", "condo.acceso_conteo_sentido", "condo.acceso_conteo_camara")
            if via == "orm":
                return self._si(lambda: all(self.env[m].with_user(u).search_read([], ["total"]) is not None for m in modelos))
            cods = [self.json2(rol, m, "search_read", {"domain": [], "fields": ["total"]})[0] for m in modelos]
            return "si" if all(c == 200 for c in cods) else "no"
        if recurso == "configuracion_modificar":
            if via == "orm":
                return self._si(lambda: self.zona.with_user(u).write({"finalidad": "cambiada por la matriz"}) is not None
                                and self.zona.finalidad == "cambiada por la matriz")
            self.zona.invalidate_recordset()
            cod, _ = self.json2(rol, "condo.zona", "write", {"ids": [self.zona.id], "vals": {"finalidad": "cambiada por json2"}})
            self.zona.invalidate_recordset()
            return "si" if cod == 200 and self.zona.finalidad == "cambiada por json2" else "no"
        if recurso == "configuracion_leer":
            if via == "orm":
                return self._si(lambda: self.zona.with_user(u).read(["name"]))
            cod, txt = self.json2(rol, "condo.zona", "read", {"ids": [self.zona.id], "fields": ["name"]})
            return "si" if cod == 200 and "name" in txt else "no"
        if recurso == "bitacora_leer":
            self.env["condo.bitacora_consulta"].sudo().registrar(self.revisor.id, "condo.evidencia", self.ev_n.id, "foto", "permitido", "/m")
            if via == "orm":
                return self._si(lambda: self.env["condo.bitacora_consulta"].with_user(u).search_count([]) >= 0)
            cod, _ = self.json2(rol, "condo.bitacora_consulta", "search_read", {"domain": [], "fields": ["ruta"], "limit": 1})
            return "si" if cod == 200 else "no"
        if recurso == "bitacora_escribir":
            vals = {"usuario_id": u.id, "tipo": "foto", "resultado": "permitido", "ruta": "/falsa-matriz"}
            if via == "orm":
                return self._si(lambda: self.env["condo.bitacora_consulta"].with_user(u).create(vals))
            cod, _ = self.json2(rol, "condo.bitacora_consulta", "create", {"vals_list": [vals]})
            return "si" if cod == 200 else "no"
        if recurso in METODOS:
            return self._mide_metodo(recurso, via, rol, u)
        if recurso == "orden_borrado_leer":
            if via == "orm":
                return self._si(lambda: self.orden.with_user(u).read(["evidencia_ref", "estado"]))
            cod, txt = self.json2(rol, "condo.orden_borrado", "read", {"ids": [self.orden.id], "fields": ["evidencia_ref"]})
            return "si" if cod == 200 and "t311-ref" in txt else "no"
        if recurso == "orden_borrado_escribir":
            vals = {"incidencia_id": self.inc_c.id, "motivo": "archivada", "evidencia_ref": "t311-falsa"}
            if via == "orm":
                return self._si(lambda: self.env["condo.orden_borrado"].with_user(u).create(vals)
                                or self.orden.with_user(u).write({"estado": "ejecutada"}))
            c1, _ = self.json2(rol, "condo.orden_borrado", "create", {"vals_list": [vals]})
            c2, _ = self.json2(rol, "condo.orden_borrado", "write", {"ids": [self.orden.id], "vals": {"estado": "ejecutada"}})
            self.orden.invalidate_recordset()
            return "si" if (c1 == 200 or c2 == 200 or self.orden.estado == "ejecutada") else "no"
        if recurso == "imagen_referencia_metadatos":
            if via == "orm":
                return self._si(lambda: self.imagen.with_user(u).read(["nombre", "tamano"]))
            cod, txt = self.json2(rol, "condo.imagen_referencia", "read", {"ids": [self.imagen.id], "fields": ["nombre", "tamano"]})
            return "si" if cod == 200 and "t311.bin" in txt else "no"
        if recurso == "imagen_referencia_bytes":
            if via == "orm":
                return self._si(lambda: b"IMAGEN-REFERENCIA" in repr(self.imagen.with_user(u).read(["datos"])).encode()
                                or base64.b64encode(b"IMAGEN-REFERENCIA-SINTETICA")[:20] in repr(self.imagen.with_user(u).read(["datos"])).encode())
            cod, txt = self.json2(rol, "condo.imagen_referencia", "read", {"ids": [self.imagen.id], "fields": ["datos"]})
            return "si" if cod == 200 and base64.b64encode(b"IMAGEN-REFERENCIA-SINTETICA")[:20].decode() in txt else "no"
        if recurso == "imagen_referencia_escribir":
            vals = {"consentimiento_id": self.imagen.consentimiento_id.id, "nombre": "t311-falsa.bin",
                    "datos": base64.b64encode(b"IMAGEN-REFERENCIA-SINTETICA|falsa").decode()}
            if via == "orm":
                return self._si(lambda: self.env["condo.imagen_referencia"].with_user(u).create(vals))
            cod, _ = self.json2(rol, "condo.imagen_referencia", "create", {"vals_list": [vals]})
            return "si" if cod == 200 else "no"
        raise AssertionError("recurso/via sin medicion: %s %s" % (recurso, via))

    def _mide_metodo(self, recurso, via, rol, u):
        """Metodos del bot: 'si' = supera la comprobacion de usuario de servicio (un AccessError/403 es 'no'; cualquier otro resultado,
        incluido un cuerpo invalido rechazado DESPUES de esa comprobacion, es 'si'). Los cuerpos son inocuos: sin efecto."""
        modelo, metodo, args = METODOS[recurso]
        if via == "orm":
            try:
                with self.env.cr.savepoint():
                    getattr(self.env[modelo].with_user(u), metodo)(*args)
                return "si"
            except AccessError:
                return "no"
            except Exception:      # noqa: BLE001 - rechazo de contenido posterior a la autorizacion
                return "si"
        cod, _ = self.json2(rol, modelo, metodo, dict(zip(PARAMS[metodo], args)))
        return "no" if cod in (401, 403) else "si"


    def _odoo_ofrece_video(self):
        modelos = self.env["ir.model"].sudo().search([("model", "like", "condo.")]).mapped("model")
        rutas = [str(r.rule) for r in self.env["ir.http"]._get_routing_map().iter_rules() if "/condo" in str(r.rule)] \
            if hasattr(self.env["ir.http"], "_get_routing_map") else []
        return any(any(p in x for p in ("video", "stream", "vivo", "live")) for x in modelos + rutas)

    def mide_todo(self, matriz):
        real = {}
        for rec, d in matriz["recursos"].items():
            for via, celdas in d["vias"].items():
                for rol in celdas:
                    real[(rec, via, rol)] = self.mide(rec, via, rol)
        return real

    # ---------- las pruebas ----------
    def test_00_la_matriz_esta_completa_y_es_del_anexo_b(self):
        m = carga_matriz()
        for rec in ("video_en_vivo", "foto_nueva", "foto_confirmada", "clip", "accesos_propio", "configuracion_modificar"):
            self.assertIn(rec, m["recursos"], "falta el recurso del Anexo B: %s" % rec)
        for rec, d in m["recursos"].items():
            self.assertIn(d["fuente"], ("anexo_B", "implementacion"))
            for via, celdas in d["vias"].items():
                self.assertEqual(sorted(celdas), sorted(ROLES), "%s/%s no define los seis roles" % (rec, via))
                for v in celdas.values():
                    self.assertIn(v, ("si", "no", "pendiente", "fuera_de_odoo"), "valor no permitido en %s/%s: %r" % (rec, via, v))
        for rec in ("foto_nueva", "foto_confirmada", "clip"):
            self.assertEqual(sorted(m["recursos"][rec]["vias"]), ["controlador", "json2", "orm"])
        # Anexo B, Tabla 3: celdas escritas a mano (no se infieren del codigo)
        v = m["recursos"]
        self.assertEqual(v["foto_confirmada"]["vias"]["controlador"]["consulta"], "si")        # Consulta: solo confirmadas
        self.assertEqual(v["foto_nueva"]["vias"]["controlador"]["consulta"], "no")
        self.assertEqual(v["foto_nueva"]["vias"]["controlador"]["admin"], "no")                # Admin no ve foto
        self.assertEqual(v["foto_nueva"]["vias"]["controlador"]["residente"], "no")
        self.assertEqual(v["accesos_propio"]["vias"]["orm"]["revisor"], "no")                  # Revisor no ve accesos
        self.assertEqual(v["configuracion_modificar"]["vias"]["orm"]["admin"], "si")
        c = v["clip"]["vias"]["controlador"]               # clip (T3.3): Revisor si, Consulta solo confirmadas, el resto no
        self.assertEqual(c, {"admin": "no", "revisor": "si", "consulta": "si", "residente": "no", "bot": "no", "sin_rol": "no"})

    def test_10_cada_celda_coincide_con_el_sistema(self):
        m = carga_matriz()
        real = self.mide_todo(m)
        dif = compara(m, real)
        pend = [(r, v, rol) for r, d in m["recursos"].items() for v, c in d["vias"].items() for rol, e in c.items() if e == "pendiente"]
        total = sum(len(c) for d in m["recursos"].values() for c in d["vias"].values())
        _logger.info("MATRIZ: %d celdas, %d medidas, %d pendientes, %d diferencias", total, total - len(pend), len(pend), len(dif))
        self.assertEqual(dif, [], "celdas que NO coinciden (recurso, via, rol, esperado, medido):\n%s" % "\n".join(map(str, dif)))
        self.assertEqual(pend, [], "ya no queda ninguna celda pendiente: las 6 del clip por controlador (T3.3) se miden")

    def test_20_mutacion_alterar_cualquier_celda_hace_fallar(self):
        m = carga_matriz()
        real = self.mide_todo(m)
        self.assertEqual(compara(m, real), [])
        n = 0
        for rec, d in m["recursos"].items():
            for via, celdas in d["vias"].items():
                for rol, esperado in celdas.items():
                    if esperado == "pendiente":
                        continue
                    alterada = copy.deepcopy(m)
                    alterada["recursos"][rec]["vias"][via][rol] = "no" if esperado != "no" else "si"
                    dif = compara(alterada, real)
                    self.assertEqual([x[:3] for x in dif], [(rec, via, rol)], "alterar %s/%s/%s no hizo fallar exactamente esa celda" % (rec, via, rol))
                    n += 1
        _logger.info("MATRIZ mutacion: %d celdas alteradas, las %d hicieron fallar la comparacion", n, n)
        self.assertGreater(n, 100)

    def test_30_la_medicion_detecta_un_hueco_real(self):
        """Prueba de la medicion (no solo de la comparacion): si el Administrador se asignara el grupo de binarios, la celda
        foto/orm del admin pasaria a 'si' (la prueba lo vera)."""
        g = self.env.ref("condo_incidencias.condo_binario").sudo()
        self.admin.sudo().group_ids = [(4, g.id)]
        self.env.invalidate_all()
        self.assertEqual(self.mide("foto_nueva", "orm", "admin"), "si", "con condo_binario el admin SI lee: la medicion debe verlo")
        self.assertEqual(self.mide("foto_confirmada", "orm", "admin"), "si")
