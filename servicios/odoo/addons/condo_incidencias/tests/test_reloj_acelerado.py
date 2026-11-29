import os
from datetime import timedelta

from odoo import fields
from odoo.exceptions import AccessError
from odoo.sql_db import db_connect
from odoo.tests.common import tagged

from .comun import CondoCase

MIN = timedelta(minutes=1)
INVALIDOS = ["0", "-1", "-720", "inf", "-inf", "nan", "abc", "", "  ", "10001", "1e308", "0.5", "0.9999", "1e-9", "1,5"]
VALIDOS = {"1": 1.0, "1.0": 1.0, "2": 2.0, "720": 720.0, "10000": 10000.0, "1.5": 1.5, " 60 ": 60.0}


@tagged("post_install", "-at_install")
class TestRelojAcelerado(CondoCase):
    """T3.9: condo.escala_tiempo escala SOLO los umbrales (plazos 1 y 2 y conservacion); el reloj del anfitrion no se toca."""

    def setUp(self):
        super().setUp()
        self.Inc = self.env["condo.incidencia"]
        self.P = self.env["ir.config_parameter"].sudo()

    def escala(self):
        return self.Inc._escala()

    def test_defecto_es_1_y_ausente_vale_1(self):
        self.P.search([("key", "=", "condo.escala_tiempo")]).unlink()
        self.assertEqual(self.escala(), 1.0)

    def test_valores_invalidos_se_ignoran_y_valen_1(self):
        for malo in INVALIDOS:
            self.P.set_param("condo.escala_tiempo", malo)
            self.assertEqual(self.escala(), 1.0, "escala %r debia ignorarse" % malo)

    def test_valores_validos(self):
        for txt, esperado in VALIDOS.items():
            self.P.set_param("condo.escala_tiempo", txt)
            self.assertEqual(self.escala(), esperado, txt)

    def test_los_plazos_1_y_2_se_escalan(self):
        self.P.set_param("condo.escala_tiempo", "1")
        self.assertEqual((self.Inc._plazo1(), self.Inc._plazo2()), (timedelta(hours=24), timedelta(hours=24)))
        self.P.set_param("condo.escala_tiempo", "720")
        self.assertEqual(self.Inc._plazo1(), timedelta(seconds=120))
        self.assertEqual(self.Inc._plazo2(), timedelta(seconds=120))
        inc, _ = self.crea(frigate_id="t39-esc-%d" % (self._n + 1000))
        dt = (inc.fecha_vencimiento - fields.Datetime.now()).total_seconds()
        self.assertTrue(100 < dt <= 121, "plazo 1 a escala 720 debe ser ~120 s, fue %s" % dt)

    def test_escala_y_archivo_mismo_resultado_logico(self):
        """La misma secuencia nueva -> escalada -> archivada con factor 1 y con 720: lo unico que cambia es cuanto hay que 'esperar'."""
        resultados = []
        for esc in ("1", "720"):
            self.P.set_param("condo.escala_tiempo", esc)
            inc, _ = self.crea(frigate_id="t39-sec-%s-%d" % (esc, self._n + 1000), foto=self.foto_b64())
            espera1 = self.Inc._plazo1()
            inc.sudo().fecha_vencimiento = fields.Datetime.now() - MIN
            self.Inc._cron_escalar_y_archivar()
            e1 = inc.estado
            inc.sudo().fecha_vencimiento_2 = fields.Datetime.now() - MIN
            self.Inc._cron_escalar_y_archivar()
            resultados.append((e1, inc.estado, bool(inc.evidencia_ids), espera1 == timedelta(hours=24) / float(esc)))
        self.assertEqual(resultados[0], resultados[1])
        self.assertEqual(resultados[0], ("escalada", "archivada_sin_revisar", False, True))

    def _escenario(self, esc):
        """Escenario de conservacion con las edades EXPRESADAS como 90 % y 110 % del plazo (el margen crece con el factor); devuelve que sobrevive.
        Las fronteras exactas (2 d 23 h / 3 d, 89 / 90 / 91, 29 / 30 / 31) las ejerce TestConservacion con factor 1."""
        self.P.set_param("condo.escala_tiempo", esc)
        f = float(esc)
        ahora = fields.Datetime.now()

        def con_edad(inc, dias):
            inc.evidencia_ids.sudo().write({"fecha_alta": ahora - timedelta(days=dias / f)})
        sal = {}
        for nombre, dias in (("abierta_bajo_plazo", 3 * 0.9), ("abierta_sobre_plazo", 3 * 1.1)):
            inc, _ = self.crea(frigate_id="t39-%s-%s-%d" % (nombre, esc, self._n + 1000), foto=self.foto_b64())
            con_edad(inc, dias)
            sal[nombre] = inc
        for nombre, dias in (("conf_bajo", 90 * 0.9), ("conf_sobre", 90 * 1.1)):
            inc, _ = self.crea(frigate_id="t39-%s-%s-%d" % (nombre, esc, self._n + 1000), foto=self.foto_b64())
            inc.sudo().vivienda_id = self.vivienda
            inc.with_user(self.revisor).action_confirmar()
            con_edad(inc, dias)
            sal[nombre] = inc
        for nombre, dias in (("acc_bajo", 30 * 0.9), ("acc_sobre", 30 * 1.1)):
            sal[nombre] = self.env["condo.registro_acceso"].sudo().create(
                {"camara": "t39-cam", "fecha_hora": ahora - timedelta(days=dias / f), "sentido": "entrada", "nombre": "desconocido"})
        self.Inc._cron_conservacion()
        return {k: bool(v.evidencia_ids) if k.startswith(("abierta", "conf")) else bool(v.exists()) for k, v in sal.items()}

    def test_misma_prueba_con_factor_1_y_reducido(self):  # PT-RNF-45 (R12)
        esperado = {"abierta_bajo_plazo": True, "abierta_sobre_plazo": False, "conf_bajo": True, "conf_sobre": False, "acc_bajo": True, "acc_sobre": False}
        for esc in ("1", "60", "720", "10000"):
            self.assertEqual(self._escenario(esc), esperado, "factor %s" % esc)

    def test_ningun_rol_cambia_el_factor(self):
        ref = self.P.search([("key", "=", "condo.escala_tiempo")])
        self.assertTrue(ref)
        for u in (self.revisor, self.consulta, self.residente, self.bot, self.sin_rol, self.admin):
            P = self.env["ir.config_parameter"].with_user(u)
            with self.assertRaises(AccessError, msg=u.login):
                P.set_param("condo.escala_tiempo", "720")
            with self.assertRaises(AccessError, msg=u.login):
                ref.with_user(u).write({"value": "720"})
            with self.assertRaises(AccessError, msg=u.login):
                P.create({"key": "condo.escala_tiempo.x", "value": "1"})
            with self.assertRaises(AccessError, msg=u.login):
                ref.with_user(u).unlink()
        self.assertEqual(self.escala(), 1.0)

    def test_el_reloj_del_anfitrion_no_se_toca(self):
        pre = os.environ.get("LD_PRELOAD", "") + os.environ.get("FAKETIME", "")
        self.assertNotIn("faketime", pre.lower())
        self.P.set_param("condo.escala_tiempo", "720")
        self.Inc._cron_conservacion()
        # el factor solo divide umbrales: ahora() sigue siendo el reloj real (diferencia con el del sistema < 5 s)
        import datetime
        self.assertLess(abs((fields.Datetime.now() - datetime.datetime.utcnow()).total_seconds()), 5)

    def test_zz_el_factor_comprometido_en_la_base_vale_1(self):
        """Falla si alguna corrida dejo la escala distinta de 1 CONFIRMADA en la base (lectura con cursor propio, fuera de la
        transaccion de la prueba). Un factor olvidado borraria evidencia real en minutos."""
        with db_connect(self.env.cr.dbname).cursor() as cr:
            cr.execute("SELECT value FROM ir_config_parameter WHERE key = 'condo.escala_tiempo'")
            fila = cr.fetchone()
        valor = fila[0] if fila else "1"
        self.assertEqual(valor.strip(), "1", "condo.escala_tiempo quedo en %r en la base: restaurar a 1" % valor)
