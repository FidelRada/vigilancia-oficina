"""Interpreta la salida JSON de Semgrep: ERROR (alta) bloquea; WARNING (media) escribe revision_humana.md."""
import json
import sys
from datetime import date

ruta_json, ruta_rev = sys.argv[1], sys.argv[2]
datos = json.load(open(ruta_json, encoding="utf-8"))
altas = [r for r in datos.get("results", []) if r["extra"]["severity"] == "ERROR"]
medias = [r for r in datos.get("results", []) if r["extra"]["severity"] == "WARNING"]
for r in altas:
    print(f"ALTA  {r['check_id']} {r['path']}:{r['start']['line']} {r['extra']['message']}")
if medias:
    with open(ruta_rev, "a", encoding="utf-8") as f:
        for r in medias:
            f.write(f"- [{date.today()}] Semgrep MEDIA {r['check_id']} {r['path']}:{r['start']['line']}: "
                    f"{r['extra']['message']} (pendiente de revision humana)\n")
            print(f"MEDIA {r['check_id']} {r['path']}:{r['start']['line']} -> revision_humana.md")
print(f"semgrep: altas={len(altas)} medias={len(medias)} errores_de_ejecucion={len(datos.get('errors', []))}")
sys.exit(1 if altas else 0)
