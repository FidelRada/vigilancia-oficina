import base64
import json
from datetime import datetime, timedelta, timezone

from odoo import fields
from odoo.tests.common import HttpCase, TransactionCase, new_test_user


def iso(dt):
    """fecha_hora en ISO 8601 con huso -04:00 (America/La_Paz), como la manda el conector (Fase 4)."""
    return (dt - timedelta(hours=4)).strftime("%Y-%m-%dT%H:%M:%S-04:00")


JPEG = b"\xff\xd8\xff\xe0" + b"\x00" * 64 + b"\xff\xd9"


class CondoCase(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        E = cls.env
        cls.admin = new_test_user(E, "t_admin", groups="base.group_user,condo_incidencias.condo_administrador", context={"no_reset_password": True})
        cls.revisor = new_test_user(E, "t_revisor", groups="base.group_user,condo_incidencias.condo_revisor", context={"no_reset_password": True})
        cls.suplente = new_test_user(E, "t_suplente", groups="base.group_user,condo_incidencias.condo_revisor", context={"no_reset_password": True})
        cls.consulta = new_test_user(E, "t_consulta", groups="base.group_user,condo_incidencias.condo_consulta", context={"no_reset_password": True})
        cls.residente = new_test_user(E, "t_residente", groups="base.group_portal,condo_incidencias.condo_residente", context={"no_reset_password": True})
        cls.sin_rol = new_test_user(E, "t_sinrol", groups="base.group_user", context={"no_reset_password": True})
        cls.bot = E.ref("condo_incidencias.usuario_bot")
        for u in (cls.revisor, cls.suplente, cls.consulta, cls.admin):
            u.notification_type = "inbox"
        E["ir.config_parameter"].sudo().set_param("condo.revisor_suplente", cls.suplente.login)
        cls.regla = E.ref("condo_incidencias.regla_n1")
        cls.vivienda = E["condo.vivienda"].create({"name": "Casa test (sintetica)"})
        cls._n = 0

    def vals(self, **kw):
        type(self)._n += 1
        v = {"frigate_id": "1730000000.%03d-t" % self._n, "regla": "N1_FUERA_HORARIO", "camara": "cam1", "zona": "piscina",
             "etiqueta": "person", "puntaje_max": 0.7, "inicio": "2031-03-02T23:00:00-04:00", "fin": None, "tiene_foto": True,
             "tiene_clip": False, "detectado_en": "2031-03-02T23:00:06-04:00",
             "clave_idempotencia": "x|N1_FUERA_HORARIO"}
        v.update(kw)
        return v

    def crea(self, **kw):
        v = self.vals(**kw)
        r = self.env["condo.incidencia"].with_user(self.bot).recibir_evento(v)
        return self.env["condo.incidencia"].browse(r["id"]), v

    def foto_b64(self, n=None):
        return base64.b64encode(JPEG if n is None else b"\xff" * n).decode()


class CondoHttpCase(CondoCase, HttpCase):
    """Igual que CondoCase pero con cliente HTTP (HttpCase): rutas /web/*, /json/2 y controladores propios. Los usuarios de prueba
    reciben una contrasena conocida (PW) y una clave de API (para JSON-2) solo dentro de la transaccion de la prueba."""
    PW = "Prueba-T3-1x"

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.perfiles = {"revisor": cls.revisor, "consulta": cls.consulta, "residente": cls.residente, "admin": cls.admin,
                        "bot": cls.bot, "sin_rol": cls.sin_rol}
        cls.claves = {}
        for nombre, u in cls.perfiles.items():
            u.sudo().password = cls.PW      # el bot tambien: se mide que, aun con sesion web, no obtendria nada
            cls.claves[nombre] = cls.env["res.users.apikeys"].with_user(u).sudo()._generate(
                None, "t3 prueba", datetime.now() + timedelta(days=1))

    def entra(self, perfil):
        """Abre sesion web con ese perfil (None = anonimo)."""
        self.opener.cookies.clear()
        if perfil is not None:
            self.authenticate(self.perfiles[perfil].login, self.PW)

    def json2(self, perfil, modelo, metodo, cuerpo):
        """POST /json/2/<modelo>/<metodo> con la clave de API del perfil (None = sin clave). Devuelve (codigo, texto)."""
        h = {"Content-Type": "application/json", "X-Odoo-Database": self.env.cr.dbname}
        if perfil is not None:
            h["Authorization"] = "bearer " + self.claves[perfil]
        self.opener.cookies.clear()
        r = self.url_open("/json/2/%s/%s" % (modelo, metodo), data=json.dumps(cuerpo), headers=h)
        return r.status_code, r.text
