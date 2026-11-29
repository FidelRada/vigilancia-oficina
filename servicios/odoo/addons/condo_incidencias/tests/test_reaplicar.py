from odoo.exceptions import AccessError
from odoo.tests.common import tagged

from .comun import CondoCase, CondoHttpCase


def entrada(inc, motivo="descartada", final=None, resultado="ejecutada", frigate_id=None, con_id=True):
    return {"incidencia_id": inc.id if con_id else None, "frigate_id": frigate_id or inc.frigate_id, "motivo": motivo,
            "estado_final": final if final is not None else {"descartada": "descartada", "archivada": "archivada_sin_revisar"}.get(motivo, ""),
            "orden_id": None, "resultado": resultado}


class ReaplicaBase(CondoCase):
    def setUp(self):
        super().setUp()
        self.Inc = self.env["condo.incidencia"]
        self.Ord = self.env["condo.orden_borrado"]
        self.Ev = self.env["condo.evidencia"].sudo()

    def reaplica(self, entradas):
        return self.Ord.sudo().with_env(self.env(su=True)).reaplicar_desde_libro(entradas)

    def copia_anterior(self, inc):
        """Simula `una copia anterior al borrado`: la incidencia vuelve a estar abierta, con su foto y sin orden."""
        self.Ord.sudo().search([("incidencia_id", "=", inc.id)]).unlink()
        self.env.cr.execute("UPDATE condo_incidencia SET estado='en_revision', sin_foto=false WHERE id=%s", (inc.id,))
        inc.invalidate_recordset()
        self.Ev.create({"incidencia_id": inc.id, "tipo": "foto", "datos": self.foto_b64(), "tamano": 70})
        self.assertEqual((inc.estado, len(inc.evidencia_ids)), ("en_revision", 1))

    def confirma(self, inc):
        inc.with_user(self.revisor).write({"vivienda_id": self.vivienda.id})
        inc.with_user(self.revisor).action_confirmar()

    def descartada_y_copia(self, **kw):
        inc, v = self.crea(foto=self.foto_b64(), **kw)
        inc.with_user(self.revisor).action_descartar()
        self.copia_anterior(inc)      # la copia restaurada: abierta y con la foto (el problema: reaparece)
        return inc


