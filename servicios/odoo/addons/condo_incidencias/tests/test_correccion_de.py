"""Correccion de los bloques D (conservacion y reloj) y E (consentimiento y sin biometria) tras los auditores adversariales de la Fase 3.
Cada prueba reproduce un hallazgo (D-M1, D-B1..B3, I1, E-3, E-5, E-6, E-7); fallan sobre el codigo previo y pasan con la correccion.
Datos sinteticos con prefijo t3cd-. E-1, E-2 y D-B4 (politica) estan en pruebas/pipeline/caso_politica.sh; E-4 (carrera) en pruebas/privacidad/t310_carrera.py."""
import base64
from datetime import datetime, timedelta

from odoo import fields
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tests.common import tagged

from .comun import CondoCase
from .test_consentimiento import Base, b64

MIN = timedelta(minutes=1)
MARCA = b"IMAGEN-REFERENCIA-SINTETICA|"


@tagged("post_install", "-at_install")
class TestCorreccionD(CondoCase):
    def setUp(self):
        super().setUp()
        self.Inc = self.env["condo.incidencia"]
        self.Acc = self.env["condo.registro_acceso"].sudo()
        self.Ev = self.env["condo.evidencia"].sudo()
        self.Ord = self.env["condo.orden_borrado"].sudo()
        self.P = self.env["ir.config_parameter"].sudo()
        self.P.set_param("condo.escala_tiempo", "1")

    def recibe(self, fecha, **extra):
        v = {"camara": "t3cd-cam", "fecha_hora": fecha, "sentido": "entrada"}
        v.update(extra)
        return self.env["condo.registro_acceso"].with_user(self.bot).recibir_acceso(v)

    def iso(self, delta):
        return (fields.Datetime.now() + delta).strftime("%Y-%m-%dT%H:%M:%S")

    # ---------- D-M1: fecha_hora futura no evade los 30 dias ----------
    def test_m1_fecha_futura_se_ajusta_y_se_purga_a_los_30_dias(self):
        for f in ("2099-12-31T23:59:59", "9999-12-31T23:59:59", self.iso(timedelta(days=400))):
            r = self.recibe(f)
            ac = self.Acc.browse(r["id"])
            self.assertLessEqual(ac.fecha_hora, fields.Datetime.now() + 6 * MIN, "una fecha futura debe ajustarse a 'ahora' (%s)" % f)
            self.assertTrue(r.get("fecha_ajustada"), "el ajuste debe avisarse en la respuesta")
        # y se purgan pasados 30 dias
        ahora = fields.Datetime.now()
        from unittest.mock import patch
        with patch.object(fields.Datetime, "now", staticmethod(lambda: ahora + timedelta(days=31))):
            self.Inc._cron_conservacion()
        self.assertFalse(self.Acc.search([("camara", "=", "t3cd-cam")]), "el acceso de 2099 debe purgarse a los 30 dias")

    def test_m1_tolerancia_pequena_se_acepta_tal_cual(self):
        r = self.recibe(self.iso(timedelta(minutes=2)))
        self.assertFalse(r.get("fecha_ajustada"))

    def test_m1_fecha_anterior_al_plazo_se_rechaza(self):
        with self.assertRaises(ValidationError):
            self.recibe(self.iso(-timedelta(days=31)))
        ok = self.recibe(self.iso(-timedelta(days=29)))
        self.assertTrue(ok["id"])

    # ---------- D-B1: plazos absurdos no tumban el cron ----------
    def test_b1_plazo_enorme_o_minusculo_cae_al_defecto_y_purga(self):
        for clave, defecto in (("condo.accesos_dias", 30), ("condo.foto_sin_confirmar_dias", 3), ("condo.infraccion_dias", 90)):
            for malo in ("1e308", "800000", "1e-9", "1e-300", "3651", "0.0001"):
                self.P.set_param(clave, malo)
                self.assertEqual(self.Inc._dias_conservacion(clave, defecto), float(defecto), "%s=%s" % (clave, malo))
        for malo in ("1e308", "800000", "1e-9"):
            for clave in ("condo.accesos_dias", "condo.foto_sin_confirmar_dias", "condo.infraccion_dias"):
                self.P.set_param(clave, malo)
            self.Acc.create({"camara": "t3cd-b1", "fecha_hora": fields.Datetime.now() - timedelta(days=40), "sentido": "entrada",
                             "nombre": "desconocido"})
            res = self.Inc._cron_conservacion()          # no debe lanzar OverflowError
            self.assertGreaterEqual(res["accesos"], 1, "el cron debe purgar igual con el plazo %s" % malo)
            self.assertFalse(self.Acc.search([("camara", "=", "t3cd-b1")]))

    # ---------- D-B2: dos confirmadas con el mismo frigate_id ----------
    def test_b2_dos_confirmadas_mismo_frigate_id_no_se_bloquean_entre_si(self):
        fid = "t3cd-dup-%d" % (self._n + 1)
        incs = []
        for regla in ("N1_FUERA_HORARIO", "N2_MASCOTAS"):
            inc, _ = self.crea(frigate_id=fid, regla=regla, foto=self.foto_b64(), **({"zona": "jardin_sin_mascotas", "etiqueta": "dog"}
                                                                                    if regla == "N2_MASCOTAS" else {}))
            inc.sudo().vivienda_id = self.vivienda
            inc.with_user(self.revisor).action_confirmar()
            self.Ord.search([("incidencia_id", "=", inc.id)]).unlink()
            inc.evidencia_ids.sudo().write({"fecha_alta": fields.Datetime.now() - timedelta(days=95)})
            incs.append(inc)
        self.assertEqual(len(incs[0] | incs[1]), 2)
        self.Inc._cron_conservacion()
        estados = sorted(self.Ord.search([("incidencia_id", "in", [i.id for i in incs]), ("motivo", "=", "vencida")]).mapped("estado"))
        self.assertEqual(estados, ["pendiente", "pendiente"], "una confirmada vencida no debe quedar omitida por otra confirmada vencida")

    def test_b2_confirmada_hermana_aun_vigente_si_bloquea(self):
        fid = "t3cd-dup2-%d" % (self._n + 1)
        vieja, _ = self.crea(frigate_id=fid, regla="N1_FUERA_HORARIO", foto=self.foto_b64())
        joven, _ = self.crea(frigate_id=fid, regla="N2_MASCOTAS", zona="jardin_sin_mascotas", etiqueta="dog", foto=self.foto_b64())
        for i in (vieja, joven):
            i.sudo().vivienda_id = self.vivienda
            i.with_user(self.revisor).action_confirmar()
            self.Ord.search([("incidencia_id", "=", i.id)]).unlink()
        vieja.evidencia_ids.sudo().write({"fecha_alta": fields.Datetime.now() - timedelta(days=95)})
        self.Inc._cron_conservacion()
        o = self.Ord.search([("incidencia_id", "=", vieja.id), ("motivo", "=", "vencida")])
        self.assertEqual(o.estado, "omitida", "la hermana aun dentro de su plazo necesita el original")

    # ---------- D-B3: evidencia de incidencias cerradas ----------
    def test_b3_evidencia_de_descartada_o_archivada_vencida_se_purga(self):
        for estado, motivo in (("descartada", "descartada"), ("archivada_sin_revisar", "archivada")):
            inc, _ = self.crea(frigate_id="t3cd-%s-%d" % (estado, self._n + 1), foto=self.foto_b64())
            self.env.cr.execute("UPDATE condo_incidencia SET estado=%s WHERE id=%s", (estado, inc.id))
            inc.invalidate_recordset()
            inc.evidencia_ids.sudo().write({"fecha_alta": fields.Datetime.now() - timedelta(days=100)})
            self.Inc._cron_conservacion()
            self.assertFalse(inc.evidencia_ids, "la evidencia de una %s de 100 d no debe sobrevivir" % estado)
            self.assertTrue(self.Ord.search([("incidencia_id", "=", inc.id), ("motivo", "=", motivo)]))

    def test_b3_descartada_reciente_no_se_toca(self):
        inc, _ = self.crea(frigate_id="t3cd-desc-r-%d" % (self._n + 1), foto=self.foto_b64())
        self.env.cr.execute("UPDATE condo_incidencia SET estado='descartada' WHERE id=%s", (inc.id,))
        inc.invalidate_recordset()
        self.Inc._cron_conservacion()
        self.assertEqual(len(inc.evidencia_ids), 1, "dentro del plazo no se purga")

    # ---------- I1: _escala solo acepta decimales ASCII ----------
    def test_i1_escala_rechaza_formas_no_obvias(self):
        for malo in ("1_0", "١٠", "+720", "1e3", "720\n", "0x10", "1,5", "١٠", ".5", "5.", "1 0", "٧٢٠"):
            self.P.set_param("condo.escala_tiempo", malo)
            self.assertEqual(self.Inc._escala(), 1.0, repr(malo))
        for bueno, v in (("1", 1.0), ("720", 720.0), ("1.5", 1.5), (" 60 ", 60.0)):
            self.P.set_param("condo.escala_tiempo", bueno)
            self.assertEqual(self.Inc._escala(), v)


