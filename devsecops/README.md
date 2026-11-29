# devsecops (repo oficina)
`pipeline.sh` (Gitleaks, Semgrep, Trivy, política y aprobación humana; escáneres efímeros del perfil `pipeline`, sin red), `despliega.sh` y `rollback.sh` (proxy),
`politica/` (`check_policy.py` + `politica.yaml`, `excepciones.*` de Trivy, reglas Semgrep) y `entorno/` (registro de imágenes anteriores).
Reglas del MVP distribuido que vigila `check_policy.py`: postgres y odoo sin `ports`; solo `proxy` publica (un puerto, sin 80, ligado por defecto a 127.0.0.1; en `lan` lo cambia `scripts/enlace.sh`);
imágenes por digest; red `core` interna; solo `odoo` y `proxy` en la red de enlace; secretos por archivo; base `condo_dist`; `condo.conector_url` en https; `clip.py` con `condo.conector_ca` y sin desactivar TLS;
Caddyfile con CA interna, sin HTTP plano y con el gestor de bases bloqueado. Más las reglas heredadas (plazos, escala de reloj en 1, S1 sin credenciales por defecto, R-2, R-4).
Casos negativos: `bash pruebas/pipeline/caso_politica.sh`. Trivy necesita su base de vulnerabilidades en el volumen `condo_ofi_trivy_cache` (aún no cargado: queda para D2/D3).
