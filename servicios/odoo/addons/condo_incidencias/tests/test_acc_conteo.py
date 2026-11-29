"""T4.5: tres vistas de conteo (dia, sentido, camara) y purga a 30 dias con el cron de conservacion y el reloj acelerado (Fase 3)."""
from datetime import timedelta

from odoo import fields
from odoo.exceptions import AccessError, UserError
from odoo.tests.common import tagged

from .comun import CondoCase

CONTEOS = ("condo.acceso_conteo_dia", "condo.acceso_conteo_sentido", "condo.acceso_conteo_camara")


@tagged("post_install", "-at_install")
class TestConteoAccesos(CondoCase):
    """T4.5: tres vistas de conteo y purga a 30 dias."""

    def setUp(self):
        super().setUp()
        self.Acc = self.env["condo.registro_acceso"].sudo()
        self.P = self.env["ir.config_parameter"].sudo()
        self.P.set_param("condo.escala_tiempo", "1")
        self.Acc.search([]).unlink()     # la transaccion se revierte al terminar la prueba: no se pierde nada de la base real

    def acc(self, camara, sentido, fecha):
        return self.Acc.create({"camara": camara, "fecha_hora": fecha, "sentido": sentido, "nombre": "desconocido"})

    def conteos(self, rol=None):
        u = rol or self.consulta
        d = {r["dia"].isoformat(): r["total"] for r in self.env["condo.acceso_conteo_dia"].with_user(u).search_read([], ["dia", "total"])}
        s = {r["sentido"]: r["total"] for r in self.env["condo.acceso_conteo_sentido"].with_user(u).search_read([], ["sentido", "total"])}
        c = {r["camara"]: r["total"] for r in self.env["condo.acceso_conteo_camara"].with_user(u).search_read([], ["camara", "total"])}
        return d, s, c

    def test_las_tres_vistas_devuelven_los_conteos(self):
        # 2031-03-02 y 03: la hora UTC 02:30 del dia 3 es 22:30 del dia 2 en La Paz (el dia es el LOCAL)
        self.acc("t4-camA", "entrada", "2031-03-02 14:00:00")
        self.acc("t4-camA", "entrada", "2031-03-03 02:30:00")
        self.acc("t4-camA", "salida", "2031-03-03 13:00:00")
        self.acc("t4-camB", "entrada", "2031-03-03 15:00:00")
        d, s, c = self.conteos()
        self.assertEqual(d, {"2031-03-02": 2, "2031-03-03": 2})
        self.assertEqual(s, {"entrada": 3, "salida": 1})
        self.assertEqual(c, {"t4-camA": 3, "t4-camB": 1})
        self.assertEqual(sum(d.values()), sum(s.values()))
        self.assertEqual(sum(s.values()), sum(c.values()))

    def test_las_vistas_solo_las_lee_consulta(self):
        self.acc("t4-camA", "entrada", "2031-03-02 14:00:00")
        for m in CONTEOS:
            for u in (self.revisor, self.residente, self.sin_rol, self.bot, self.admin):
                with self.assertRaises(AccessError, msg="%s %s" % (m, u.login)):
                    self.env[m].with_user(u).search_read([], [])
            self.env[m].with_user(self.consulta).search_read([], [])
            for escribe in (lambda: self.env[m].with_user(self.consulta).create({}), lambda: self.env[m].with_user(self.consulta).search([]).unlink()):
                with self.assertRaises(UserError):
                    escribe()

    def test_registro_de_31_dias_ya_no_existe_y_el_de_29_si(self):
        ahora = fields.Datetime.now()
        viejo = self.acc("t4-camA", "entrada", ahora - timedelta(days=31))
        limite = self.acc("t4-camA", "salida", ahora - timedelta(days=29))
        self.assertEqual(self.conteos()[1], {"entrada": 1, "salida": 1})
        self.env["condo.incidencia"]._cron_conservacion()       # el mismo cron de la Fase 3 (T3.8)
        self.assertFalse(viejo.exists(), "el registro de 31 dias debe haberse purgado")
        self.assertTrue(limite.exists())
        self.assertEqual(self.conteos()[1], {"salida": 1})        # y las vistas lo reflejan

    def test_con_el_reloj_acelerado_la_purga_es_la_misma(self):
        """Factor 720: 30 d / 720 = 1 h. Un registro de 2 h se purga, uno de 30 min no; con factor 1 ninguno de los dos."""
        ahora = fields.Datetime.now()
        dos_h = self.acc("t4-camA", "entrada", ahora - timedelta(hours=2))
        media_h = self.acc("t4-camA", "salida", ahora - timedelta(minutes=30))
        self.env["condo.incidencia"]._cron_conservacion()
        self.assertTrue(dos_h.exists() and media_h.exists())
        self.P.set_param("condo.escala_tiempo", "720")
        self.env["condo.incidencia"]._cron_conservacion()
        self.assertFalse(dos_h.exists())
        self.assertTrue(media_h.exists())
        self.assertEqual(self.conteos()[1], {"salida": 1})