@tagged("post_install", "-at_install")
class TestCorreccionE(Base):
    # ---------- E-3: rotulo + imagen real ----------
    def test_e3_rotulo_con_jpeg_real_se_rechaza(self):
        jpeg = b"\xff\xd8\xff\xe0\x00\x10JFIF\x00" + b"\x01" * 60000
        for nombre, datos in (("jpeg", MARCA + jpeg), ("png", MARCA + b"\x89PNG\r\n\x1a\n" + b"\x00" * 50),
                              ("gif", MARCA + b"GIF89a" + b"\x00" * 50), ("webp", MARCA + b"RIFF\x00\x00\x00\x00WEBPVP8 "),
                              ("binario", MARCA + b"\x00\x01\x02\x03" * 20), ("grande_ascii", MARCA + b"a" * 5000)):
            self.rechaza(lambda d=datos: self.c1.with_user(self.admin).agregar_imagen_referencia("x.bin", b64(d)), nombre)
        self.assertEqual(self.n_img(self.c1), 0)

    def test_e3_rotulo_con_sufijo_ascii_acotado_pasa(self):
        r = self.c1.with_user(self.admin).agregar_imagen_referencia("ok.bin", b64(MARCA + b"t3cd|residente01|demo " + b"x" * 900))
        self.assertTrue(r["id"])

    # ---------- E-5: contexto en create/write de consentimiento ----------
    def test_e5_create_y_write_limpian_el_contexto(self):
        C = self.env["condo.consentimiento"].with_user(self.admin)
        c = C.with_context(default_vigente=False).create({"partner_id": self.p2.id})
        self.assertTrue(c.vigente, "default_vigente=False no debe crear un consentimiento nacido revocado")
        p3 = self.env["res.partner"].create({"name": "t3cd-Tres"})
        c3 = C.with_context(default_fecha_revocacion="2020-01-01 00:00:00", default_usuario_revoca_id=1).create({"partner_id": p3.id})
        self.assertFalse(c3.fecha_revocacion)
        self.assertFalse(c3.usuario_revoca_id)
        self.assertTrue(c3.vigente)

    # ---------- E-6: identidad ambigua o archivada ----------
    def test_e6_mismo_nombre_en_dos_partners_no_se_atribuye(self):
        self.env["res.partner"].create({"name": self.p1.name})        # un homonimo SIN consentimiento
        ac = self.acceso(self.p1.name)
        self.assertEqual((ac.nombre, bool(ac.partner_id)), ("desconocido", False))

    def test_e6_partner_archivado_no_se_atribuye(self):
        self.p1.active = False
        ac = self.acceso(self.p1.name)
        self.assertEqual((ac.nombre, bool(ac.partner_id)), ("desconocido", False))

    def test_e6_caso_normal_sigue_atribuyendo(self):
        ac = self.acceso(self.p1.name)
        self.assertEqual((ac.nombre, ac.partner_id.id), (self.p1.name, self.p1.id))

    # ---------- E-7: caracteres de control ----------
    def test_e7_sub_label_con_nul_no_da_500_y_queda_desconocido(self):
        for malo in ("t3cd\x00x", self.p1.name + "\x00", "\x00", "a\x01b", self.p1.name + "\n"):
            ac = self.acceso(malo)          # no debe lanzar ValueError
            self.assertEqual((ac.nombre, bool(ac.partner_id)), ("desconocido", False), repr(malo))

    def test_e7_camara_con_nul_se_rechaza_con_validacion(self):
        with self.assertRaises(ValidationError):
            self.acceso(None, camara="cam\x001")
