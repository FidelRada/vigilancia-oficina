#!/usr/bin/env python3
"""Politica de excepciones de Trivy (T0.13, Q23). Valida devsecops/politica/excepciones.yaml y genera el ignorefile de Trivy.
  excepciones.py --genera SALIDA "imagen|tipo"   escribe CVE vigentes de esa imagen; falla si una excepcion es invalida
  excepciones.py --valida                       solo valida (lo usa check_policy.py)"""
import os
import sys
from datetime import date, timedelta
from pathlib import Path

import yaml

AMBITOS_PERMITIDOS = {"imagen_base_tercero"}
CAMPOS = ["cve", "imagen", "ambito", "motivo", "aprobada", "caducidad", "aprobador"]
MAX_DIAS = 30


def ruta_defecto():
    return Path(os.environ.get("EXCEPCIONES_YAML") or Path(__file__).resolve().parent / "excepciones.yaml")


def cargar(ruta):
    p = Path(ruta)
    if not p.exists():
        return []
    return (yaml.safe_load(p.read_text(encoding="utf-8")) or {}).get("excepciones") or []


def fecha(v):
    return v if isinstance(v, date) else date.fromisoformat(str(v))


def problemas(e, hoy=None):
    hoy = hoy or date.today()
    p = []
    for c in CAMPOS:
        if not e.get(c) or not str(e[c]).strip():
            p.append(f"falta '{c}'")
    if p:
        return p
    if e["ambito"] not in AMBITOS_PERMITIDOS:
        p.append(f"ambito '{e['ambito']}' no permitido (solo imagen de terceros; nunca codigo propio, dependencias propias ni secretos)")
    try:
        ap, ca = fecha(e["aprobada"]), fecha(e["caducidad"])
        if ca < hoy:
            p.append(f"vencida el {ca}")
        if ca - ap > timedelta(days=MAX_DIAS):
            p.append(f"caducidad de {(ca - ap).days} dias supera el maximo de {MAX_DIAS}")
    except ValueError:
        p.append("fechas invalidas")
    return p


def valida_archivo(ruta):
    out = []
    for e in cargar(ruta):
        for pr in problemas(e):
            out.append(f"[excepciones] {e.get('cve', '?')} / {e.get('imagen', '?')}: {pr} (RNF-24, PT-PIPE-13)")
    return out


def genera(salida, objetivo, ruta):
    imagen, tipo = (objetivo.split("|") + ["tercero"])[:2]
    errores, vigentes = [], []
    for e in cargar(ruta):
        pr = problemas(e)
        if pr:
            errores.append(f"excepcion {e.get('cve', '?')} invalida: {'; '.join(pr)}")
        elif e["imagen"] == imagen:
            if tipo == "propia":
                errores.append(f"excepcion {e['cve']} sobre imagen PROPIA '{imagen}': no se acepta")
            else:
                vigentes.append(e)
    for er in errores:
        print("INCUMPLE:", er)
    if errores:
        return 1
    Path(salida).write_text("".join(f"{e['cve']}\n" for e in vigentes))
    rev = Path(os.environ.get("REVISION_HUMANA") or Path(__file__).resolve().parents[2] / "revision_humana.md")
    if vigentes:
        with rev.open("a", encoding="utf-8") as f:
            for e in vigentes:
                f.write(f"- [{date.today()}] Trivy EXCEPCION vigente {e['cve']} en {e['imagen']} hasta {e['caducidad']} "
                        f"(aprobador: {e['aprobador']}): {str(e['motivo']).strip()}\n")
                print(f"excepcion vigente registrada: {e['cve']} en {e['imagen']} (caduca {e['caducidad']})")
    return 0


if __name__ == "__main__":
    if len(sys.argv) >= 4 and sys.argv[1] == "--genera":
        sys.exit(genera(sys.argv[2], sys.argv[3], ruta_defecto()))
    if sys.argv[1:] == ["--valida"]:
        r = valida_archivo(ruta_defecto())
        print("\n".join(r) or "excepciones: validas")
        sys.exit(1 if r else 0)
    print(__doc__)
    sys.exit(2)
