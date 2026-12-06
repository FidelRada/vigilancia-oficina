# oficina (MVP distribuido: computadora de la oficina)

Proyecto Compose `condo_ofi`. Contenedores: `condo_ofi_postgres`, `condo_ofi_odoo` (Odoo 19 + módulo `condo_incidencias`) y `condo_ofi_proxy` (Caddy con TLS interno).
Base de datos: **`condo_dist`** (nunca la `condo` de mvp2). Origen: copia sin historial de `Final/mvp2` (commit `c0b117f`). La otra mitad es el repo hermano `camaras`;
el mapa y el orden de arranque están en `../README.md`. Cualquier cifra es «de una laptop; no extrapolable al servidor del condominio».


## Estado (2026-12-06)
Fases D0 a D5 hechas: separación, enlace HTTPS, pruebas D2 y D3 en una laptop, prueba D4 en tres VM (sin equipos físicos, sin GPU, sin cámara real; datos sintéticos, no extrapolables), pipeline DevSecOps y CI en GitHub Actions. Producción es `main`: exige PR y la aprobación humana en el entorno «produccion» (usada por primera vez en el PR n.º 2). El CD es manual con `devsecops/despliega.sh` y `rollback.sh`. Ver `LIMITES.md`, `RAMAS.md` y `evidencia_D4/`.

```
conector (camaras) ==(1) HTTPS + clave API del bot==> condo_ofi_proxy -> Odoo -> Postgres
Odoo (pide el clip) ==(2) HTTPS + token del clip==> proxy de camaras
```

## Qué se publica
**Un solo puerto:** `condo_ofi_proxy` (443 interno, sin puerto 80). Odoo 8069 y Postgres 5432 **nunca** se publican (`check_policy.py` lo exige).

| ENLACE | Publicación del proxy | Certificado válido para | `condo.conector_url` |
|---|---|---|---|
| `simulado` | `127.0.0.1:${PUERTO_OFICINA}` (38443) | `ofi.condo.local`, `localhost`, `127.0.0.1` | `https://cam.condo.local:8443` |
| `lan` | `${IP_OFICINA}:${PUERTO_OFICINA}` | lo anterior + `IP_OFICINA` (en el SAN) | `https://${IP_CAMARAS}:${PUERTO_CAMARAS}` |

Redes: `condo_ofi_core` (10.79.2.0/24, interna) para Postgres y Odoo; `enlace` (externa, no interna) para `odoo` y `proxy`. Simulado: `condo_dist_enlace` (10.80.0.0/24, compartida con cámaras);
`lan`: `condo_ofi_salida` (10.79.9.0/24).

**Decisión sobre la salida de Odoo hacia cámaras:** `odoo` se conecta además a la red de enlace (forma mínima: no hace falta un proxy de salida ni publicar nada), pero **escucha solo en su IP de `core`**
(`http_interface = 10.79.2.10`): desde la red de enlace solo se alcanza el 443 de `condo_ofi_proxy`. El costo, declarado en `LIMITES.md`: `odoo` gana salida a Internet por esa red y la garantía depende de la
aplicación, no de la red.

## Puesta en marcha (oficina primero; ver `../README.md` para el procedimiento completo)
```bash
cp .env.ejemplo .env                      # revisar ENLACE, IP_* y puertos (opcional: perfil.sh lo crea si falta)
scripts/gen_secrets.sh                    # secretos de ESTE lado; token_clip_servicio igual al de camaras (--token-desde ARCHIVO si ya existe alla)
scripts/perfil.sh oficina                 # valida, crea la red de enlace y levanta (la base aun no existe)
scripts/odoo_db.sh --recrea-base-confirmo # crea condo_dist con el modulo (sin datos de demostracion de Odoo) y rota las credenciales por defecto
scripts/gen_bot_key.sh --copia-a ../camaras/secrets      # clave de API del bot -> camaras (en dos computadoras: scp)
scripts/exporta_ca.sh                     # CA publica de la oficina -> cache/exporta/oficina_root.crt (copiar a camaras)
scripts/importa_ca.sh RUTA/camaras_root.crt              # CA publica de camaras -> cache/ca/camaras_root.crt (la lee Odoo en cada peticion de clip)
scripts/fija_enlace.sh                    # condo.conector_url y condo.conector_ca en la base (perfil.sh lo repite al arrancar si la base existe)
```
`scripts/perfil.sh --seco oficina` solo valida. `scripts/perfil.sh pipeline` apaga la pila (sin `-v`). Exige >= 2 GiB libres y toma el cerrojo `.pila.lock` (flock).

## Cambio de código (único): `condo.conector_ca`
`servicios/odoo/addons/condo_incidencias/controllers/clip.py` acepta el parámetro **opcional** `condo.conector_ca` (ruta a un archivo CA montado de solo lectura en `/ca`).
Si está fijado, el HTTPS hacia el proxy de cámaras se verifica solo con esa CA y con verificación de nombre (`ssl.create_default_context(cafile=...)`); archivo inexistente o ruta relativa:
503 sin detalles y sin consultar al conector; error del cafile al conectar: 502 sin detalles. Sin el parámetro, igual que en mvp2. Pruebas: `tests/test_clip_ca.py` (9; **no ejecutadas en D0/D1**, se corren en D2).
`data/parametros.xml` cambia solo el valor por defecto de `condo.conector_url` a `https://cam.condo.local:8443` (el conector ya no está en la misma red).

## Secretos (en `secrets/`, ignorado por git; nada de esto va a git ni a informes)
`postgres_password`, `odoo_admin_passwd`, `odoo_admin_clave` (solo de esta computadora); `token_clip_servicio` (compartido, igual en cámaras);
`odoo_bot_api_key` (la crea Odoo con `gen_bot_key.sh`; se copia a cámaras; caduca <= 90 días).

## Copias y restauración
`scripts/backup.sh` (volcado de `condo_dist`, purga a 90 días). `scripts/restore.sh COPIA.dump --libro libro.json`: el libro de borrados lo exporta cámaras
(`docker exec condo_cam_conector python -m conector_condo.cli libro --reaplicables`); sobre `condo_dist` exige `--sobre-base-confirmo` y `--conector-detenido-confirmo`.

## Pruebas y políticas
```bash
python3 devsecops/politica/check_policy.py                       # 0 incumplimientos
bash pruebas/pipeline/caso_politica.sh                           # casos negativos sobre copias descartables
devsecops/pipeline.sh paso1                                      # gitleaks, semgrep, trivy (efimeros, sin red) y politica
scripts/odoo_db.sh --pruebas --bd condo_dist_nueva               # pruebas del modulo (D2; exigen la pila arriba)
```
`pruebas/modulo/` y `pruebas/distribuido/` guardan los guiones de D2. Límites: `LIMITES.md`.
