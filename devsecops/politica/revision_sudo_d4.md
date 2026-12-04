# Revisión humana de Semgrep (D4, oficina): `condo.sudo-sin-control`

Semgrep (reglas locales de `devsecops/politica/semgrep/`) marca 67 usos de `sudo()` bajo `servicios/odoo/addons/condo_incidencias/` (nivel MEDIA; la
política no los bloquea, pero exige revisión humana). Esta tabla la **propuso el agente que ejecutó el pipeline D4 a partir de la lectura del código**
(no hubo auditor independiente en esta vuelta, a diferencia de `../mvp2/devsecops/politica/revision_sudo_fase2.md`). **La confirmación final de cada
fila es del autor y no está dada**: «Justificado» es una propuesta, no una aprobación. Las líneas son las de la corrida del 2026-12-04 (commit base
fb2e71a más la corrección de `acceso_conteo.py`); se mueven si el archivo cambia.

Resumen de la propuesta: 61 «Justificado» y 6 «A revisar». Nota: los dos ALTA de `acceso_conteo.py` se corrigieron antes con `odoo.tools.SQL`; no figuran aquí.

Convenciones: **bot** = métodos públicos que llama el usuario técnico `bot_conector` (entrada validada, contexto filtrado con `ctx_limpio`); **cron** = tarea
programada del servidor; **compute/privado** = método con prefijo `_` no llamable por RPC; **controlador** = ruta HTTP `auth=user` que decide con
`autoriza` (usuario real) antes de servir.