@tagged("post_install", "-at_install")
class TestReaplicar(ReaplicaBase):
    """T3.13: tras restaurar una copia anterior al descarte, la evidencia descartada NO reaparece."""

    def test_sin_reaplicar_la_evidencia_reaparece(self):      # reproduce el problema: sin el metodo la copia conserva la evidencia
        inc = self.descartada_y_copia()
        self.assertEqual(inc.estado, "en_revision")
        self.assertEqual(len(inc.evidencia_ids), 1)
        self.assertFalse(self.Ord.sudo().search([("incidencia_id", "=", inc.id)]))

    def test_reaplica_descartada(self):
        inc = self.descartada_y_copia()
        r = self.reaplica([entrada(inc)])
        self.assertEqual((r["incidencias"], r["evidencia_borrada"], r["estados_fijados"], r["ordenes_creadas"], r["errores"]), (1, 1, 1, 1, []))
        self.assertEqual(inc.estado, "descartada")
        self.assertFalse(inc.evidencia_ids)
        self.assertTrue(inc.sin_foto)
        o = self.Ord.sudo().search([("incidencia_id", "=", inc.id)])
        self.assertEqual((o.motivo, o.estado, o.evidencia_ref), ("descartada", "pendiente", inc.frigate_id))
        self.assertTrue(self.env["condo.incidencia.transicion"].sudo().search([("incidencia_id", "=", inc.id), ("a", "=", "descartada")]))
        self.assertEqual(self.Inc.sudo().search_count([("id", "=", inc.id), ("estado", "in", ["nueva", "en_revision"])]), 0)

    def test_idempotente(self):
        inc = self.descartada_y_copia()
        self.reaplica([entrada(inc)])
        r = self.reaplica([entrada(inc)])
        self.assertEqual((r["incidencias"], r["evidencia_borrada"], r["estados_fijados"], r["ordenes_creadas"], r["errores"]), (0, 0, 0, 0, []))
        self.assertEqual(self.Ord.sudo().search_count([("incidencia_id", "=", inc.id)]), 1)
        self.assertEqual(r, self.reaplica([entrada(inc), entrada(inc)]))      # duplicados en el libro: tampoco cambia nada

    def test_no_reabre_una_orden_ya_ejecutada(self):
        inc = self.descartada_y_copia()
        o = self.Ord.sudo().create({"incidencia_id": inc.id, "motivo": "descartada", "evidencia_ref": inc.frigate_id, "estado": "ejecutada"})
        r = self.reaplica([entrada(inc)])
        self.assertEqual(r["ordenes_creadas"], 0)
        self.assertEqual(o.estado, "ejecutada")

    def test_archivada_desde_en_revision_y_desde_escalada(self):
        a = self.descartada_y_copia()
        b = self.descartada_y_copia()
        self.env.cr.execute("UPDATE condo_incidencia SET estado='escalada' WHERE id=%s", (b.id,))
        b.invalidate_recordset()
        r = self.reaplica([entrada(a, "archivada"), entrada(b, "archivada")])
        self.assertEqual(r["estados_fijados"], 2)
        for x in (a, b):
            self.assertEqual((x.estado, len(x.evidencia_ids)), ("archivada_sin_revisar", 0))
            self.assertEqual(self.Ord.sudo().search([("incidencia_id", "=", x.id)]).motivo, "archivada")
            self.assertTrue(x.fecha_archivo)

    def test_incidencia_inexistente_se_ignora(self):
        inc = self.descartada_y_copia()
        r = self.reaplica([entrada(inc), {"incidencia_id": 987654, "frigate_id": "no-existe-1", "motivo": "descartada",
                                          "estado_final": "descartada", "orden_id": None, "resultado": "ejecutada"}])
        self.assertEqual((r["ignoradas"], r["errores"], r["incidencias"]), ([987654], [], 1))

    def test_id_reutilizado_con_otro_frigate_id_no_se_toca(self):
        inc = self.descartada_y_copia()
        r = self.reaplica([entrada(inc, frigate_id="otro-evento-9")])
        self.assertEqual(r["discordantes"], [inc.id])
        self.assertEqual((inc.estado, len(inc.evidencia_ids)), ("en_revision", 1))
        self.assertFalse(self.Ord.sudo().search([("incidencia_id", "=", inc.id)]))

    def test_confirmada_no_se_descarta(self):
        inc, _ = self.crea(foto=self.foto_b64())
        self.confirma(inc)
        self.assertEqual(inc.estado, "confirmada")
        n = len(inc.evidencia_ids)
        r = self.reaplica([entrada(inc)])
        self.assertEqual((r["conflictos"], r["evidencia_borrada"], r["estados_fijados"]), ([inc.id], 0, 0))
        self.assertEqual((inc.estado, len(inc.evidencia_ids)), ("confirmada", n))

    def test_vencida_purga_evidencia_pero_sigue_confirmada(self):
        inc, _ = self.crea(foto=self.foto_b64())
        self.confirma(inc)
        r = self.reaplica([entrada(inc, "vencida", final="archivada_sin_revisar")])      # el libro arrastra un estado_final que no aplica
        self.assertEqual((inc.estado, len(inc.evidencia_ids), r["estados_fijados"], r["errores"]), ("confirmada", 0, 0, []))
        self.assertEqual(self.Ord.sudo().search([("incidencia_id", "=", inc.id)]).motivo, "vencida")

    def test_motivo_confirmada_no_borra_la_copia_de_odoo(self):
        inc, _ = self.crea(foto=self.foto_b64())
        self.confirma(inc)
        r = self.reaplica([entrada(inc, "confirmada")])
        self.assertEqual((r["sin_efecto"], r["evidencia_borrada"], len(inc.evidencia_ids)), (1, 0, 1))

    def test_resultado_fallida_no_se_reaplica(self):
        inc = self.descartada_y_copia()
        r = self.reaplica([entrada(inc, resultado="fallida")])
        self.assertEqual((r["sin_efecto"], inc.estado, len(inc.evidencia_ids)), (1, "en_revision", 1))

    def test_entrada_sin_incidencia_se_resuelve_por_frigate_id(self):      # entradas migradas del libro v1
        inc = self.descartada_y_copia()
        r = self.reaplica([entrada(inc, con_id=False)])
        self.assertEqual((inc.estado, len(inc.evidencia_ids), r["errores"]), ("descartada", 0, []))

    def test_entradas_invalidas_no_impiden_las_demas_y_se_informan(self):
        inc = self.descartada_y_copia()
        malas = [{"incidencia_id": 1, "frigate_id": "../x", "motivo": "descartada", "resultado": "ejecutada"},
                 {"incidencia_id": True, "frigate_id": "ok-1", "motivo": "descartada", "resultado": "ejecutada"},
                 "no es objeto", {"incidencia_id": None, "frigate_id": "ok\n", "motivo": "descartada", "resultado": "ejecutada"}]
        r = self.reaplica(malas + [entrada(inc)])
        self.assertEqual(len(r["errores"]), 4)
        self.assertEqual((inc.estado, len(inc.evidencia_ids)), ("descartada", 0))
        with self.assertRaises(Exception):
            self.reaplica({"no": "lista"})

    def test_motivo_desconocido_no_borra_nada(self):      # F-2
        inc, _ = self.crea(foto=self.foto_b64())
        self.confirma(inc)
        self.assertEqual(len(inc.evidencia_ids), 1)
        for motivo in ("zzz", "", "DESCARTADA", None, 7):
            e = dict(entrada(inc), motivo=motivo, estado_final="")
            r = self.reaplica([e])
            self.assertEqual(len(r["errores"]), 1, repr(motivo))
        self.assertEqual((inc.estado, len(inc.evidencia_ids)), ("confirmada", 1))

    def test_solo_servidor_no_el_bot_ni_el_admin_ni_el_revisor(self):
        inc = self.descartada_y_copia()
        for u in (self.bot, self.admin, self.revisor, self.consulta, self.residente, self.sin_rol):
            with self.assertRaises(AccessError, msg=u.login):
                self.Ord.with_user(u).reaplicar_desde_libro([entrada(inc)])
        self.assertEqual((inc.estado, len(inc.evidencia_ids)), ("en_revision", 1))


@tagged("post_install", "-at_install")
class TestReaplicarJson2(CondoHttpCase):
    def test_json2_denegado_a_todos(self):
        inc, _ = self.crea(foto=self.foto_b64())
        cuerpo = {"entradas": [entrada(inc)]}
        for perfil in ("bot", "admin", "revisor", "consulta", "residente", "sin_rol", None):
            cod, txt = self.json2(perfil, "condo.orden_borrado", "reaplicar_desde_libro", cuerpo)
            self.assertIn(cod, (401, 403), "%s: %s %s" % (perfil, cod, txt[:200]))
        self.assertEqual(inc.estado, "nueva")
