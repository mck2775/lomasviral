import json
import pytest

from scripts.util import muse_imagen


class _Resp:
    def __init__(self, status, payload):
        self.status_code = status
        self._payload = payload
        self.text = json.dumps(payload)

    def json(self):
        return self._payload


def _cliente(monkeypatch, respuestas):
    """Cliente con requests.post sustituido por una cola de respuestas."""
    cola = list(respuestas)
    llamadas = []

    def falso_post(url, headers=None, json=None, timeout=None):
        llamadas.append({"url": url, "json": json, "headers": headers})
        return cola.pop(0)

    monkeypatch.setattr(muse_imagen.requests, "post", falso_post)
    return muse_imagen.ClienteMuse("clave-de-prueba"), llamadas


def test_prompt_vacio_no_gasta_llamada(monkeypatch):
    cliente, llamadas = _cliente(monkeypatch, [])
    with pytest.raises(ValueError):
        muse_imagen.generar(cliente, "   ")
    assert llamadas == []


def test_decodifica_b64_y_cobra_el_precio_fijo(monkeypatch):
    import base64
    b64 = base64.b64encode(b"PNGDATA").decode()
    cliente, llamadas = _cliente(monkeypatch, [
        _Resp(200, {"data": [{"b64_json": b64, "media_type": "image/jpeg"}]}),
    ])
    salida = muse_imagen.generar(cliente, "una playa al amanecer")
    assert salida[0]["bytes"] == b"PNGDATA"
    assert salida[0]["costo_usd"] == muse_imagen.COSTO_POR_IMAGEN
    cuerpo = llamadas[0]["json"]
    assert cuerpo["model"] == "meta/muse-image"
    assert cuerpo["aspect_ratio"] == "9:16"
    assert llamadas[0]["url"] == muse_imagen.URL


def test_acepta_url_en_vez_de_b64(monkeypatch):
    cliente, _ = _cliente(monkeypatch, [
        _Resp(200, {"data": [{"url": "https://openrouter.ai/tmp/x.jpg"}]}),
    ])

    class _Get:
        content = b"JPGBYTES"

        def raise_for_status(self):
            pass

    monkeypatch.setattr(muse_imagen.requests, "get", lambda *a, **k: _Get())
    salida = muse_imagen.generar(cliente, "playa")
    assert salida[0]["bytes"] == b"JPGBYTES"


def test_devuelve_solo_las_imagenes_recibidas(monkeypatch):
    import base64
    una = base64.b64encode(b"A").decode()
    cliente, _ = _cliente(monkeypatch, [_Resp(200, {"data": [{"b64_json": una}]})])
    salida = muse_imagen.generar(cliente, "playa", n=3)
    assert len(salida) == 1  # se pidieron 3, llegó 1: no se inventan


def test_402_es_fatal_y_no_reintenta(monkeypatch):
    cliente, llamadas = _cliente(monkeypatch, [_Resp(402, {"error": "sin saldo"})])
    with pytest.raises(RuntimeError, match="402"):
        muse_imagen.generar(cliente, "playa")
    assert len(llamadas) == 1


def test_503_reintenta_y_luego_va(monkeypatch):
    import base64
    b64 = base64.b64encode(b"X").decode()
    cliente, llamadas = _cliente(monkeypatch, [
        _Resp(503, {"error": "unavailable"}),
        _Resp(200, {"data": [{"b64_json": b64}]}),
    ])
    salida = muse_imagen.generar(cliente, "playa")
    assert salida[0]["bytes"] == b"X"
    assert len(llamadas) == 2


def test_usa_el_costo_del_usage_si_viene(monkeypatch):
    import base64
    b64 = base64.b64encode(b"Y").decode()
    cliente, _ = _cliente(monkeypatch, [
        _Resp(200, {"data": [{"b64_json": b64}], "usage": {"cost": 0.011}}),
    ])
    assert muse_imagen.generar(cliente, "playa")[0]["costo_usd"] == 0.011


def test_normaliza_jpg_a_jpeg(monkeypatch):
    """OpenRouter no acepta 'jpg': solo png/jpeg/webp/svg/gif.

    Como 'jpg' es lo natural de escribir, se traduce en vez de fallar con un 400.
    """
    import base64
    b64 = base64.b64encode(b"Z").decode()
    cliente, llamadas = _cliente(monkeypatch, [_Resp(200, {"data": [{"b64_json": b64}]})])
    muse_imagen.generar(cliente, "playa", output_format="jpg")
    assert llamadas[0]["json"]["output_format"] == "jpeg"


def test_formato_invalido_no_gasta_llamada(monkeypatch):
    cliente, llamadas = _cliente(monkeypatch, [])
    with pytest.raises(ValueError):
        muse_imagen.generar(cliente, "playa", output_format="bmp")
    assert llamadas == []


def test_marca_usa_el_run_id():
    assert muse_imagen.marca_de_run("991310204301096") == "991310204301096"


def test_marca_cae_al_reloj_si_no_hay_run():
    assert muse_imagen.marca_de_run("desconocido", ahora="161500") == "161500"
    assert muse_imagen.marca_de_run("", ahora="161500") == "161500"


def test_nombre_archivo_no_colisiona_entre_corridas():
    """Dos corridas del mismo día con el mismo prefijo deben dar rutas distintas.

    Antes el nombre era `{prefijo}_{indice}.{ext}`: la segunda corrida
    sobrescribía los archivos de la primera y la tabla quedaba con dos filas
    apuntando a la misma ruta y a prompts distintos.
    """
    a = muse_imagen.nombre_archivo("sonda", "111", 0, "jpeg")
    b = muse_imagen.nombre_archivo("sonda", "222", 0, "jpeg")
    assert a != b
    assert a == "sonda_111_00.jpeg"
    assert muse_imagen.nombre_archivo("sonda", "111", 2, "jpeg") == "sonda_111_02.jpeg"