| # | Archivo:línea y método | Propuesta | Motivo (qué acota el `sudo()`) |
|---|---|---|---|
| 1 | `controllers/clip.py:161` `_param` (lectura de parámetro) | Justificado | lee un parámetro `condo.*` de `ir.config_parameter`, que un usuario normal no puede leer; solo lectura, clave fija |
| 2 | `controllers/clip.py:178` `clip`: localiza la incidencia por id | Justificado | controlador `auth=user`; solo `browse().exists()` para decidir; la autorización (`autoriza`, usuario real) se evalúa antes de servir y la bitácora se escribe antes (falla cerrado) |
| 3 | `controllers/clip.py:205` `_obtiene`: busca la copia del clip | Justificado | se llama solo tras `autoriza`; el Revisor no lee el binario por ACL directa |
| 4 | `controllers/clip.py:208` `_obtiene`: lee el binario | Justificado | mismo caso; solo tras `autoriza` |
| 5 | `controllers/clip.py:211` `_obtiene`: `_evidencia_vencida` | Justificado | lectura de plazo, tras `autoriza` |
| 6 | `controllers/clip.py:213` `_obtiene`: estado de la incidencia | Justificado | lectura de estado, tras `autoriza` |
| 7 | `controllers/clip.py:215` `_obtiene`: `frigate_id` | Justificado | lectura; luego se valida con lista blanca antes de pedir al conector con el token de servicio |
| 8 | `controllers/evidencia.py:49` `foto`: localiza la evidencia | Justificado | controlador; solo existencia; `autoriza` con el usuario real decide (ver F3-A2 de mvp2) |
| 9 | `controllers/evidencia.py:53` `foto`: lee el binario | Justificado | solo tras `autoriza` y de tipo foto; firma JPEG/PNG (ver F3-A3 de mvp2) |
| 10 | `models/acceso_consentimiento.py:78` `_resuelve_identidad`: cuenta homónimos (`active_test=False`) | A revisar | lee `res.partner` incluidos archivados para detectar homónimos; el contexto sale de código, pero conviene confirmar que solo se usa el conteo y no se devuelve nada del partner |
| 11 | `models/acceso_consentimiento.py:79` `_resuelve_identidad`: busca el consentimiento vigente | Justificado | método de bot (identidad del reconocimiento); el bot no tiene ACL sobre consentimientos; solo devuelve el id/partner necesario |
| 12 | `models/acceso_consentimiento.py:130` `recibir_acceso`: idempotencia por clave | Justificado | método de bot; entrada validada; solo busca por `clave_idempotencia` |
| 13 | `models/acceso_consentimiento.py:134` `recibir_acceso`: crea el registro | Justificado | método de bot; campos explícitos y validados, contexto filtrado (ya corregido en Fase 2, fila 1 de `revision_sudo_fase2.md`) |
| 14 | `models/acceso_consentimiento.py:206` `_revoca`: borra imágenes de referencia | A revisar | borra datos biométricos sintéticos al revocar; justificado por el derecho de revocación (solo Administrador), pero es un borrado bajo `sudo()`: confirmar que `_revoca` no es alcanzable por otro grupo |
| 15 | `models/acceso_consentimiento.py:207` `_revoca`: desvincula registros de acceso del partner | A revisar | escribe sobre el registro de accesos; mismo punto que la fila anterior |
| 16 | `models/acceso_consentimiento.py:259` `agregar_imagen_referencia`: tope de 5 imágenes | Justificado | lectura del conteo; el método exige Administrador (confirmar en la prueba correspondiente) |
| 17 | `models/acceso_consentimiento.py:261` `agregar_imagen_referencia`: crea la imagen | A revisar | la creación pasa por la restricción de bytes sintéticos de `imagen_referencia`; confirmar el grupo que puede llamar al método |
| 18 | `models/alerta.py:29` `recibir_alerta`: crea la alerta | Justificado | bot; `html_escape`, tipos y longitudes validados (fila 3 de la Fase 2) |
| 19 | `models/alerta.py:31` `recibir_alerta`: administradores activos | Justificado | lectura del grupo para avisar; `.filtered("active")` (fila 4 de la Fase 2) |
| 20 | `models/bitacora_orden.py:26` `registrar`: escribe la bitácora | Justificado | único punto de escritura, `@api.private`, valida `tipo` y `resultado` (F3-A1 de mvp2) |
| 21 | `models/conservacion.py:46` `_escala`: lee `condo.escala_tiempo` | Justificado | lee un parámetro `condo.*` de `ir.config_parameter`, que un usuario normal no puede leer; solo lectura, clave fija |
| 22 | `models/conservacion.py:59` `_dias_conservacion`: lee días de conservación | Justificado | lee un parámetro `condo.*` de `ir.config_parameter`, que un usuario normal no puede leer; solo lectura, clave fija |
| 23 | `models/conservacion.py:74` `_cron_conservacion`: `S = ctx_limpio(self).sudo()` | Justificado | cron del servidor (`_exige_servidor`); contexto limpio; purga por plazo sin usuario interactivo |
| 24 | `models/conservacion.py:117` `_purga_vencidos`: `S = ctx_limpio(self).sudo()` | Justificado | purga por plazo desde el cron (`_exige_servidor`); contexto limpio |
| 25 | `models/conservacion_copia.py:53` `_chequea_servicio_estricto`: login del usuario de servicio | Justificado | lee un parámetro `condo.*` de `ir.config_parameter`, que un usuario normal no puede leer; solo lectura, clave fija |
| 26 | `models/conservacion_copia.py:61` `_evidencia_vencida`: órdenes de borrado vivas | Justificado | solo cuenta órdenes (`search_count`), compute interno |
| 27 | `models/conservacion_copia.py:66` `_ids_evidencia_vencida`: ids con orden de caducidad | Justificado | lectura de ids para filtrar; método privado |
| 28 | `models/conservacion_copia.py:78` `listar_confirmadas_sin_copia` | Justificado | método del bot; devuelve solo los ids/campos que necesita para pedir la copia (confirmar con el autor que no devuelve más campos de los necesarios) |
| 29 | `models/conservacion_copia.py:116` `_valida_clip`: parámetro de tolerancia sintética | Justificado | lee un parámetro `condo.*` de `ir.config_parameter`, que un usuario normal no puede leer; solo lectura, clave fija |
| 30 | `models/conservacion_copia.py:141` `recibir_clip`: lee `copia_irrecuperable` | Justificado | bot; lectura del estado de la incidencia, tras validar la entrada |
| 31 | `models/conservacion_copia.py:143` `recibir_clip`: carga la incidencia | Justificado | bot; el bot no ve las incidencias por ACL |
| 32 | `models/conservacion_copia.py:149` `recibir_clip`: crea la evidencia (clip) | Justificado | bot; `parece_mp4`, tamaño máximo y contexto limpio; el binario no se lee de vuelta |
| 33 | `models/conservacion_copia.py:153` `recibir_clip`: crea la orden de borrado | Justificado | misma transacción; las órdenes solo las crea el servidor (ACL de solo lectura para humanos) |
| 34 | `models/conservacion_copia.py:182` `marcar_copia_irrecuperable`: carga la incidencia | Justificado | bot; verifica estado antes de marcar (confirmar el motivo validado) |
| 35 | `models/conservacion_copia.py:189` `marcar_copia_irrecuperable`: órdenes | Justificado | solo crea/lee órdenes de la incidencia |
| 36 | `models/imagen_referencia.py:30` `_check_sintetica`: `for r in self.sudo()` | A revisar | `sudo()` dentro de una restricción solo para leer `datos`. Verificado por el auditor: **es necesario**, porque `datos` lleva `groups="condo_incidencias.condo_binario"` (grupo técnico sin usuarios) y sin `sudo()` la lectura lanzaría AccessError; no eliminar (queda como Justificado propuesto) |
| 37 | `models/incidencia.py:131` `_param_float` | Justificado | lee un parámetro `condo.*` de `ir.config_parameter`, que un usuario normal no puede leer; solo lectura, clave fija |
| 38 | `models/incidencia.py:148` `_chequea_servicio`: login del usuario de servicio | Justificado | lee un parámetro `condo.*` de `ir.config_parameter`, que un usuario normal no puede leer; solo lectura, clave fija |
| 39 | `models/incidencia.py:197` `_escribe`: registra la transición | Justificado | bitácora de transiciones; `fecha` explícita y contexto limpio (fila 9 de la Fase 2) |
| 40 | `models/incidencia.py:222` `action_confirmar`: nota en la vivienda | Justificado | solo tras `_exige_revisor`; `html_escape` (fila 10 de la Fase 2) |
| 41 | `models/incidencia.py:226` `action_confirmar`: cierra actividades | Justificado | solo cierra las actividades de la propia incidencia (fila 11) |
| 42 | `models/incidencia.py:236` `action_descartar`: cierra actividades | Justificado | igual que el anterior (fila 12) |
| 43 | `models/incidencia.py:244` `_borra_evidencia_y_ordena`: borra la evidencia | Justificado | el Revisor no tiene permiso de borrado; método privado, solo tras descartar/archivar (F3-C1 de mvp2) |
| 44 | `models/incidencia.py:245` `_borra_evidencia_y_ordena`: marca `sin_foto` | Justificado | mismo método |
| 45 | `models/incidencia.py:246` `_borra_evidencia_y_ordena`: crea la orden | Justificado | solo el servidor crea órdenes (F3-C2 de mvp2) |
| 46 | `models/incidencia.py:309` `recibir_evento`: `S = self.sudo()` | Justificado | bot; guarda de estado, tipos y rangos validados, regla inactiva rechazada (fila 13 de la Fase 2) |
| 47 | `models/incidencia.py:365` `_foto_ya_purgada`: órdenes | Justificado | compute interno; solo cuenta |
| 48 | `models/incidencia.py:371` `_original_ordenado_a_borrar`: órdenes | Justificado | compute interno; solo cuenta |
| 49 | `models/incidencia.py:398` `_adjunta_foto`: crea la evidencia | Justificado | bot; JPEG/PNG por firma, solo incidencias abiertas (fila 14) |
| 50 | `models/incidencia.py:405` `_revisores`: parámetro del suplente | Justificado | lee un parámetro `condo.*` de `ir.config_parameter`, que un usuario normal no puede leer; solo lectura, clave fija |
| 51 | `models/incidencia.py:406` `_revisores`: usuarios del grupo Revisor | Justificado | lectura del grupo; filtra activo, interno y distinto del suplente (fila 22) |
| 52 | `models/incidencia.py:411` `_avisa_revisores`: huso horario | Justificado | lee un parámetro `condo.*` de `ir.config_parameter`, que un usuario normal no puede leer; solo lectura, clave fija |
| 53 | `models/incidencia.py:419` `_avisa_revisores`: `activity_schedule` | Justificado | crea el aviso para los revisores (fila 18) |
| 54 | `models/incidencia.py:435` `_cron_escalar_y_archivar`: `S = self.sudo()` | Justificado | cron; las transiciones pasan por la tabla de estados (fila 20) |
| 55 | `models/incidencia.py:437` `_cron_escalar_y_archivar`: parámetro del suplente | Justificado | lee un parámetro `condo.*` de `ir.config_parameter`, que un usuario normal no puede leer; solo lectura, clave fija |
| 56 | `models/incidencia.py:438` `_cron_escalar_y_archivar`: busca al suplente | Justificado | cron; el suplente se valida como interno, activo y Revisor (fila 22) |
| 57 | `models/incidencia.py:474` `_cron_metadatos`: incidencias archivadas viejas | Justificado | cron (fila 23) |
| 58 | `models/incidencia.py:476` `_cron_metadatos`: órdenes vivas | Justificado | solo lee qué incidencias tienen órdenes `pendiente`/`fallida` para no purgarlas (F3-C4 de mvp2) |
| 59 | `models/orden_borrado.py:43` `listar_pendientes` | Justificado | bot; contexto filtrado; devuelve solo los campos que el conector necesita (fila 5) |
| 60 | `models/orden_borrado.py:54` `marcar_resultado`: carga la orden | Justificado | bot; solo `pendiente` a `ejecutada`/`fallida` (fila 6) |
| 61 | `models/orden_borrado.py:68` `_crea_orden_para`: `S = self.sudo()` | Justificado | búsqueda-o-creación idempotente; método privado (F3-C2 de mvp2) |
| 62 | `models/orden_borrado.py:72` `_crea_orden_para`: `incidencia.sudo()` | Justificado | lectura de la incidencia para armar la orden |
| 63 | `models/orden_borrado.py:109` `_cron_reintenta_fallidas`: `S = self.sudo()` | Justificado | cron; reabre `fallida` con tope de rondas (F3-C3 de mvp2) |
| 64 | `models/orden_borrado.py:125` `_param_rondas` | Justificado | lee un parámetro `condo.*` de `ir.config_parameter`, que un usuario normal no puede leer; solo lectura, clave fija |
| 65 | `models/orden_borrado.py:131` `_alerta_al_administrador`: crea la alerta | Justificado | cron; una sola alerta tras agotar las rondas (F3-C3 de mvp2) |
| 66 | `models/orden_borrado.py:135` `_alerta_al_administrador`: administradores activos | Justificado | lectura del grupo para avisar; `.filtered("active")` |
| 67 | `models/orden_borrado.py:240` `_fija_estado_final`: crea la transición | A revisar | parte de `reaplicar_desde_libro` (reaplicación tras restaurar copia); escribe la transición sin pasar por la tabla de estados: confirmar que solo lo alcanza el bot con el libro firmado |

