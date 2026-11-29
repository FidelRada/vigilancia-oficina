"""T3.4 (PT-RF-30, PT-RES-09, R16): `listar_confirmadas_sin_copia` y `recibir_clip(vals)`, solo para el usuario de servicio. Solo una incidencia
`confirmada` y sin clip recibe la copia; tamano, sha256, base64 y `frigate_id` se validan; la orden de borrado `confirmada` del original se
crea en la MISMA transaccion que guarda el clip (D1)."""
import base64
import hashlib

from odoo.exceptions import AccessError
from odoo.tests.common import tagged

from .comun import CondoCase

CLIP = b"\x00\x00\x00\x18ftypmp42CLIP-SINTETICO-T34" + b"\x00" * 300


def vals_de(inc, datos=CLIP, **kw):
    v = {"incidencia_id": inc.id, "frigate_id": inc.frigate_id, "mime": "video/mp4", "nombre": inc.frigate_id + ".mp4", "tamano": len(datos),
         "sha256": hashlib.sha256(datos).hexdigest(), "recortado": False, "datos": base64.b64encode(datos).decode()}
    v.update(kw)
    return v


@tagged("post_install", "-at_install")
class TestCopiaClip(CondoCase):
    def setUp(self):
        super().setUp()
        self.I = self.env["condo.incidencia"]
        self.inc, _ = self.crea(tiene_clip=True)
        self.inc.vivienda_id = self.vivienda
        self.inc.with_user(self.revisor).action_confirmar()

    def recibe(self, v, user=None):
        return self.I.with_user(user or self.bot).recibir_clip(v)

    def codigo(self, v, user=None):
        """Devuelve (codigo HTTP que veria el conector) segun la excepcion."""
        from werkzeug.exceptions import HTTPException
        try:
            self.recibe(v, user)
            return 200
        except HTTPException as e:
            return e.code
        except AccessError:
            return 403
        except Exception:     # noqa: BLE001 - UserError y similares (422)
            return 422

    # ---------- listado ----------
    def test_listado_devuelve_id_y_frigate_id_solo_de_confirmadas_con_clip_y_sin_copia(self):
        otra, _ = self.crea(tiene_clip=True)                    # nueva: no se lista
        sin, _ = self.crea(tiene_clip=False)                    # confirmada pero el origen no tiene clip
        sin.vivienda_id = self.vivienda
        sin.with_user(self.revisor).action_confirmar()
        r = self.I.with_user(self.bot).listar_confirmadas_sin_copia()
        self.assertIn({"id": self.inc.id, "frigate_id": self.inc.frigate_id}, r)
        self.assertNotIn(otra.id, [x["id"] for x in r])
        self.assertNotIn(sin.id, [x["id"] for x in r])
        self.assertTrue(all(set(x) == {"id", "frigate_id"} for x in r))

    def test_listado_no_incluye_las_que_ya_tienen_copia(self):
        self.recibe(vals_de(self.inc))
        self.assertNotIn(self.inc.id, [x["id"] for x in self.I.with_user(self.bot).listar_confirmadas_sin_copia()])

    def test_solo_el_servicio_usa_los_metodos(self):
        for u in (self.revisor, self.consulta, self.residente, self.sin_rol, self.admin):
            with self.assertRaises(AccessError, msg=u.login):
                self.I.with_user(u).listar_confirmadas_sin_copia()
            self.assertEqual(self.codigo(vals_de(self.inc), u), 403, u.login)
        self.assertFalse(self.inc.evidencia_ids.filtered(lambda e: e.tipo == "clip"))

    # ---------- recepcion feliz y atomica ----------
    def test_recibir_clip_guarda_la_copia_y_crea_la_orden_en_la_misma_transaccion(self):
        r = self.recibe(vals_de(self.inc))
        self.assertTrue(r)
        clip = self.inc.evidencia_ids.filtered(lambda e: e.tipo == "clip")
        self.assertEqual(len(clip), 1)
        self.assertEqual(base64.b64decode(clip.sudo().datos), CLIP)
        self.assertEqual(clip.tamano, len(CLIP))
        o = self.env["condo.orden_borrado"].sudo().search([("incidencia_id", "=", self.inc.id)])
        self.assertEqual((o.motivo, o.estado, o.evidencia_ref), ("confirmada", "pendiente", self.inc.frigate_id))
        self.assertTrue(self.inc.tiene_clip)

    def test_si_falla_la_orden_no_queda_el_clip(self):
        """Atomicidad: la copia y la orden van juntas; sin orden no hay clip (el original no se borra sin copia, ni al reves)."""
        from unittest import mock
        with mock.patch("odoo.addons.condo_incidencias.models.orden_borrado.CondoOrdenBorrado._crea_orden_para", side_effect=RuntimeError("x")):
            with self.assertRaises(RuntimeError), self.cr.savepoint():
                self.recibe(vals_de(self.inc))
        self.assertFalse(self.inc.evidencia_ids.filtered(lambda e: e.tipo == "clip"))
        self.assertFalse(self.env["condo.orden_borrado"].sudo().search([("incidencia_id", "=", self.inc.id)]))

    # ---------- rechazos ----------
    def test_incidencia_no_confirmada_409_y_sin_efectos(self):
        for est in ("nueva", "descartada", "archivada"):
            inc, _ = self.crea(tiene_clip=True)
            if est == "descartada":
                inc.with_user(self.revisor).action_descartar()
            elif est == "archivada":
                inc.sudo().write({"estado": "escalada"})
                inc.sudo().write({"estado": "archivada_sin_revisar"})
            self.assertEqual(self.codigo(vals_de(inc)), 409, est)
            self.assertFalse(inc.evidencia_ids.filtered(lambda e: e.tipo == "clip"), est)
            self.assertFalse(self.env["condo.orden_borrado"].sudo().search([("incidencia_id", "=", inc.id), ("motivo", "=", "confirmada")]), est)

    def test_repetido_o_con_clip_previo_409_y_no_se_reemplaza(self):
        self.recibe(vals_de(self.inc))
        nuevo = CLIP + b"OTRO"
        self.assertEqual(self.codigo(vals_de(self.inc, datos=nuevo)), 409)
        clip = self.inc.evidencia_ids.filtered(lambda e: e.tipo == "clip")
        self.assertEqual(len(clip), 1)
        self.assertEqual(base64.b64decode(clip.sudo().datos), CLIP)
        self.assertEqual(self.env["condo.orden_borrado"].sudo().search_count([("incidencia_id", "=", self.inc.id)]), 1)

    def test_validaciones_400(self):
        malos = {
            "sha256 falso": vals_de(self.inc, sha256="0" * 64),
            "sha256 no hex": vals_de(self.inc, sha256="z" * 64),
            "tamano distinto": vals_de(self.inc, tamano=len(CLIP) + 1),
            "tamano negativo": vals_de(self.inc, tamano=-1),
            "tamano bool": vals_de(self.inc, tamano=True),
            "base64 invalido": dict(vals_de(self.inc), datos="no es base64 ¡¡"),
            "datos no texto": dict(vals_de(self.inc), datos=12345),
            "mime ajeno": vals_de(self.inc, mime="text/html"),
            "frigate_id ajeno": vals_de(self.inc, frigate_id="otro-evento-1"),
            "incidencia no entero": vals_de(self.inc, incidencia_id="1"),
            "incidencia bool": vals_de(self.inc, incidencia_id=True),
            "recortado no bool": vals_de(self.inc, recortado="si"),
            "nombre con ruta": vals_de(self.inc, nombre="../../etc/passwd"),
            "nombre largo": vals_de(self.inc, nombre="a" * 300),
            "clave extra": vals_de(self.inc, estado="confirmada"),
            "falta clave": {k: v for k, v in vals_de(self.inc).items() if k != "sha256"},
            "vals lista": [1, 2],
            "vals None": None,
            "vacio": dict(vals_de(self.inc, datos=b""), datos="", tamano=0),
        }
        for nombre, v in malos.items():
            self.assertEqual(self.codigo(v), 400, nombre)
            self.assertFalse(self.inc.evidencia_ids.filtered(lambda e: e.tipo == "clip"), nombre)
        self.assertEqual(self.env["condo.orden_borrado"].sudo().search_count([("incidencia_id", "=", self.inc.id)]), 0)

    def test_incidencia_inexistente_404(self):
        self.assertEqual(self.codigo(vals_de(self.inc, incidencia_id=99999999)), 404)

    def test_sobre_el_limite_se_rechaza_sin_caer(self):
        self.env["ir.config_parameter"].sudo().set_param("condo.clip_max_mb", "0.0001")      # ~104 bytes
        self.assertEqual(self.codigo(vals_de(self.inc)), 413)
        self.assertFalse(self.inc.evidencia_ids.filtered(lambda e: e.tipo == "clip"))

    def test_recortado_se_registra_y_se_acepta(self):
        self.recibe(vals_de(self.inc, recortado=True))
        self.assertTrue(self.inc.evidencia_ids.filtered(lambda e: e.tipo == "clip").recortado)

    def test_contexto_del_cliente_no_cambia_nada(self):
        v = vals_de(self.inc)
        self.I.with_user(self.bot).with_context(default_estado="nueva", active_test=False, default_tipo="foto").recibir_clip(v)
        clip = self.inc.evidencia_ids
        self.assertEqual(clip.filtered(lambda e: e.tipo == "clip").mapped("tipo"), ["clip"])
        self.assertEqual(self.inc.estado, "confirmada")

    def test_el_bot_no_lee_el_binario_ni_la_orden_ni_crea_evidencia_por_orm(self):
        self.recibe(vals_de(self.inc))
        clip = self.inc.evidencia_ids.filtered(lambda e: e.tipo == "clip")
        with self.assertRaises(AccessError):
            clip.with_user(self.bot).datos
        with self.assertRaises(AccessError):
            self.env["condo.evidencia"].with_user(self.bot).create({"incidencia_id": self.inc.id, "tipo": "clip"})
