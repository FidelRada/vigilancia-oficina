from datetime import timedelta
from unittest.mock import patch

from odoo import fields
from odoo.exceptions import AccessError, UserError
from odoo.tests.common import tagged

from .comun import CondoCase


@tagged("post_install", "-at_install")
class TestOrdenes(CondoCase):
    """T3.5: descartar, archivar y vencer crean la orden de borrado (y borran la evidencia de Odoo) en la misma transaccion."""

    def setUp(self):
        super().setUp()
        self.Inc = self.env["condo.incidencia"]
        self.Ord = self.env["condo.orden_borrado"]

    def ordenes(self, inc):
        return self.Ord.sudo().search([("incidencia_id", "=", inc.id)])

    def _vence2(self, inc):
        inc.sudo().write({"estado": "escalada", "fecha_vencimiento_2": fields.Datetime.now() - timedelta(seconds=1)})

    def test_descartar_borra_evidencia_y_crea_orden(self):  # N4
        inc, v = self.crea(foto=self.foto_b64())
        self.assertEqual(len(inc.evidencia_ids), 1)
        inc.with_user(self.revisor).action_descartar()
        self.assertEqual(inc.estado, "descartada")
        self.assertFalse(self.env["condo.evidencia"].sudo().search([("incidencia_id", "=", inc.id)]), "la evidencia sigue en Odoo")
        o = self.ordenes(inc)
        self.assertEqual(len(o), 1)
        self.assertEqual((o.motivo, o.estado, o.evidencia_ref), ("descartada", "pendiente", v["frigate_id"]))
        self.assertTrue(inc.sin_foto)

    def test_descartar_sin_foto_tambien_crea_orden(self):
        inc, _ = self.crea(tiene_foto=False)
        inc.with_user(self.revisor).action_descartar()
        self.assertEqual(self.ordenes(inc).motivo, "descartada")

    def test_archivar_crea_orden_y_deja_metadatos(self):  # A4
        inc, v = self.crea(foto=self.foto_b64())
        self._vence2(inc)
        self.Inc._cron_escalar_y_archivar()
        self.assertEqual(inc.estado, "archivada_sin_revisar")
        self.assertFalse(inc.evidencia_ids)
        o = self.ordenes(inc)
        self.assertEqual((o.motivo, o.estado, o.evidencia_ref), ("archivada", "pendiente", v["frigate_id"]))
        # metadatos minimos conservados
        self.assertEqual((inc.frigate_id, inc.camara, inc.etiqueta), (v["frigate_id"], "cam1", "person"))
        self.assertTrue(inc.fecha_archivo)

    def test_confirmar_no_crea_orden(self):
        inc, _ = self.crea(foto=self.foto_b64())
        inc.sudo().vivienda_id = self.vivienda
        inc.with_user(self.revisor).action_confirmar()
        self.assertFalse(self.ordenes(inc))
        self.assertEqual(len(inc.evidencia_ids), 1)

    def test_orden_preexistente_no_aborta_el_lote(self):  # R7
        incs = [self.crea(foto=self.foto_b64())[0] for _ in range(5)]
        for i in incs:
            self._vence2(i)
        self.Ord.sudo().create({"incidencia_id": incs[2].id, "motivo": "archivada", "evidencia_ref": "previa", "estado": "ejecutada"})
        self.Inc._cron_escalar_y_archivar()
        for i in incs:
            self.assertEqual(i.estado, "archivada_sin_revisar")
            self.assertFalse(i.evidencia_ids)
            self.assertEqual(len(self.ordenes(i)), 1)
        self.assertEqual(self.ordenes(incs[2]).estado, "ejecutada", "no se reabre ni duplica una orden previa")

    def test_fallo_en_una_incidencia_no_aborta_las_demas(self):  # savepoint por incidencia
        a, b, c = [self.crea(foto=self.foto_b64())[0] for _ in range(3)]
        for i in (a, b, c):
            self._vence2(i)
        original = type(self.Ord)._crea_orden_para

        def falla(modelo, inc, motivo):
            if inc.id == b.id:
                raise UserError("fallo simulado")
            return original(modelo, inc, motivo)

        with patch.object(type(self.Ord), "_crea_orden_para", falla):
            self.Inc._cron_escalar_y_archivar()
        self.assertEqual((a.estado, c.estado), ("archivada_sin_revisar", "archivada_sin_revisar"))
        self.assertTrue(self.ordenes(a) and self.ordenes(c))
        self.assertEqual(b.estado, "escalada", "la incidencia con fallo queda intacta (con su evidencia) para el siguiente ciclo")
        self.assertEqual(len(b.evidencia_ids), 1)
        self.assertFalse(self.ordenes(b))

    def test_idempotente_por_incidencia_y_motivo(self):
        inc, _ = self.crea()
        o1 = self.Ord._crea_orden_para(inc, "plazo")
        o2 = self.Ord._crea_orden_para(inc, "plazo")
        self.assertEqual(o1, o2)
        o3 = self.Ord._crea_orden_para(inc, "vencida")
        self.assertNotEqual(o1, o3)
        self.assertEqual(len(self.ordenes(inc)), 2)

    def test_evidencia_ref_con_id_no_valido_no_viaja(self):
        inc, _ = self.crea(frigate_id="../control/x")
        o = self.Ord._crea_orden_para(inc, "plazo")
        self.assertFalse(o.evidencia_ref)

    def test_metadatos_no_borra_con_ordenes_vivas(self):  # R8
        self.env["ir.config_parameter"].sudo().set_param("condo.metadatos_plazo_dias", "1")
        vivas = {}
        for est in ("pendiente", "fallida", "ejecutada"):
            inc, _ = self.crea(foto=self.foto_b64())
            self._vence2(inc)
            self.Inc._cron_escalar_y_archivar()
            inc.sudo().fecha_archivo = fields.Datetime.now() - timedelta(days=5)
            self.ordenes(inc).write({"estado": est})
            vivas[est] = inc
        ids = {k: v.id for k, v in vivas.items()}
        self.Inc._cron_metadatos()
        existe = {k: bool(self.Inc.sudo().browse(i).exists()) for k, i in ids.items()}
        self.assertEqual(existe, {"pendiente": True, "fallida": True, "ejecutada": False})

    def test_listar_pendientes_para_el_bot(self):
        inc, v = self.crea(foto=self.foto_b64())
        inc.with_user(self.revisor).action_descartar()
        r = self.Ord.with_user(self.bot).listar_pendientes()
        mias = [x for x in r if x["incidencia_id"][0] == inc.id]
        self.assertEqual(len(mias), 1)
        self.assertEqual(mias[0]["evidencia_ref"], v["frigate_id"])
        with self.assertRaises(AccessError):
            self.Ord.with_user(self.revisor).listar_pendientes()

    def test_r3_el_administrador_tecnico_no_cierra_ordenes_ni_las_lista(self):
        inc, _ = self.crea(foto=self.foto_b64())
        inc.with_user(self.revisor).action_descartar()
        o = self.Ord.sudo().search([("incidencia_id", "=", inc.id)])
        with self.assertRaises(AccessError):
            self.Ord.with_user(self.admin).listar_pendientes()
        with self.assertRaises(AccessError):
            self.Ord.with_user(self.admin).marcar_resultado(o.id, "ejecutada")
        self.assertEqual((o.estado, o.intentos), ("pendiente", 0))

    def test_reintento_de_fallidas_con_tope_y_alerta(self):
        self.env["ir.config_parameter"].sudo().set_param("condo.borrado_rondas_max", "2")
        inc, _ = self.crea(foto=self.foto_b64())
        inc.with_user(self.revisor).action_descartar()
        o = self.ordenes(inc)
        alertas0 = self.env["condo.alerta"].sudo().search_count([])
        for ronda in (1, 2):
            self.Ord.with_user(self.bot).marcar_resultado(o.id, "fallida")
            self.Ord._cron_reintenta_fallidas()
            self.assertEqual((o.estado, o.rondas), ("pendiente", ronda))
        self.Ord.with_user(self.bot).marcar_resultado(o.id, "fallida")
        self.Ord._cron_reintenta_fallidas()
        self.assertEqual((o.estado, o.rondas), ("fallida", 2), "sobre el tope queda fallida")
        self.assertEqual(self.env["condo.alerta"].sudo().search_count([]), alertas0 + 1)
        self.Ord._cron_reintenta_fallidas()
        self.assertEqual(self.env["condo.alerta"].sudo().search_count([]), alertas0 + 1, "una sola alerta")

    def test_nadie_mas_escribe_ordenes(self):
        inc, _ = self.crea()
        for u in (self.revisor, self.consulta, self.residente, self.admin, self.bot):
            with self.assertRaises(AccessError, msg=u.login):
                self.Ord.with_user(u).create({"incidencia_id": inc.id, "motivo": "plazo"})