**Pendiente del autor:** confirmar o corregir cada fila, en especial las «A revisar». Ninguna se da por aprobada.

## Verificación del auditor (2026-12-04)

Contraste de la propuesta con el código (lectura de las líneas citadas; las líneas coinciden con las de Semgrep):

- Fila 10 (`_resuelve_identidad:78`): el `sudo()` solo alimenta `search_count`; no se devuelve nada del partner. Resuelta: Justificado.
- Filas 14 y 15 (`_revoca:206-207`): `_revoca` exige `env.su` o grupo Administrador (`AccessError` si no) y solo la alcanzan `write` con `vigente=False`, `action_revocar` y la ruta `env.su`. Resuelta: Justificado.
- Fila 16 y 17 (`agregar_imagen_referencia:259-261`): el método exige `has_group(G_ADMIN)` antes del `sudo()`. Resuelta: Justificado.
- Fila 36 (`imagen_referencia._check_sintetica:30`): la propuesta original era errónea (ver la fila); el `sudo()` es necesario.
- Fila 67 (`_fija_estado_final:240`): es método privado y su único llamador, `reaplicar_desde_libro`, exige `env.su` (`AccessError` para cualquier llamador RPC, bot incluido). Resuelta: Justificado, con el matiz de que el estado se fija sin pasar por la tabla de transiciones (por diseño de la restauración).
- Fila 43 (`_borra_evidencia_y_ordena`): además de descartar/archivar, la llama la purga por plazo de `conservacion.py:100`; sigue siendo método privado. Motivo corregido en sentido amplio, el veredicto no cambia.
- Muestra de «Justificado» contrastada con el código sin discrepancias: filas 1, 3, 16, 20, 28, 30, 31, 39, 40, 46, 49, 54, 58 y 59.

La confirmación final sigue siendo del autor.
