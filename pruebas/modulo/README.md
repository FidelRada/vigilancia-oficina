# pruebas/modulo (repo oficina)
Las pruebas del módulo `condo_incidencias` viven junto al código: `servicios/odoo/addons/condo_incidencias/tests/`. Se corren dentro de Odoo con la pila arriba:
`scripts/odoo_db.sh --pruebas --bd condo_dist_nueva` (recrea una base desechable, instala el módulo sin datos de demostración de Odoo y corre `--test-tags /condo_incidencias`)
o, sobre una base ya instalada, `scripts/odoo_test.sh "/condo_incidencias"`.

Referencia de mvp2 (c0b117f): 279 pruebas, 0 fallos. Aquí se agregan 9 en `tests/test_clip_ca.py` (parámetro `condo.conector_ca`): total esperado **288**.
**En D0/D1 NO se ejecutaron**: quedan para D2.
