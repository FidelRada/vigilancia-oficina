"""Endurecimiento posterior a la Fase 2 (revision independiente de los 23 sudo()).
Cada prueba REPRODUCE un ataque: pasa solo si el ataque NO tiene efecto. Un ataque con exito hace fallar la prueba.
El contexto de JSON-2 (`context` del cuerpo) equivale a `with_context(...)` sobre el modelo."""
import base64

from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tests.common import tagged
from odoo.tools import mute_logger

from .comun import CondoCase

RECHAZOS = (AccessError, UserError, ValidationError)
HOY = "2031-01-01 00:00:00"


def intenta(caso, fn):
    """Ejecuta el ataque; un rechazo es valido (devuelve la excepcion), un exito se juzga luego por sus efectos."""
    try:
        with caso.env.cr.savepoint(), mute_logger("odoo.sql_db"):
            fn()
    except RECHAZOS as e:
        return e
    return None


@tagged("post_install", "-at_install")
class TestEndurecimiento(CondoCase):
    # ---- #1 recibir_acceso con default_* de contexto ----
    def test_01_acceso_ignora_default_del_contexto(self):
        r = self.env["condo.registro_acceso"].with_user(self.bot).with_context(
            default_partner_id=self.residente.partner_id.id, default_nombre="Fulano Residente").recibir_acceso(
            {"camara": "cam_acc", "fecha_hora": "2031-03-02T10:00:00-04:00", "sentido": "entrada"})
        rec = self.env["condo.registro_acceso"].browse(r["id"])
        self.assertFalse(rec.partner_id, "el acceso quedo atribuido a un residente sin consentimiento")
        self.assertEqual(rec.nombre, "desconocido")

    def test_01b_acceso_rechaza_tipos_y_longitudes(self):
        M = self.env["condo.registro_acceso"].with_user(self.bot)
        for v in ({"camara": "c" * 5000, "fecha_hora": "2031-03-02T10:00:00", "sentido": "entrada"},
                  {"camara": ["x"], "fecha_hora": "2031-03-02T10:00:00", "sentido": "entrada"},
                  {"camara": "c", "fecha_hora": "2031-03-02T10:00:00", "sentido": "lateral"}):
            n = self.env["condo.registro_acceso"].search_count([])
            intenta(self, lambda: M.recibir_acceso(v))
            self.assertEqual(self.env["condo.registro_acceso"].search_count([]), n, "se creo un acceso con %r" % (v,))

    # ---- #9 fecha de la transicion falseable (y N1: el Revisor no escribe estado por write) ----
    def test_09_fecha_transicion_no_falseable(self):
        inc, _ = self.crea()
        i = inc.with_user(self.revisor).with_context(default_fecha="2020-01-01 00:00:00")
        intenta(self, lambda: i.write({"estado": "en_revision"}))
        intenta(self, lambda: i.action_abrir())
        for t in inc.transicion_ids:
            self.assertGreater(str(t.fecha), "2025-01-01", "fecha de auditoria falseada: %s" % t.fecha)

    def test_09b_accion_legitima_registra_fecha_real_con_contexto_hostil(self):
        inc, _ = self.crea()
        inc.with_user(self.revisor).with_context(default_fecha="2020-01-01 00:00:00", default_usuario_id=self.admin.id).action_abrir()
        self.assertEqual(inc.estado, "en_revision")
        t = inc.transicion_ids
        self.assertEqual(len(t), 1)
        self.assertGreater(str(t.fecha), "2025-01-01")
        self.assertEqual(t.usuario_id, self.revisor)

    # ---- #13 recibir_evento sobre incidencias que ya no estan abiertas ----
    def _cierra(self, inc, como):
        if como == "confirmada":
            inc.vivienda_id = self.vivienda
            inc.with_user(self.revisor).action_confirmar()
        elif como == "descartada":
            inc.with_user(self.revisor).action_descartar()
        else:
            inc.sudo().write({"estado": "escalada"})
            inc.sudo().write({"estado": "archivada_sin_revisar", "sin_foto": True})
        self.assertEqual(inc.estado, como)

    def test_13_evento_tardio_no_toca_incidencia_cerrada(self):
        for como in ("archivada_sin_revisar", "confirmada", "descartada"):
            inc, v = self.crea(puntaje_max=0.6)
            ant_ev = 0
            if como == "confirmada":
                inc.sudo()._adjunta_foto(self.foto_b64())
                ant_ev = inc.evidencia_ids.id
            self._cierra(inc, como)
            self.assertEqual(bool(inc.evidencia_ids), como == "confirmada")
            r = self.env["condo.incidencia"].with_user(self.bot).recibir_evento(
                dict(v, foto=self.foto_b64(300), puntaje_max=0.99, fin="2031-03-05T00:00:00-04:00", tiene_clip=True, actualizar=True))
            self.assertFalse(r["creada"])
            self.assertEqual(inc.estado, como)
            self.assertAlmostEqual(inc.puntaje_max, 0.6, msg="%s: se cambio el puntaje" % como)
            self.assertFalse(inc.fin, "%s: se cambio fin" % como)
            self.assertFalse(inc.tiene_clip)
            if como == "confirmada":
                self.assertEqual(inc.evidencia_ids.id, ant_ev)
                self.assertEqual(inc.evidencia_ids.tamano, len(base64.b64decode(self.foto_b64())), "se reemplazo la foto confirmada")
            else:
                self.assertFalse(inc.evidencia_ids, "%s: la evidencia resucito" % como)
                self.assertTrue(inc.sin_foto or como == "descartada")

    # ---- #13 / N3 default_* en la creacion de la incidencia ----
    def test_13b_evento_ignora_default_del_contexto(self):
        ctx = {"default_revisor_id": self.revisor.id, "default_vivienda_id": self.vivienda.id, "default_seguimiento": "falso",
               "default_motivo_descarte": "falso", "default_fecha_archivo": HOY, "default_fecha_escalada": HOY,
               "default_fecha_vencimiento_2": HOY, "default_revisor_suplente_id": self.suplente.id, "default_sin_foto": False,
               "default_motivo_sin_foto": "falso", "default_tiene_clip": True}
        v = self.vals()
        r = self.env["condo.incidencia"].with_user(self.bot).with_context(**ctx).recibir_evento(dict(v, tiene_foto=False))
        inc = self.env["condo.incidencia"].browse(r["id"])
        self.assertEqual(inc.estado, "nueva")
        for campo in ("revisor_id", "vivienda_id", "seguimiento", "motivo_descarte", "fecha_archivo", "fecha_escalada",
                      "fecha_vencimiento_2", "revisor_suplente_id", "tiene_clip"):
            self.assertFalse(inc[campo], "default_%s del contexto se colo en la incidencia" % campo)
        self.assertTrue(inc.sin_foto)
        self.assertNotEqual(inc.motivo_sin_foto, "falso")

    # ---- #14 evidencia: default_* y binario que no es imagen ----
    def test_14_evidencia_ignora_default_del_contexto(self):
        inc, v = self.crea()
        self.env["condo.incidencia"].with_user(self.bot).with_context(
            default_origen="export", default_fecha_purga=HOY, default_eliminada_en_frigate=True, default_fecha_alta="2000-01-01 00:00:00"
        ).recibir_evento(dict(v, foto=self.foto_b64(), actualizar=True))
        ev = inc.evidencia_ids
        self.assertEqual(len(ev), 1)
        self.assertEqual(ev.origen, "conector")
        self.assertFalse(ev.fecha_purga)
        self.assertFalse(ev.eliminada_en_frigate)
        self.assertGreater(str(ev.fecha_alta), "2025-01-01")

    def test_14b_foto_que_no_es_imagen_se_rechaza(self):
        for carga in (b"<svg xmlns='http://www.w3.org/2000/svg'><script>alert(1)</script></svg>", b"<html><body>x</body></html>",
                      b"MZ\x90\x00 ejecutable", b"GIF89a....", b""):
            inc, v = self.crea()
            intenta(self, lambda: self.env["condo.incidencia"].with_user(self.bot).recibir_evento(
                dict(v, foto=base64.b64encode(carga).decode(), actualizar=True)))
            self.assertFalse(inc.evidencia_ids, "se guardo como foto: %r" % carga[:20])
            self.assertTrue(inc.sin_foto)

    def test_14c_png_y_jpeg_validos_pasan(self):
        for firma in (b"\xff\xd8\xff\xe0" + b"\x00" * 20, b"\x89PNG\r\n\x1a\n" + b"\x00" * 20):
            inc, v = self.crea(foto=base64.b64encode(firma).decode())
            self.assertFalse(inc.sin_foto)
            self.assertEqual(len(inc.evidencia_ids), 1)

    # ---- #13(c): tipos y longitudes ----
    def test_13c_entrada_con_tipos_y_longitudes_acotados(self):
        malos = [{"camara": "c" * 5000}, {"etiqueta": "e" * 5000}, {"frigate_id": "f" * 5000}, {"puntaje_max": "abc"},
                 {"puntaje_max": float("inf")}, {"puntaje_max": 7.5}, {"puntaje_max": -1}, {"puntaje_max": True},
                 {"suprimidos_previos": -3}, {"suprimidos_previos": "x"}, {"suprimidos_previos": 10 ** 12},
                 {"camara": ["a"]}, {"etiqueta": {"a": 1}}, {"tiene_clip": "si"}, {"foto": 12345}, {"foto": ["x"]},
                 {"inicio": 123}, {"detectado_en": ["x"]}]
        for m in malos:
            n = self.env["condo.incidencia"].search_count([])
            e = intenta(self, lambda: self.env["condo.incidencia"].with_user(self.bot).recibir_evento(self.vals(**m)))
            self.assertIsNotNone(e, "se acepto la entrada %r" % (m,))
            self.assertEqual(self.env["condo.incidencia"].search_count([]), n, "se creo con %r" % (m,))

    def test_13d_regla_inactiva_no_recibe_eventos(self):
        self.regla.sudo().activa = False
        n = self.env["condo.incidencia"].search_count([])
        e = intenta(self, lambda: self.env["condo.incidencia"].with_user(self.bot).recibir_evento(self.vals()))
        self.assertIsNotNone(e, "se acepto un evento de una regla inactiva")
        self.assertEqual(self.env["condo.incidencia"].search_count([]), n)

    # ---- N1: el Revisor no reescribe estado ni campos de control por write ----
    def test_n1_revisor_no_reabre_ni_salta_acciones(self):
        for como in ("archivada_sin_revisar", "confirmada", "descartada"):
            inc, _ = self.crea()
            self._cierra(inc, como)
            for destino in ("nueva", "en_revision", "descartada", "confirmada", "escalada"):
                if destino == como:
                    continue
                intenta(self, lambda: inc.with_user(self.revisor).write({"estado": destino}))
                self.assertEqual(inc.estado, como, "el Revisor cambio %s -> %s por write" % (como, destino))

    def test_n1_revisor_no_confirma_por_write_directo(self):
        inc, _ = self.crea()
        inc.vivienda_id = self.vivienda
        intenta(self, lambda: inc.with_user(self.revisor).write({"estado": "confirmada"}))
        self.assertEqual(inc.estado, "nueva", "confirmada sin pasar por action_confirmar (sin nota ni cierre de actividades)")
        intenta(self, lambda: inc.with_user(self.revisor).write({"estado": "en_revision"}))
        self.assertEqual(inc.estado, "nueva")

    def test_n1_revisor_no_escribe_campos_de_control(self):
        inc, _ = self.crea()
        antes = {c: inc[c] for c in ("fecha_vencimiento", "fecha_archivo", "sin_foto", "frigate_id", "camara", "puntaje_max", "regla_id")}
        ataques = {"fecha_vencimiento": "2099-01-01 00:00:00", "fecha_archivo": HOY, "sin_foto": False, "frigate_id": "otro",
                   "camara": "otra", "puntaje_max": 0.01, "regla_id": self.env.ref("condo_incidencias.regla_n2").id}
        for c, valor in ataques.items():
            intenta(self, lambda: inc.with_user(self.revisor).write({c: valor}))
            self.assertEqual(inc[c], antes[c], "el Revisor reescribio %s por write" % c)

    def test_n1_campos_libres_del_revisor_siguen_funcionando(self):
        inc, _ = self.crea()
        i = inc.with_user(self.revisor)
        i.write({"seguimiento": "nota", "vivienda_id": self.vivienda.id, "motivo_descarte": "x"})
        self.assertEqual(inc.seguimiento, "nota")
        i.action_abrir()
        i.action_confirmar()
        self.assertEqual(inc.estado, "confirmada")

    def test_n1_cron_sigue_pudiendo_escalar_y_archivar(self):
        inc, _ = self.crea()
        inc.sudo().fecha_vencimiento = "2000-01-01"
        self.env["condo.incidencia"]._cron_escalar_y_archivar()
        self.assertEqual(inc.estado, "escalada")
        inc.sudo().fecha_vencimiento_2 = "2000-01-01"
        self.env["condo.incidencia"]._cron_escalar_y_archivar()
        self.assertEqual(inc.estado, "archivada_sin_revisar")

    def test_n1_create_no_admite_estado_distinto_de_nueva(self):
        n = self.env["condo.incidencia"].search_count([])
        e = intenta(self, lambda: self.env["condo.incidencia"].with_user(self.revisor).create(
            {"frigate_id": "z", "camara": "c", "regla_id": self.regla.id, "estado": "en_revision"}))
        self.assertIsNotNone(e)
        self.assertEqual(self.env["condo.incidencia"].search_count([]), n)

    # ---- N3: contexto hostil en el resto de las entradas del bot ----
    def test_n3_alerta_ignora_contexto(self):
        inactivo = self.env["res.users"].with_context(no_reset_password=True).create(
            {"name": "adm inactivo", "login": "adm_inactivo", "group_ids": [(6, 0, [self.env.ref("base.group_user").id,
             self.env.ref("condo_incidencias.condo_administrador").id])]})
        inactivo.active = False
        r = self.env["condo.alerta"].with_user(self.bot).with_context(
            active_test=False, default_fecha="2000-01-01 00:00:00", default_detalle="falso", tracking_disable=True).recibir_alerta(
            {"summary": "alerta N3", "note": "texto"})
        a = self.env["condo.alerta"].browse(r["id"])
        self.assertGreater(str(a.fecha), "2025-01-01")
        self.assertEqual(a.detalle, "texto")
        self.assertFalse(a.activity_ids.filtered(lambda x: x.user_id == inactivo), "actividad asignada a un administrador inactivo")
        self.assertTrue(a.activity_ids.filtered(lambda x: x.user_id == self.admin))

    # ---- dudosas: recibir_alerta ----
    def test_alerta_escapa_html_y_limita(self):
        malo = '<a href="https://phishing.example/login">Pulse aqui</a><img src="https://x.example/p.png"/>' + "A" * 9000
        r = self.env["condo.alerta"].with_user(self.bot).recibir_alerta({"summary": "S" * 900, "note": malo})
        a = self.env["condo.alerta"].browse(r["id"])
        self.assertLessEqual(len(a.name), 200)
        self.assertLessEqual(len(a.detalle), 2000)
        act = a.activity_ids.filtered(lambda x: x.user_id == self.admin)
        self.assertTrue(act)
        nota = act[0].note or ""
        self.assertNotIn("<a ", nota, "enlace de suplantacion en la bandeja del Administrador")
        self.assertNotIn("<img", nota)
        self.assertLessEqual(len(nota), 2400)

    def test_alerta_rechaza_tipos(self):
        for v in ({"summary": ["x"]}, {"summary": "ok", "note": {"a": 1}}, {"summary": 5}):
            n = self.env["condo.alerta"].search_count([])
            intenta(self, lambda: self.env["condo.alerta"].with_user(self.bot).recibir_alerta(v))
            self.assertEqual(self.env["condo.alerta"].search_count([]), n, "se creo con %r" % (v,))

    # ---- dudosas: marcar_resultado ----
    def _orden(self, estado="pendiente", motivo="descartada"):
        inc, _ = self.crea()
        return self.env["condo.orden_borrado"].sudo().create({"incidencia_id": inc.id, "motivo": motivo, "estado": estado})

    def test_orden_transiciones_validas(self):
        O = self.env["condo.orden_borrado"].with_user(self.bot)
        o = self._orden()
        O.marcar_resultado(o.id, "ejecutada")
        self.assertEqual(o.estado, "ejecutada")
        self.assertEqual(o.intentos, 1)
        self.assertTrue(o.fecha_confirmacion)
        f = self._orden(motivo="vencida")
        O.marcar_resultado(f.id, "fallida")
        self.assertEqual(f.estado, "fallida")
        self.assertFalse(f.fecha_confirmacion)

    def test_orden_no_se_reabre_ni_se_cambia_el_resultado(self):
        O = self.env["condo.orden_borrado"].with_user(self.bot)
        for inicial, nuevo in (("ejecutada", "fallida"), ("ejecutada", "ejecutada"), ("fallida", "ejecutada"), ("fallida", "fallida")):
            o = self._orden(estado=inicial, motivo="plazo" if (inicial, nuevo) == ("fallida", "fallida") else "archivada")
            o.sudo().write({"intentos": 3})
            ant = (o.estado, o.intentos, o.fecha_confirmacion)
            e = intenta(self, lambda: O.marcar_resultado(o.id, nuevo))
            self.assertIsNotNone(e, "%s -> %s aceptado" % (inicial, nuevo))
            self.assertEqual((o.estado, o.intentos, o.fecha_confirmacion), ant)

    def test_orden_id_debe_ser_entero(self):
        o = self._orden()
        for malo in ([o.id], [o.id, o.id + 1], "1", True, None, 1.5):
            e = intenta(self, lambda: self.env["condo.orden_borrado"].with_user(self.bot).marcar_resultado(malo, "ejecutada"))
            self.assertIsNotNone(e, "orden_id %r aceptado" % (malo,))
        self.assertEqual(o.estado, "pendiente")

    # ---- dudosas: suplente ----
    def test_suplente_debe_ser_revisor_interno(self):
        sin_grupo = self.env["res.users"].with_context(no_reset_password=True).create(
            {"name": "supl portal", "login": "supl_portal", "group_ids": [(6, 0, [self.env.ref("base.group_portal").id])]})
        interno_sin_rol = self.sin_rol
        for u in (sin_grupo, interno_sin_rol, self.admin, self.consulta):
            self.env["ir.config_parameter"].sudo().set_param("condo.revisor_suplente", u.login)
            inc, _ = self.crea()
            inc.sudo().fecha_vencimiento = "2000-01-01"
            self.env["condo.incidencia"]._cron_escalar_y_archivar()
            self.assertEqual(inc.estado, "escalada")
            self.assertFalse(inc.revisor_suplente_id, "suplente %s sin grupo Revisor aceptado" % u.login)
            self.assertFalse(inc.activity_ids.filtered(lambda a: a.user_id == u and "Escalada" in (a.summary or "")))

    def test_suplente_valido_sigue_funcionando(self):
        inc, _ = self.crea()
        inc.sudo().fecha_vencimiento = "2000-01-01"
        self.env["condo.incidencia"]._cron_escalar_y_archivar()
        self.assertEqual(inc.revisor_suplente_id, self.suplente)
        self.assertTrue(inc.activity_ids.filtered(lambda a: a.user_id == self.suplente))
