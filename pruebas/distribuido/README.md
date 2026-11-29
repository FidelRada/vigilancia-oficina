# pruebas/distribuido (repo oficina)
Guion de la fase D2 (prueba del enlace en modo simulado con las dos pilas en la laptop, mvp2 apagado). Ninguno se corre en D0/D1.
1. `verifica_oficina.sh`: estado sano, un solo puerto publicado, puertos 8069/5432/80 cerrados, `/web/health` por HTTPS, `/web/database/` bloqueado, Odoo->camaras con su CA y rechazo con CA falsa.
2. Pruebas del módulo: `../modulo/README.md` (288 esperadas = 279 de mvp2 + 9 nuevas de `condo.conector_ca`).
3. Flujo completo con la webcam de `camaras`: incidencia con foto en la cola del revisor, clip abierto desde Odoo por HTTPS verificado (bitácora `permitido`), descarte con borrado del evento en Frigate.
4. Corte del enlace 5 min: la cola del conector entrega 250/250 sin duplicados al volver.
5. Escaneo de puertos desde otro punto de la red en modo lan: abiertos solo los dos proxies.
6. Certificado falso: Odoo rechaza el clip con otra CA en `condo.conector_ca`.
