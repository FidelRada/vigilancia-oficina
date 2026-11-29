"""T3.14 (PT-RF-35, PT-RNF-44): sin reportes por persona ni campo de placa en el registro de accesos. Recorre vistas, acciones, filtros
guardados, exportaciones predefinidas y fields_get. Limite declarado (LIMITES.md): un usuario con lectura de accesos (Consulta) puede
pedir por ORM un read_group por `nombre`; la prueba no lo oculta, solo verifica que ninguna vista, accion, filtro ni exportacion lo ofrece."""
import re

from odoo.tests.common import tagged

from .comun import CondoCase

PLACA = re.compile(r"placa|plate|matricula|licence|license", re.I)
AGRUPA = re.compile(r"group_?by|groupby|\bgroup\b\s*=|expand", re.I)
PERSONA = {"nombre", "partner_id", "residente_id", "persona_id", "usuario_id", "sub_label"}
MODELO = "condo.registro_acceso"


@tagged("post_install", "-at_install")
class TestSinReportes(CondoCase):
    def vistas(self):
        return self.env["ir.ui.view"].sudo().with_context(active_test=False).search([("model", "=", MODELO)])

    def test_hay_vistas_que_enumerar(self):
        v = self.vistas()
        self.assertTrue(v, "no hay vistas de condo.registro_acceso: la prueba no mediria nada")
        self.assertIn("list", v.mapped("type"))

    def revisa_arch(self, arch, nombre):
        """Una vista no agrupa ni lleva campo de placa (se mira el nombre de los campos, no los textos: la descripcion del modelo dice 'sin placa')."""
        self.assertFalse(AGRUPA.search(arch or ""), "la vista %s agrupa: %s" % (nombre, (arch or "")[:200]))
        for campo in re.findall(r'<field[^>]*name="([^"]+)"', arch or ""):
            self.assertNotRegex(campo, PLACA, "la vista %s tiene el campo %s" % (nombre, campo))

    def revisa_vistas(self):
        for v in self.vistas():
            self.revisa_arch(v.arch_db, v.name)
        for tipo in ("list", "form", "search", "pivot", "graph", "kanban"):    # vistas combinadas (con herencia y por defecto)
            try:
                arch = self.env[MODELO].sudo().get_view(view_type=tipo)["arch"]
            except Exception:    # el tipo de vista no existe para el modelo: nada que revisar
                continue
            self.revisa_arch(arch, "combinada " + tipo)

    def test_ninguna_vista_agrupa_ni_muestra_placa(self):
        self.revisa_vistas()

    def test_acciones_sin_agrupacion_por_contexto(self):
        acc = self.env["ir.actions.act_window"].sudo().search([("res_model", "=", MODELO)])
        self.assertTrue(acc)
        for a in acc:
            self.assertFalse(AGRUPA.search(a.context or ""), "accion %s agrupa por contexto: %s" % (a.name, a.context))
            self.assertNotIn("pivot", a.view_mode)
            self.assertNotIn("graph", a.view_mode)
            self.assertNotIn("kanban", a.view_mode)
        # tampoco acciones de servidor, de cliente ni informes que apunten al modelo
        self.assertFalse(self.env["ir.actions.report"].sudo().search([("model", "=", MODELO)]))
        self.assertFalse(self.env["ir.actions.server"].sudo().search([("model_id.model", "=", MODELO)]))

    def test_sin_filtros_guardados_ni_exportaciones_predefinidas(self):
        self.assertFalse(self.env["ir.filters"].sudo().with_context(active_test=False).search([("model_id", "=", MODELO)]),
                         "hay filtros guardados (ir.filters) sobre el registro de accesos")
        self.assertFalse(self.env["ir.exports"].sudo().search([("resource", "=", MODELO)]),
                         "hay exportaciones predefinidas (ir.exports) del registro de accesos")

    def test_fields_get_sin_campo_de_placa(self):
        campos = self.env[MODELO].sudo().fields_get()
        for nombre, f in campos.items():
            self.assertNotRegex(nombre, PLACA)
            self.assertNotRegex(f.get("string") or "", PLACA)
        # el ultimo recurso: ningun modelo del modulo tiene campo de placa
        modelos = self.env["ir.model"].sudo().search([("model", "like", "condo.")])
        self.assertTrue(modelos)
        for m in modelos:
            for nombre, f in self.env[m.model].sudo().fields_get().items():
                self.assertNotRegex(nombre, PLACA, "%s.%s" % (m.model, nombre))

    def test_identidad_solo_como_columna_no_como_agrupacion_ofrecida(self):
        """El campo de persona existe como columna (nombre) pero ninguna vista lo usa para agrupar: se declara que el ORM si lo permite."""
        for v in self.vistas():
            for campo in PERSONA:
                self.assertNotRegex(v.arch_db or "", r'group_by[^>]*%s|groupby[^>]*%s' % (campo, campo))

    def test_mutacion_el_detector_encuentra_una_agrupacion_por_persona(self):
        """Prueba de la prueba: si alguien agrega una vista de busqueda que agrupa por nombre, la revision FALLA."""
        self.env["ir.ui.view"].sudo().create({
            "name": "t314 mala", "model": MODELO, "type": "search",
            "arch": '<search><filter name="por_persona" string="Por persona" context="{\'group_by\': \'nombre\'}"/></search>'})
        with self.assertRaises(AssertionError):
            self.revisa_vistas()

    def test_mutacion_el_detector_encuentra_un_campo_de_placa(self):
        with self.assertRaises(AssertionError):
            self.revisa_arch('<list><field name="placa_vehiculo"/></list>', "mutada")
        with self.assertRaises(AssertionError):
            self.revisa_arch('<pivot><field name="nombre" type="row"/><field name="license_plate"/></pivot>', "mutada2")
        self.revisa_arch('<list><field name="fecha_hora"/><field name="nombre"/></list>', "limpia")    # y una limpia no falla
