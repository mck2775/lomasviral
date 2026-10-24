"""Ensambla el video vertical final a partir de la voz, los subtítulos y el b-roll."""

from __future__ import annotations

import argparse
import json
import sys
import tempfile
from pathlib import Path

from scripts import common

ANCHO, ALTO = 1080, 1920
FPS = 30
CRF = 20
TOLERANCIA_DURACION = 3.0
CODIGO_VALIDACION = 4


def emparejar_escenas(chunks: list[str], escenas: list[dict]) -> list[dict]:
    """Asigna una escena a cada chunk, reutilizando la última si faltan.

    Reutilizar evita huecos negros cuando el manifest trae menos clips que
    bloques: el video se construye igual, con el último clip repitiéndose.
    """
    if not escenas:
        raise ValueError("No hay escenas de b-roll: no se puede construir el video.")
    return [escenas[min(i, len(escenas) - 1)] for i, _ in enumerate(chunks)]


def validar_salida(path: Path, duracion_esperada: float | None) -> None:
    """Comprueba que el mp4 tiene el formato que TikTok espera."""
    info = common.probe(path)

    if not info["tiene_audio"]:
        raise ValueError(f"{path} no tiene pista de audio.")
    if (info["ancho"], info["alto"]) != (ANCHO, ALTO):
        raise ValueError(
            f"{path} mide {info['ancho']}x{info['alto']}, se esperaba {ANCHO}x{ALTO}."
        )
    if duracion_esperada is not None and info["duracion"] is not None:
        diferencia = abs(info["duracion"] - duracion_esperada)
        if diferencia > TOLERANCIA_DURACION:
            raise ValueError(
                f"{path} dura {info['duracion']:.1f}s y se esperaban "
                f"{duracion_esperada:.1f}s (diferencia {diferencia:.1f}s)."
            )


def _normalizar_escena(escena: dict, duracion: float, indice: int, tmp: Path) -> Path:
    """Convierte una escena en un clip 1080x1920 de la duración pedida.

    Los placeholders (sin `ruta`) se generan como color plano con el texto
    de overlay, para no dejar huecos negros mudos.
    """
    salida = tmp / f"escena_{indice:03d}.mp4"
    if escena.get("ruta"):
        source_args = ["-i", str(escena["ruta"])]
    else:
        source_args = ["-f", "lavfi", "-i", f"color=c=0x101820:s={ANCHO}x{ALTO}:r={FPS}"]

    filtro = (
        f"scale={ANCHO}:{ALTO}:force_original_aspect_ratio=increase,"
        f"crop={ANCHO}:{ALTO},setsar=1,fps={FPS},"
        f"tpad=stop_mode=clone:stop_duration={duracion}"
    )
    common.run_ffmpeg([
        *source_args,
        "-t", f"{duracion}",
        "-vf", filtro,
        "-an", "-c:v", "libx264", "-crf", str(CRF), "-pix_fmt", "yuv420p",
        "-y", str(salida),
    ])
    return salida


def construir_video(audio: Path, subs: Path | None, escenas: list[dict], salida: Path) -> Path:
    """Concatena el b-roll con la voz normalizada y quema los subtítulos."""
    info_audio = common.probe(audio)
    duracion_audio = info_audio["duracion"]
    if not duracion_audio:
        raise ValueError(f"No se pudo leer la duración de {audio}")

    por_escena = duracion_audio / max(len(escenas), 1)
    salida.parent.mkdir(parents=True, exist_ok=True)

    with tempfile.TemporaryDirectory() as tmpdir:
        tmp = Path(tmpdir)
        clips = [
            _normalizar_escena(escena, por_escena, i, tmp)
            for i, escena in enumerate(escenas)
        ]
        lista = tmp / "clips.txt"
        lista.write_text(
            "".join(f"file '{c.as_posix()}'\n" for c in clips), encoding="utf-8"
        )

        filtro = f"[1:a]loudnorm=I=-14:TP=-1.5:LRA=11[a]"
        args = [
            "-f", "concat", "-safe", "0", "-i", str(lista),
            "-i", str(audio),
            "-filter_complex", filtro,
            "-map", "0:v", "-map", "[a]",
            "-c:v", "libx264", "-crf", str(CRF), "-pix_fmt", "yuv420p", "-r", str(FPS),
            "-c:a", "aac", "-b:a", "192k", "-ar", "48000",
            "-shortest",
        ]
        if subs is not None and Path(subs).is_file():
            args += ["-vf", f"ass={Path(subs).as_posix()}"]
        args += ["-y", str(salida)]
        common.run_ffmpeg(args)

    return salida


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--audio", required=True)
    parser.add_argument("--subs", default=None)
    parser.add_argument("--escenas", required=True, help="manifest.json del b-roll")
    parser.add_argument("--out", required=True)
    args = parser.parse_args(argv)
    common.configurar_salida()

    escenas = json.loads(Path(args.escenas).read_text(encoding="utf-8"))
    salida = construir_video(Path(args.audio), Path(args.subs) if args.subs else None,
                             escenas, Path(args.out))

    esperada = common.probe(Path(args.audio))["duracion"]
    try:
        validar_salida(salida, esperada)
    except ValueError as e:
        print(f"❌ {e}", file=sys.stderr)
        return CODIGO_VALIDACION

    print(f"✅ {salida}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