@tagged("post_install", "-at_install")
class TestCorreccionC(CondoCase):
    """Correccion del bloque C de la Fase 3 (H1, H3, H4 del auditor adversarial)."""

    def setUp(self):
        super().setUp()
        self.Inc = self.env["condo.incidencia"]
        self.Ord = self.env["condo.orden_borrado"]

    def ordenes(self, inc):
        return self.Ord.sudo().search([("incidencia_id", "=", inc.id)])

    def _hermana(self, v):
        """Segunda incidencia con el MISMO frigate_id y otra regla (la unicidad es (frigate_id, regla))."""
        regla2 = self.env["condo.regla"].sudo().search([("id", "!=", self.regla.id)], limit=1)
        self.assertTrue(regla2, "hace falta una segunda regla en los datos")
        v2 = dict(v, regla=regla2.codigo, tiene_foto=True, foto=self.foto_b64())
        r = self.Inc.with_user(self.bot).recibir_evento(v2)
        self.assertTrue(r["creada"])
        return self.Inc.browse(r["id"])

    def test_h1_descartar_una_no_ordena_borrar_el_original_de_otra_abierta(self):
        a, v = self.crea(foto=self.foto_b64())
        b = self._hermana(v)
        a.with_user(self.revisor).action_descartar()
        o = self.ordenes(a)
        self.assertEqual(len(o), 1, "queda rastro de la decision")
        self.assertEqual(o.estado, "omitida")
        pend = [x["evidencia_ref"] for x in self.Ord.with_user(self.bot).listar_pendientes()]
        self.assertNotIn(v["frigate_id"], pend, "el original de B no debe salir al conector")
        self.assertEqual(len(b.evidencia_ids), 1, "la evidencia de B no se toca")
        # al descartar la ultima que lo referencia, si se ordena el borrado
        b.with_user(self.revisor).action_descartar()
        self.assertEqual(self.ordenes(b).estado, "pendiente")
        self.assertEqual(self.ordenes(b).evidencia_ref, v["frigate_id"])

    def test_h1_confirmada_hermana_tambien_protege_el_original(self):
        a, v = self.crea(foto=self.foto_b64())
        b = self._hermana(v)
        b.sudo().vivienda_id = self.vivienda
        b.with_user(self.revisor).action_confirmar()
        a.with_user(self.revisor).action_descartar()
        self.assertEqual(self.ordenes(a).estado, "omitida")

    def test_h1_evento_tardio_otra_regla_tras_el_borrado_no_crea_evidencia(self):
        a, v = self.crea(foto=self.foto_b64())
        a.with_user(self.revisor).action_descartar()
        self.assertEqual(self.ordenes(a).estado, "pendiente")
        regla2 = self.env["condo.regla"].sudo().search([("id", "!=", self.regla.id)], limit=1)
        r = self.Inc.with_user(self.bot).recibir_evento(dict(v, regla=regla2.codigo, foto=self.foto_b64()))
        tarde = self.Inc.browse(r["id"])
        self.assertFalse(tarde.evidencia_ids, "no se crea evidencia de un original ya ordenado a borrar")
        self.assertEqual(tarde.motivo_sin_foto, "original_borrado")

    def test_h3_salto_de_linea_final_no_pasa_la_lista_blanca(self):
        base = "1730000000.777-h3"
        a, _ = self.crea(frigate_id=base + "\n")
        o = self.Ord._crea_orden_para(a, "plazo")
        self.assertFalse(o.evidencia_ref)
        self.assertEqual(o.estado, "fallida")

    def test_h4_frigate_id_fuera_de_lista_blanca_queda_visible(self):
        for fid in ("adv3c-c bad/id ?x", "../control/x", "a" * 70):
            a, _ = self.crea(frigate_id=fid)
            alertas0 = self.env["condo.alerta"].sudo().search_count([])
            a.with_user(self.revisor).action_descartar()
            o = self.ordenes(a)
            self.assertEqual((o.estado, bool(o.evidencia_ref)), ("fallida", False), fid)
            self.assertIn("lista blanca", o.nota or "")
            self.assertEqual(self.env["condo.alerta"].sudo().search_count([]), alertas0 + 1, "alerta al administrador")
            self.assertFalse([x for x in self.Ord.with_user(self.bot).listar_pendientes() if x["id"] == o.id])

    def test_h4_el_cron_no_reabre_una_orden_sin_referencia(self):
        a, _ = self.crea(frigate_id="mal id")
        a.with_user(self.revisor).action_descartar()
        o = self.ordenes(a)
        self.Ord._cron_reintenta_fallidas()
        self.assertEqual((o.estado, o.rondas), ("fallida", 0))
