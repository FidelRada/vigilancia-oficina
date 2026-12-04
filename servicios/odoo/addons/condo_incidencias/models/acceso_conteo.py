"""T4.5: tres vistas de conteo del registro de accesos (por dia, por sentido y por camara). Son vistas SQL de solo lectura que cuentan
filas de `condo_registro_acceso`: no exponen nombre, residente ni clave, de modo que un conteo no se puede abrir por persona. Lo que la
purga a 30 dias borra del registro desaparece tambien de estas vistas (no guardan nada propio). Dia = dia local (America/La_Paz)."""
from odoo import fields, models
from odoo.tools import SQL

_LOCAL = "(fecha_hora AT TIME ZONE 'UTC' AT TIME ZONE 'America/La_Paz')::date"


def _crea_vista(modelo):
    # odoo.tools.SQL (Odoo 19): el nombre va como identificador citado y el cuerpo es el SQL constante de la clase
    modelo.env.cr.execute(SQL("DROP VIEW IF EXISTS %s", SQL.identifier(modelo._table)))
    modelo.env.cr.execute(SQL("CREATE VIEW %s AS %s", SQL.identifier(modelo._table), SQL(modelo._vista_sql)))


class CondoAccesoConteoDia(models.Model):
    _name = "condo.acceso_conteo_dia"
    _auto = False
    _description = "Conteo de accesos por dia"
    _order = "dia desc"
    _vista_sql = ("SELECT row_number() OVER (ORDER BY %s DESC)::int AS id, %s AS dia, count(*)::int AS total "
                  "FROM condo_registro_acceso GROUP BY %s" % (_LOCAL, _LOCAL, _LOCAL))

    dia = fields.Date("Dia (hora local)", readonly=True)
    total = fields.Integer("Accesos", readonly=True)

    def init(self):
        _crea_vista(self)


class CondoAccesoConteoSentido(models.Model):
    _name = "condo.acceso_conteo_sentido"
    _auto = False
    _description = "Conteo de accesos por sentido"
    _order = "sentido"
    _vista_sql = ("SELECT row_number() OVER (ORDER BY sentido)::int AS id, sentido, count(*)::int AS total "
                  "FROM condo_registro_acceso GROUP BY sentido")

    sentido = fields.Selection([("entrada", "Entrada"), ("salida", "Salida")], readonly=True)
    total = fields.Integer("Accesos", readonly=True)

    def init(self):
        _crea_vista(self)


class CondoAccesoConteoCamara(models.Model):
    _name = "condo.acceso_conteo_camara"
    _auto = False
    _description = "Conteo de accesos por camara"
    _order = "camara"
    _vista_sql = ("SELECT row_number() OVER (ORDER BY camara)::int AS id, camara, count(*)::int AS total "
                  "FROM condo_registro_acceso GROUP BY camara")

    camara = fields.Char("Camara", readonly=True)
    total = fields.Integer("Accesos", readonly=True)

    def init(self):
        _crea_vista(self)
