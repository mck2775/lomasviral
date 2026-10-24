"""Resuelve el b-roll de cada escena: biblioteca local, Pexels o placeholder.

El orden importa: lo propio primero (cero riesgo de licencia), stock con
licencia después, y si no hay nada convincente se prefiere texto a pantalla
sobre color antes que un clip genérico que mata la retención.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import sys
from pathlib import Path

from scripts import common

PEXELS_API = "https://api.pexels.com/videos/search"
EXTENSIONES = (".mp4", ".mov")


def _pexels(termino: str, key: str, por_pagina: int = 5) -> list[dict]:
    """Busca clips verticales en Pexels. Devuelve [] si no hay resultados."""
    import requests

    respuesta = requests.get(
        PEXELS_API,
        headers={"Authorization": key},
        params={"query": termino, "orientation": "portrait", "per_page": por_pagina},
        timeout=30,
    )
    respuesta.raise_for_status()
    videos = respuesta.json().get("videos", [])

    resultados = []
    for video in videos:
        archivos = [
            f for f in video.get("video_files", [])
            if f.get("width") and f.get("height") and f["height"] > f["width"]
        ]
        if not archivos:
            continue
        mejor = max(archivos, key=lambda f: f.get("height", 0))
        resultados.append({"ruta": mejor["link"], "fuente": "pexels"})
    return resultados


def resolver_escenas(
    guion: dict,
    broll_dir: Path,
    pexels_key: str | None,
    por_escena: float = 4,
    duracion_total: float = 60,
) -> list[dict]:
    """Devuelve una escena por bloque de `por_escena` segundos."""
    n_escenas = max(1, math.ceil(duracion_total / por_escena))
    overlays = list(guion.get("texto_en_pantalla") or [])

    locales = sorted(
        str(p) for p in Path(broll_dir).glob("*")
        if p.suffix.lower() in EXTENSIONES
    ) if Path(broll_dir).is_dir() else []

    escenas: list[dict] = []
    for i in range(n_escenas):
        overlay = overlays[i] if i < len(overlays) else None

        if locales:
            escenas.append({
                "ruta": locales[i % len(locales)],
                "texto_overlay": overlay,
                "fuente": "local",
            })
            continue

        if pexels_key:
            termino = overlay or guion.get("tema") or "abstract"
            try:
                resultados = _pexels(termino, pexels_key)
            except Exception as error:  # la API caída no debe romper el video
                print(f"⚠️  Pexels falló ({error}); se usa placeholder.", file=sys.stderr)
                resultados = []
            if resultados:
                escenas.append({
                    "ruta": resultados[0]["ruta"],
                    "texto_overlay": overlay,
                    "fuente": "pexels",
                })
                continue

        escenas.append({"ruta": None, "texto_overlay": overlay, "fuente": "placeholder"})

    return escenas


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--guion", required=True)
    parser.add_argument("--broll-dir", default="broll")
    parser.add_argument("--out", default="broll/manifest.json")
    parser.add_argument("--por-escena", type=float, default=4)
    parser.add_argument("--duracion-total", type=float, default=60)
    args = parser.parse_args(argv)
    common.configurar_salida()

    guion = json.loads(Path(args.guion).read_text(encoding="utf-8"))
    key = os.environ.get("PEXELS_API_KEY")

    escenas = resolver_escenas(
        guion, Path(args.broll_dir), key,
        por_escena=args.por_escena, duracion_total=args.duracion_total,
    )

    salida = Path(args.out)
    salida.parent.mkdir(parents=True, exist_ok=True)
    salida.write_text(json.dumps(escenas, ensure_ascii=False, indent=2), encoding="utf-8")

    cuenta: dict[str, int] = {}
    for escena in escenas:
        cuenta[escena["fuente"]] = cuenta.get(escena["fuente"], 0) + 1
    resumen = ", ".join(f"{k}: {v}" for k, v in cuenta.items())
    print(f"✅ {len(escenas)} escenas ({resumen}) → {salida}")
    if not key and cuenta.get("placeholder"):
        print("ℹ️  Sin PEXELS_API_KEY: las escenas no locales usan placeholder con texto.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
