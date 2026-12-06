# Evidencia D4: lado oficina

(Datos sintéticos, tres VM QEMU en una sola laptop, no extrapolables. Límites completos en `<raiz>/camaras/evidencia_D4/camaras.md`, sección «Límites de la prueba D4».)

## Instalación y arranque (VM)
- Máquina: VM QEMU/KVM `oficina` (Debian 12 genericcloud, 2 vCPU, 4 GiB, disco 25 GB), preparada con `<raiz>/vm/`. Docker 29.10.1 y Compose v5.8.1 desde el repo oficial de Docker (cloud-init); NTP sincronizado (systemd-timesyncd).
- Fecha: 2026-12-06. RAM de la VM con la pila arriba: ~2,9 GiB disponibles de 3,9 GiB.
- Repo copiado con `git archive HEAD` (rama `staging`); sin `secrets/`, `.env` ni `cache/`.
- `.env`: `ENLACE=lan`, `IP_OFICINA=192.168.77.10`, `IP_CAMARAS=192.168.77.20`.
- Secretos generados dentro de la VM con `scripts/gen_secrets.sh` (sin imprimir valores). `token_clip_servicio` llevado a cámaras (se comprobó que el hash corto coincide en ambos lados; no se registra).
- `scripts/perfil.sh oficina` terminó bien; `scripts/odoo_db.sh --recrea-base-confirmo` creó `condo_dist`; `scripts/gen_bot_key.sh` generó la clave del bot (se llevó a cámaras por scp vía el anfitrión, directorio temporal borrado).
- CA: `exporta_ca.sh` -> cámaras (`oficina_root.crt`); `importa_ca.sh` de `camaras_root.crt` + `fija_enlace.sh` (`condo.conector_url=https://192.168.77.20:38444`, `condo.conector_ca=/ca/camaras_root.crt`).
- Contenedores `condo_ofi_postgres`, `condo_ofi_odoo`, `condo_ofi_proxy`: healthy.
- Sin adaptaciones al código del repo en este lado.

## `verifica_oficina.sh`
Código de salida 0; 12 líneas OK: 3 contenedores sanos, solo el proxy publica, en 192.168.77.10:38443, 8069/5432/80 no escuchan, `/web/health` 200, `/web/database/` 403, Odoo verifica al proxy de cámaras con su CA y con una CA falsa lo rechaza (SSLCertVerificationError).

## Pruebas D4, tanda A (2026-12-06, tres VM en una laptop, datos sintéticos, no extrapolables)

### A1. Pruebas del módulo dentro de la VM oficina
- Comando: `scripts/odoo_db.sh --pruebas --bd condo_dist_pruebas` (base desechable, borrada después con `dropdb`).
- Resultado: **288 pruebas, 0 fallos, 0 errores** (`condo_incidencias: 356 tests` según el contador de Odoo, que cuenta también las subpruebas; 83,35 s en la VM). Salida: `pruebas_modulo_salida.txt`.

### A2. Extremo a extremo por la LAN real (oficina 192.168.77.10 <-> cámaras 192.168.77.20)
Cámara simulada con el clip cam1 (peatones y coche) procesado por YOLOv9-t en Frigate (CPU). Revisor: `revisor01` (usuario de demostración), por HTTPS a `192.168.77.10:38443`.
| Paso | Resultado |
|---|---|
| Incidencia con foto | Incidencias nº 2 y 3 (`person`, zona `piscina`, regla N1) creadas por el conector; cada una con 1 evidencia de tipo foto (38 308 y 38 779 bytes, tamaño de la instantánea real de Frigate; `sin_foto = false`). |
| Clip desde Odoo | `GET /condo/evidencia/3/clip` -> 200 `video/mp4` 7 448 992 B; nº 2 -> 200, 12 981 852 B. El conector registró `clip_servido`. Odoo pidió el clip a `https://192.168.77.20:38444` verificando con `condo.conector_ca=/ca/camaras_root.crt`. La bitácora de consultas guardó los accesos (`permitido`). |
| Descarte | `action_descartar` sobre la nº 3: estado `descartada`, orden de borrado `pendiente` -> `ejecutada` (1 intento) y el evento en Frigate pasó de 200 a 404 en menos de 8 s. Odoo pasó a responder 404 al pedir el clip descartado. |
| Accesos | 169 registros (166 entrada, 3 salida) con 169 claves distintas, **0 duplicados**; el conector registró 169 eventos `acceso`; cola 0, fallidos 0 al final. |
Se descartó solo la nº 3; las nº 1, 2 y 4 quedan abiertas.

### Incidentes y observaciones de la tanda (ver informe)
1. **Worker de Odoo con registro viejo tras `--recrea-base-confirmo`.** Uno de los dos workers HTTP respondía 404 a `/json/2/condo.*/...` (el modelo no existía en su registro): se perdieron del lado oficina 27 mensajes (1 incidencia y 26 accesos), que el conector mandó a `fallidos` (`http_404`). Se resolvió con `docker restart condo_ofi_odoo`. `odoo_db.sh` no reinicia el contenedor de Odoo tras crear la base; el orden de la guía (perfil -> base) deja un worker con el registro anterior.
2. Al reintentar los fallidos (`cli reintentar_fallidos`) la incidencia nº 1 se creó **sin foto**: la tabla `fallidos` del conector no guarda `foto_de`, así que el reintento pierde la referencia a la foto (la instantánea sí existía en Frigate, 200 y 38 KB).
3. Clip de un coche estacionado (incidencia nº 1): Odoo responde 413 porque el evento sigue abierto y el clip crece (310 MB a los 17 min; límite 25 MB). Es el límite declarado, pero con vehículos parados el revisor no podrá ver el clip pasado ~1 min.
4. El conector avisa `silencio_available` de forma continua (Frigate 0.18.2 no publica `frigate/available` que reciba el conector) aunque Frigate y los eventos MQTT funcionan.
Tras la tanda: `verifica_oficina.sh` y `verifica_camaras.sh` OK; oficina sana y con el enlace arriba.

## Pruebas D4, tanda B (2026-12-06, tres VM en una laptop, datos sintéticos, no extrapolables)
Lado oficina de los cortes de enlace y desfases de reloj (detalle y tabla en `<raiz>/camaras/evidencia_D4/camaras.md`, sección «tanda B»). El corte se hizo con `set_link nic_lan off` sobre la NIC LAN de esta VM (el proxy, Odoo y Postgres siguieron arriba). Resultados vistos desde Odoo: corte de 312 s -> 250/250 incidencias, 0 duplicadas, vaciado en 38 s; desfases de camaras +3/+10/-10 min -> 250/250 cada uno, 0 duplicadas; corte de 1820 s -> 1000/1000, 0 duplicadas, vaciado en 107 s. Odoo registró WARNING «fecha_hora ... en el futuro; se ajusta a la hora del servidor» solo con +10 min (y en la corrida base de accesos con hora fija del escenario, previa a los desfases). Sin `http_404` ni necesidad de reiniciar Odoo. Al final: tres contenedores `healthy`, `lan` UP, NTP activo (no se alteró el reloj de esta VM; el guion no volvió a consultarlo).
