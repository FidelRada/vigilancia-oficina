# Guía D4: computadora «oficina» (para el Claude Code de esta computadora)

> **Ejecutada el 2026-12-06 en VM; ver `evidencia_D4/`.** Tres VM Debian 12 (QEMU/KVM) en una laptop, datos sintéticos, no extrapolables.
>
> Lecciones prácticas que muestra la evidencia:
> - Cargar `scripts/enlace.sh` (o usar `scripts/perfil.sh`) **antes** de `docker compose`, para que `docker compose` reciba las variables del enlace (`ENLACE`, `IP_OFICINA`, `IP_CAMARAS`).
> - Reiniciar Odoo tras recrear la base ya lo hace `scripts/odoo_db.sh`; no hace falta hacerlo a mano.

Esta computadora corre **solo la parte oficina** del sistema: Postgres, Odoo con el módulo `condo_incidencias` y Caddy.
La otra computadora, la laptop «cámaras», corre Frigate, la webcam, MQTT y el conector. Los dos Claude no se hablan: **el usuario hace de puente**.
Ejecuta **solo el paso que el usuario te pida** («haz el paso N»). Al terminar cada paso, anota el resultado en `evidencia_D4/oficina.md` y dile al usuario qué tiene que llevar a la otra computadora.

## Reglas
- Responde en español.
- **Nunca** imprimas, muestres ni subas a git el contenido de `secrets/`.
- Los comandos con `sudo` los ejecuta el usuario, o tú solo con su autorización explícita.
- Commits en español, sin atribución a Claude ni línea Co-Authored-By. Solo se suben `evidencia_D4/` y correcciones.
- No toques otros proyectos ni contenedores de esta computadora.

## Paso 1. Preparar la computadora (una vez, con sudo, lo hace el usuario)
```bash
sudo pacman -S --needed docker docker-compose openssl
sudo systemctl enable --now docker systemd-timesyncd
sudo usermod -aG docker $USER      # después cerrar sesión y volver a entrar
```
Comprobar, ya sin sudo: `docker run --rm hello-world`, `docker compose version` y `timedatectl` («System clock synchronized: yes»).
Memoria libre mínima: 2 GiB (`free -h`).

## Paso 2. Datos de la red
- IP de esta computadora en la red local: `ip -4 -br addr`, la de la interfaz wifi o cable, por ejemplo `192.168.100.X`. Es **IP_OFICINA**.
- IP de la laptop «cámaras» (**IP_CAMARAS**): la da el usuario, por ejemplo `192.168.100.7`.
- Probar que se ven: `ping -c 3 IP_CAMARAS`.
- Crear `.env` y poner `ENLACE=lan`, `IP_OFICINA` e `IP_CAMARAS` reales:
```bash
cp .env.ejemplo .env
```
Dile al usuario la IP_OFICINA, porque el Claude de la laptop la necesita.

## Paso 3. Secretos (el usuario trae por USB el archivo `token_clip_servicio` de la laptop)
```bash
scripts/gen_secrets.sh --token-desde /ruta/de/la/usb/token_clip_servicio
ls -l secrets/        # solo nombres y permisos, nunca el contenido
```

## Paso 4. Levantar la oficina y crear la base
```bash
scripts/perfil.sh oficina
scripts/odoo_db.sh --recrea-base-confirmo      # base condo_dist nueva, sin datos de demostración de Odoo
scripts/gen_bot_key.sh --copia-a /ruta/de/la/usb   # crea secrets/odoo_bot_api_key y deja una copia legible (0644) en la USB
scripts/exporta_ca.sh /ruta/de/la/usb/oficina_root.crt
```
`odoo_db.sh` termina REINICIANDO `condo_ofi_odoo` y esperando a que quede «healthy» (puede tardar ~1 min): sin ese reinicio un worker HTTP conservaba el registro viejo y respondía 404 en `/json/2/condo.*`. No lo interrumpas.

Comprobar: `docker ps`. Deben estar `condo_ofi_postgres`, `condo_ofi_odoo` y `condo_ofi_proxy` en «healthy».
`ss -ltn | grep 38443` debe mostrar **IP_OFICINA:38443**, nunca `0.0.0.0`.
**Llevar a la laptop por USB:** `odoo_bot_api_key`, `odoo_bot_api_key.meta` y `oficina_root.crt`.

## Paso 5. Fijar el enlace (cuando el usuario traiga `camaras_root.crt` de la laptop)
```bash
scripts/importa_ca.sh /ruta/de/la/usb/camaras_root.crt
scripts/fija_enlace.sh
pruebas/distribuido/verifica_oficina.sh
```
Anota en `evidencia_D4/oficina.md` el resultado de `verifica_oficina.sh`.

## Paso 6. Pruebas del lado oficina (cuando el usuario lo pida)
- Pruebas del módulo en una base desechable: `scripts/odoo_db.sh --pruebas --bd condo_dist_pruebas` (después se puede borrar esa base). Se esperan 288 pruebas y 0 fallos.
- Registros durante las pruebas que hace la laptop: `docker logs --since 10m condo_ofi_odoo 2>&1 | grep -iE 'clip|error|warning' | tail -50`. Sin contraseñas ni tokens en lo que anotes.
- Al final, sube `evidencia_D4/` con un commit y un push.

## Apagar
```bash
scripts/perfil.sh pipeline      # sin -v: los datos se conservan
```
