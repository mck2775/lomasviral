import pytest

from scripts import build_video, common


def _video_sintetico(tmp_path, segundos=2, tam="1080x1920", con_audio=True):
    salida = tmp_path / f"v_{segundos}_{tam}_{con_audio}.mp4"
    args = ["-f", "lavfi", "-i", f"color=c=blue:s={tam}:d={segundos}"]
    if con_audio:
        args += ["-f", "lavfi", "-i", f"sine=frequency=440:duration={segundos}",
                 "-shortest", "-c:a", "aac"]
    args += ["-c:v", "libx264", "-y", str(salida)]
    common.run_ffmpeg(args)
    return salida


def test_validar_salida_ok(tmp_path):
    v = _video_sintetico(tmp_path, segundos=2)
    build_video.validar_salida(v, duracion_esperada=None)


def test_validar_rechaza_sin_audio(tmp_path):
    v = _video_sintetico(tmp_path, segundos=2, con_audio=False)
    with pytest.raises(ValueError):
        build_video.validar_salida(v, duracion_esperada=None)


def test_validar_rechaza_resolucion_distinta(tmp_path):
    v = _video_sintetico(tmp_path, segundos=2, tam="720x1280")
    with pytest.raises(ValueError):
        build_video.validar_salida(v, duracion_esperada=None)


def test_menos_escenas_que_bloques_reutiliza_ultima(tmp_path):
    assert len(build_video.emparejar_escenas(["a", "b", "c", "d"], [{"ruta": "x"}])) == 4
