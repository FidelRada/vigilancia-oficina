"""T4.1: zonas exterior/interior por camara en condo.zona y par contiguo (reciproco, misma camara, tipos opuestos)."""
from odoo.exceptions import ValidationError
from odoo.tests.common import tagged

from .comun import CondoCase


@tagged("post_install", "-at_install")
class TestZonasAcceso(CondoCase):
    """T4.1: zonas exterior/interior por camara en condo.zona y par contiguo."""

    def zona(self, nombre, camara, tipo, **kw):
        return self.env["condo.zona"].create(dict({"name": nombre, "camara": camara, "tipo": tipo, "finalidad": "t41 sintetica"}, **kw))

    def test_zonas_de_acceso_de_la_camara_cargadas_y_contiguas(self):
        ext = self.env.ref("condo_incidencias.zona_acc_exterior")
        inte = self.env.ref("condo_incidencias.zona_acc_interior")
        self.assertEqual((ext.tipo, inte.tipo, ext.camara, inte.camara), ("acceso_exterior", "acceso_interior", "cam1", "cam1"))
        self.assertEqual((ext.contigua_id, inte.contigua_id), (inte, ext))

    def rechaza(self, regex, f):
        """La restriccion falla DESPUES de escribir: el savepoint deshace la escritura y la prueba sigue sobre datos validos."""
        with self.assertRaisesRegex(ValidationError, regex):
            with self.env.cr.savepoint():
                f()
        self.env.invalidate_all()

    def test_par_valido_y_reciproco(self):
        a = self.zona("t41_ext", "t4-camA", "acceso_exterior")
        b = self.zona("t41_int", "t4-camA", "acceso_interior", contigua_id=a.id)
        self.assertEqual((a.contigua_id, b.contigua_id), (b, a), "declarar el par en un solo lado lo deja reciproco")
        b.contigua_id = False
        self.assertFalse(a.contigua_id, "quitar el par de un lado lo quita del otro")

    def test_par_de_otra_camara_se_rechaza(self):
        a = self.zona("t41_ext", "t4-camA", "acceso_exterior")
        self.rechaza("misma camara", lambda: self.zona("t41_int", "t4-camB", "acceso_interior", contigua_id=a.id))
        self.assertFalse(a.contigua_id)

    def test_par_del_mismo_tipo_o_con_norma_se_rechaza(self):
        a = self.zona("t41_ext", "t4-camA", "acceso_exterior")
        self.rechaza("tipos opuestos", lambda: self.zona("t41_ext2", "t4-camA", "acceso_exterior", contigua_id=a.id))
        self.rechaza("zonas de acceso", lambda: self.zona("t41_norma", "t4-camA", "norma", contigua_id=a.id))
        self.rechaza("si misma", lambda: a.write({"contigua_id": a.id}))

    def test_par_no_reciproco_se_rechaza(self):
        a = self.zona("t41_ext", "t4-camA", "acceso_exterior")
        b = self.zona("t41_int", "t4-camA", "acceso_interior", contigua_id=a.id)
        otra = self.zona("t41_int2", "t4-camA", "acceso_interior")
        with self.assertRaises(Exception):            # a ya es contigua de b: otra no puede apuntar a a (UNIQUE de la base)
            with self.env.cr.savepoint():
                otra.write({"contigua_id": a.id})
        self.env.invalidate_all()
        c = self.zona("t41_ext9", "t4-camA", "acceso_exterior")
        b.write({"contigua_id": False})
        d = self.zona("t41_int9", "t4-camA", "acceso_interior", contigua_id=c.id)       # c pasa a ser par de d
        with self.assertRaises(Exception):            # d ya es par de c: a no puede apuntarle (la reciprocidad queda garantizada por UNIQUE + reflejo)
            with self.env.cr.savepoint():
                a.write({"contigua_id": d.id})
        self.env.invalidate_all()
        self.assertEqual((c.contigua_id, d.contigua_id), (d, c))
        with self.assertRaises(Exception):            # y la misma zona no puede ser contigua de dos (UNIQUE)
            with self.env.cr.savepoint():
                self.zona("t41_int3", "t4-camA", "acceso_interior", contigua_id=c.id)

    def test_cambiar_el_tipo_despues_rompe_el_par_y_se_rechaza(self):
        a = self.zona("t41_ext", "t4-camA", "acceso_exterior")
        b = self.zona("t41_int", "t4-camA", "acceso_interior", contigua_id=a.id)
        self.rechaza("tipos opuestos", lambda: b.write({"tipo": "acceso_exterior"}))
        self.rechaza("misma camara", lambda: b.write({"camara": "t4-otra"}))
