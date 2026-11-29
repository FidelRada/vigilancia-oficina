"""S3 y R-1 (cierre de la Fase 3): la evidencia purgada por plazo o vencimiento NO vuelve a Odoo aunque el original siga en el origen
(DELETE fallando o Frigate caido). Datos propios con prefijo t3s3-; todo se revierte al terminar."""
from datetime import timedelta

from odoo import fields
from odoo.tests.common import tagged
from werkzeug.exceptions import Conflict

from .comun import CondoCase
from .test_clip_copia import CLIP, vals_de


@tagged("post_install", "-at_install")
class TestEvidenciaVencidaNoResucita(CondoCase):
    def setUp(self):
        super().setUp()
        self.I = self.env["condo.incidencia"]
        self.Ord = self.env["condo.orden_borrado"].sudo()

    def confirmada_con_clip_vencida(self):
        inc, _ = self.crea(frigate_id="t3s3-conf-%d" % (self._n + 5000), foto=self.foto_b64(), tiene_clip=True)
        inc.sudo().vivienda_id = self.vivienda
        inc.with_user(self.revisor).action_confirmar()
        self.I.with_user(self.bot).recibir_clip(vals_de(inc))          # copia hecha; orden `confirmada` pendiente (el DELETE del origen falla)
        inc.evidencia_ids.sudo().write({"fecha_alta": fields.Datetime.now() - timedelta(days=90, minutes=1)})
        self.I.sudo().with_env(self.env(su=True))._cron_conservacion()
        inc.invalidate_recordset()
        return inc

    def test_s3_la_vencida_no_se_lista_ni_se_acepta_de_nuevo(self):
        inc = self.confirmada_con_clip_vencida()
        self.assertFalse(inc.evidencia_ids, "el cron purgo la evidencia")
        self.assertTrue(self.Ord.search([("incidencia_id", "=", inc.id), ("motivo", "=", "vencida")]))
        self.assertTrue(inc.tiene_clip, "el origen sigue diciendo que tiene clip (el DELETE nunca se cumplio)")
        self.assertNotIn(inc.id, [x["id"] for x in self.I.with_user(self.bot).listar_confirmadas_sin_copia()])
        with self.assertRaises(Conflict):
            self.I.with_user(self.bot).recibir_clip(vals_de(inc))
        self.assertFalse(inc.evidencia_ids)

    def test_s3_otra_confirmada_vigente_sigue_listandose(self):
        inc = self.confirmada_con_clip_vencida()
        otra, _ = self.crea(frigate_id="t3s3-ok-%d" % (self._n + 6000), tiene_clip=True)
        otra.sudo().vivienda_id = self.vivienda
        otra.with_user(self.revisor).action_confirmar()
        ids = [x["id"] for x in self.I.with_user(self.bot).listar_confirmadas_sin_copia()]
        self.assertIn(otra.id, ids)
        self.assertNotIn(inc.id, ids)
        self.I.with_user(self.bot).recibir_clip(vals_de(otra))
        self.assertTrue(otra.evidencia_ids.filtered(lambda e: e.tipo == "clip"))

    def test_s3_purgada_por_plazo_tampoco_se_copia_al_confirmar(self):
        inc, _ = self.crea(frigate_id="t3s3-plazo-%d" % (self._n + 7000), foto=self.foto_b64(), tiene_clip=True)
        inc.evidencia_ids.sudo().write({"fecha_alta": fields.Datetime.now() - timedelta(days=3, minutes=1)})
        self.I.sudo().with_env(self.env(su=True))._cron_conservacion()
        self.assertTrue(self.Ord.search([("incidencia_id", "=", inc.id), ("motivo", "=", "plazo")]))
        inc.sudo().vivienda_id = self.vivienda
        inc.with_user(self.revisor).action_confirmar()
        self.assertNotIn(inc.id, [x["id"] for x in self.I.with_user(self.bot).listar_confirmadas_sin_copia()])
        with self.assertRaises(Conflict):
            self.I.with_user(self.bot).recibir_clip(vals_de(inc))

    def test_r1_la_foto_de_una_abierta_purgada_por_plazo_no_reaparece_al_reintentar(self):
        inc, v = self.crea(frigate_id="t3s3-foto-%d" % (self._n + 8000), foto=self.foto_b64())
        inc.evidencia_ids.sudo().write({"fecha_alta": fields.Datetime.now() - timedelta(days=3, minutes=1)})
        self.I.sudo().with_env(self.env(su=True))._cron_conservacion()
        self.assertFalse(inc.evidencia_ids)
        v2 = dict(v, foto=self.foto_b64())
        self.I.with_user(self.bot).recibir_evento(v2)           # reintento del conector con la foto que aun tiene el origen
        inc.invalidate_recordset()
        self.assertFalse(inc.evidencia_ids, "la foto purgada por plazo no resucita")
        self.assertTrue(inc.sin_foto)
