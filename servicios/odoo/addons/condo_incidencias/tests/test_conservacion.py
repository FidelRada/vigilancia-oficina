import base64
from datetime import timedelta
from unittest.mock import patch

from odoo import fields
from odoo.exceptions import AccessError
from odoo.tests.common import tagged

from .comun import CondoCase

MIN = timedelta(minutes=1)


@tagged("post_install", "-at_install")
class TestConservacion(CondoCase):
    """T3.8: conservacion 3/90/30. La edad se evalua en el cron (ahora - fecha_alta contra plazo/factor). Datos propios con prefijo t38-:
    las pruebas no dependen de que la base este limpia (solo miran sus propios registros) y todo se revierte al terminar."""

    def setUp(self):
        super().setUp()
        self.Inc = self.env["condo.incidencia"]
        self.Ev = self.env["condo.evidencia"].sudo()
        self.Ord = self.env["condo.orden_borrado"].sudo()
        self.Acc = self.env["condo.registro_acceso"].sudo()
        self.P = self.env["ir.config_parameter"].sudo()
        self.P.set_param("condo.escala_tiempo", "1")

    # ---------- ayudas ----------
    def abierta(self, edad, estado="nueva"):
        inc, v = self.crea(frigate_id="t38-%s-%d" % (estado, self._n + 1000), foto=self.foto_b64())
        if estado == "en_revision":
            inc.with_user(self.revisor).action_abrir()
        elif estado == "escalada":
            inc.sudo().write({"estado": "escalada", "fecha_vencimiento_2": fields.Datetime.now() + timedelta(days=9)})
        self.assertEqual(inc.estado, estado)
        self.antedata(inc, edad)
        return inc

    def confirmada(self, edad):
        inc, v = self.crea(frigate_id="t38-conf-%d" % (self._n + 1000), foto=self.foto_b64())
        inc.sudo().vivienda_id = self.vivienda
        inc.with_user(self.revisor).action_confirmar()
        self.Ev.create({"incidencia_id": inc.id, "tipo": "clip", "datos": base64.b64encode(b"\x00\x00\x00\x18ftypmp42" + b"\x00" * 32),
                        "tamano": 44, "origen": "conector"})
        self.antedata(inc, edad)
        return inc

    def antedata(self, inc, edad):
        inc.evidencia_ids.sudo().write({"fecha_alta": fields.Datetime.now() - edad})

    def acceso(self, edad):
        return self.Acc.create({"camara": "t38-cam", "fecha_hora": fields.Datetime.now() - edad, "sentido": "entrada", "nombre": "desconocido"})

    def ordenes(self, inc):
        return self.Ord.search([("incidencia_id", "=", inc.id)])

    # ---------- foto sin confirmar a los 3 dias ----------
    def test_foto_sin_confirmar_fronteras_3_dias(self):  # PT-RF-29
        joven = self.abierta(timedelta(days=3) - MIN)
        vieja = self.abierta(timedelta(days=3) + MIN)
        self.Inc._cron_conservacion()
        self.assertEqual(len(joven.evidencia_ids), 1, "a 2 d 23 h 59 min la foto debe seguir")
        self.assertFalse(self.ordenes(joven))
        self.assertFalse(vieja.evidencia_ids, "a 3 d 1 min la foto sin confirmar debe haber desaparecido")
        o = self.ordenes(vieja)
        self.assertEqual((len(o), o.motivo, o.estado, o.evidencia_ref), (1, "plazo", "pendiente", vieja.frigate_id))
        self.assertEqual(vieja.estado, "nueva", "el plazo borra la foto, no decide la incidencia")
        self.assertTrue(vieja.sin_foto)

    def test_vale_para_nueva_en_revision_y_escalada(self):
        incs = [self.abierta(timedelta(days=4), e) for e in ("nueva", "en_revision", "escalada")]
        self.Inc._cron_conservacion()
        for i in incs:
            self.assertFalse(i.evidencia_ids)
            self.assertEqual(self.ordenes(i).motivo, "plazo")

    def test_descartada_y_archivada_no_se_vuelven_a_tocar(self):
        d, _ = self.crea(frigate_id="t38-desc-%d" % (self._n + 1000), foto=self.foto_b64())
        d.with_user(self.revisor).action_descartar()
        antes = self.ordenes(d)
        self.Inc._cron_conservacion()
        self.assertEqual(self.ordenes(d), antes)

    # ---------- confirmada a los 90 dias ----------
    def test_confirmada_conserva_la_foto_pasados_los_3_dias(self):  # R11
        c = self.confirmada(timedelta(days=10))
        self.Inc._cron_conservacion()
        self.assertEqual(len(c.evidencia_ids), 2, "foto y clip de una confirmada viven 90 dias, no 3")
        self.assertFalse(self.ordenes(c).filtered(lambda o: o.motivo in ("plazo", "vencida")))

    def test_confirmada_fronteras_89_90_91(self):  # PT-RF-30
        c89 = self.confirmada(timedelta(days=89))
        c90 = self.confirmada(timedelta(days=90) - MIN)
        c91 = self.confirmada(timedelta(days=90) + MIN)
        self.Inc._cron_conservacion()
        self.assertEqual(len(c89.evidencia_ids), 2)
        self.assertEqual(len(c90.evidencia_ids), 2, "a 89 d 23 h 59 min sigue")
        self.assertFalse(c91.evidencia_ids, "a 90 d 1 min foto y clip desaparecen")
        o = self.ordenes(c91).filtered(lambda x: x.motivo == "vencida")
        self.assertEqual((len(o), o.estado), (1, "pendiente"))
        self.assertEqual(c91.estado, "confirmada", "los metadatos de la infraccion se conservan (Q14)")
        self.assertTrue(c91.frigate_id and c91.camara)

    # ---------- robustez del cron ----------
    def test_idempotente_dos_corridas(self):
        v = self.abierta(timedelta(days=5))
        c = self.confirmada(timedelta(days=100))
        self.Inc._cron_conservacion()
        n1 = (len(self.ordenes(v)), len(self.ordenes(c)))
        self.Inc._cron_conservacion()
        self.assertEqual((len(self.ordenes(v)), len(self.ordenes(c))), n1)
        self.assertEqual(n1[0], 1)

    def test_orden_preexistente_no_aborta_el_lote(self):
        incs = [self.abierta(timedelta(days=4)) for _ in range(4)]
        self.Ord.create({"incidencia_id": incs[1].id, "motivo": "plazo", "evidencia_ref": "previa", "estado": "ejecutada"})
        self.Inc._cron_conservacion()
        for i in incs:
            self.assertFalse(i.evidencia_ids)
            self.assertEqual(len(self.ordenes(i)), 1)

    def test_error_en_un_registro_no_aborta_el_lote(self):
        incs = [self.abierta(timedelta(days=4)) for _ in range(3)]
        malo = incs[1]
        original = type(self.Inc)._borra_evidencia_y_ordena

        def falla(rec, motivo):
            if malo.id in rec.ids:
                raise ValueError("fallo simulado")
            return original(rec, motivo)
        with patch.object(type(self.Inc), "_borra_evidencia_y_ordena", falla):
            self.Inc._cron_conservacion()
        self.assertEqual(len(malo.evidencia_ids), 1, "el que falla se queda para el siguiente ciclo")
        self.assertFalse(incs[0].evidencia_ids)
        self.assertFalse(incs[2].evidencia_ids)
        self.Inc._cron_conservacion()
        self.assertFalse(malo.evidencia_ids)

    def test_plazos_en_dias_invalidos_se_ignoran_con_el_defecto(self):
        joven = self.abierta(timedelta(hours=1))
        vieja = self.abierta(timedelta(days=4))
        for malo in ("0", "-5", "nan", "inf", "abc", ""):
            self.P.set_param("condo.foto_sin_confirmar_dias", malo)
            self.Inc._cron_conservacion()
            self.assertEqual(len(joven.evidencia_ids), 1, "plazo %r no debe borrar todo" % malo)
        self.assertFalse(vieja.evidencia_ids, "con plazo invalido rige el defecto de 3 dias")

    # ---------- accesos a los 30 dias ----------
    def test_accesos_fronteras_29_30_31(self):  # PT-RF-31 (reutilizable por la Fase 4)
        a29 = self.acceso(timedelta(days=29))
        a30m = self.acceso(timedelta(days=30) - MIN)
        a30 = self.acceso(timedelta(days=30) + MIN)
        a31 = self.acceso(timedelta(days=31))
        reciente = self.acceso(timedelta(hours=1))
        self.Inc._cron_conservacion()
        self.assertTrue(a29.exists() and a30m.exists() and reciente.exists())
        self.assertFalse(a30.exists())
        self.assertFalse(a31.exists())

    def test_borrar_accesos_no_toca_consentimientos(self):
        p = self.env["res.partner"].create({"name": "t38 residente sintetico"})
        c = self.env["condo.consentimiento"].sudo().create({"partner_id": p.id})
        self.acceso(timedelta(days=40))
        self.Inc._cron_conservacion()
        self.assertTrue(c.exists() and c.vigente)

    # ---------- quien puede disparar el cron / alargar la vida ----------
    def test_el_cron_exige_env_su(self):
        v = self.abierta(timedelta(days=4))
        for u in (self.revisor, self.consulta, self.admin, self.bot, self.residente, self.sin_rol):
            with self.assertRaises(AccessError, msg=u.login):
                self.Inc.with_user(u)._cron_conservacion()
            with self.assertRaises(AccessError, msg=u.login):
                self.Inc.with_user(u).with_context(active_test=False, force_su=True)._cron_conservacion()
        self.assertEqual(len(v.evidencia_ids), 1)

    def test_nadie_alarga_o_acorta_la_vida_de_la_evidencia(self):
        v = self.abierta(timedelta(days=1))
        ev = v.evidencia_ids
        for u in (self.revisor, self.consulta, self.admin, self.bot, self.residente, self.sin_rol):
            for campo, valor in (("fecha_alta", fields.Datetime.now()), ("fecha_purga", fields.Datetime.now()), ("incidencia_id", False)):
                with self.assertRaises(AccessError, msg="%s %s" % (u.login, campo)):
                    ev.with_user(u).write({campo: valor})
            with self.assertRaises(AccessError, msg=u.login):
                ev.with_user(u).unlink()

    def test_cron_programado(self):
        c = self.env["ir.cron"].sudo().search([("code", "like", "_cron_conservacion")])
        self.assertEqual(len(c), 1)
        self.assertTrue(c.active)
        self.assertEqual(c.model_id.model, "condo.incidencia")
        self.assertLessEqual(c.interval_number * {"minutes": 1, "hours": 60, "days": 1440}[c.interval_type], 60)

    def test_sin_dias_de_metadatos_el_cron_de_metadatos_sigue_apagado(self):  # Q14
        self.assertEqual(float(self.P.get_param("condo.metadatos_plazo_dias")), 0)
        self.assertEqual(self.Inc._cron_metadatos(), 0)
