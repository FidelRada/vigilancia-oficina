# Pipeline DevSecOps local, repo oficina (paso 1)

- Fecha: 2026-12-04 (corrida 07:07 -04:00, después de camaras)
- Commit: fb2e71a (rama feature/d4-vm)
- Comando: `devsecops/pipeline.sh paso1`, ejecutado por etapas (ver "Límites"): `scripts/perfil.sh pipeline`, `pipeline.sh gitleaks`, `pipeline.sh semgrep`, `pipeline.sh politica`. Trivy no se ejecutó.
- Verificaciones previas: RAM disponible ~11,1 GiB; disco libre 129 GiB; sin contenedores `condo_cam_*` ni `condo_ofi_*`. El flock es `.pila.lock` (en `scripts/perfil.sh`), sin otro proceso en espera. Este repo no construye imágenes propias (`IMAGENES_PROPIAS` vacío).
- Duración: ~4 s (perfil + Gitleaks + Semgrep + política).
- Salida cruda: `evidencia_D4/pipeline_oficina_salida.txt`.

## Resultado por etapa

| Etapa | Resultado | Cifras |
|---|---|---|
| Perfil pipeline | OK | configuración válida |
| Gitleaks, árbol | OK | ~2,91 MB escaneados, 0 fugas |
| Gitleaks, historial | OK | 13 commits, 0 fugas |
| Semgrep | FALLA (política: 2 ALTA) | 2 ALTA, 67 MEDIA, 0 errores de ejecución |
| Trivy fs | NO EJECUTADA | falta el volumen `condo_ofi_trivy_cache` |
| Trivy imagen | no aplica | sin imágenes propias |
| check_policy | OK | 0 incumplimientos |

`paso1` completo se habría detenido en Semgrep. La política se corrió aparte.

## Hallazgos de Semgrep (sin valores secretos)

- ALTA `condo.sql-por-concatenacion` (2): `servicios/odoo/addons/condo_incidencias/models/acceso_conteo.py:10` y `:11`. `DROP VIEW` / `CREATE VIEW` formateados con `_table` y `_vista_sql` del propio modelo (constantes del código, no entrada externa). Pendiente de decisión humana.
- MEDIA `condo.sudo-sin-control` (67, única regla de nivel medio) bajo `servicios/odoo/addons/condo_incidencias/`: `models/incidencia.py` 22, `models/conservacion_copia.py` 11, `models/orden_borrado.py` 9, `models/acceso_consentimiento.py` 8, `controllers/clip.py` 7, `models/conservacion.py` 4, `controllers/evidencia.py` 2, `models/alerta.py` 2, `models/bitacora_orden.py` 1, `models/imagen_referencia.py` 1.
- Los 67 medios los escribió el script en `revision_humana.md` (versionado; queda modificado en el árbol, +67 líneas, sin commit).

## Trivy

- Base de vulnerabilidades: no disponible. No existe el volumen `condo_ofi_trivy_cache`. No se descargó ni se creó. Fecha UpdatedAt/DownloadedAt: no disponible.

## Límites

- Trivy fs no se ejecutó: sin análisis de vulnerabilidades en dependencias.
- `IMAGENES_TERCEROS` de oficina es `odoo:19.0-20261112`, `postgres:16.16-alpine` y `caddy:2.11.8-alpine`; no se escanearon (`pipeline.sh trivy-terceros` no corrido, sin base). Frigate y mediamtx no están en este repo, sino en camaras (donde sí figuran en su lista).
- Gitleaks con `--redact`; Semgrep excluye `evidencia`, `entorno`, `secrets`, `cache` y `.git`. Los controles verifican, no garantizan.
- `.github/workflows/` y `RAMAS.md` (otros agentes) no existían en el momento del escaneo; no aparecen en los resultados.
- No se corrigió código, no hubo commit ni cambio de rama.

## Segunda corrida (tras corrección)

- Fecha: 2026-12-04 (09:53 -04:00, según la salida cruda). Rama `feature/d4-vm`, sin commit. Comando: `devsecops/pipeline.sh paso1`. Salida cruda: `pipeline_oficina_salida.txt` (sección «SEGUNDA CORRIDA»). Duración ~5 s.
- Corrección: `acceso_conteo.py` (`_crea_vista`) usa `odoo.tools.SQL` de Odoo 19 con `SQL.identifier(modelo._table)` y `SQL(modelo._vista_sql)` (API comprobada antes en la imagen `odoo:19.0-20261112`). Las vistas no cambian.
- Pruebas del módulo: `scripts/odoo_db.sh --pruebas` (base `condo_dist_nueva`, solo postgres y odoo levantados con `perfil.sh`): **288 pruebas, 0 fallos, 0 errores** (~78 s). Los `ERROR` de `odoo.http` del registro son de pruebas que provocan errores a propósito. Después se apagó la pila (`perfil.sh pipeline`), sin borrar volúmenes. RAM disponible >= 11 GiB, disco 129 GiB libres.
- Base de Trivy (volumen `condo_ofi_trivy_cache`): **UpdatedAt=2026-12-04T07:08:40Z, DownloadedAt=2026-12-04T11:14:27Z**.

| Etapa | Resultado | Cifras |
|---|---|---|
| Perfil pipeline | OK | configuración válida |
| Gitleaks, árbol | OK | ~2,97 MB, 0 fugas |
| Gitleaks, historial | OK | 13 commits, 0 fugas |
| Semgrep | OK | 0 ALTA, 67 MEDIA, 0 errores de ejecución |
| Trivy fs (CRITICAL con corrección) | OK | 0; sin archivos de dependencias analizables («Not scanned») |
| Trivy imagen | no aplica | sin imágenes propias |
| check_policy | OK | 0 incumplimientos |
| Trivy terceros (`odoo`, `postgres`, `caddy`) | NO EJECUTADA | pendiente: escaneo de terceros por separado, con `trivy image` contra el daemon o en CI |

- Los 67 `condo.sudo-sin-control` están clasificados en `devsecops/politica/revision_sudo_d4.md` (61 «Justificado», 6 «A revisar», propuestas del agente; la confirmación final es del autor). `revision_humana.md` queda modificado (+67 líneas).
- CVE críticas con corrección: ninguna. No se crearon excepciones.
