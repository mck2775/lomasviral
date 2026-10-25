import hashlib
import hmac
import json
import time

import pytest

from slackbot.app import crear_app

SECRETO = "secreto-de-prueba"


def _firmar(ts, cuerpo):
    base = f"v0:{ts}:".encode() + cuerpo
    return "v0=" + hmac.new(SECRETO.encode(), base, hashlib.sha256).hexdigest()


def _post(cliente, ruta, payload, con_firma=True, retry=None):
    cuerpo = json.dumps(payload).encode()
    ts = str(int(time.time()))
    cabeceras = {"Content-Type": "application/json"}
    if con_firma:
        cabeceras["X-Slack-Signature"] = _firmar(ts, cuerpo)
        cabeceras["X-Slack-Request-Timestamp"] = ts
    if retry is not None:
        cabeceras["X-Slack-Retry-Num"] = str(retry)
    return cliente.post(ruta, data=cuerpo, headers=cabeceras)


def _deps(**extra):
    base = {
        "interpretar": lambda texto: {"accion": "no_entendido", "parametros": {}},
        "lanzar": lambda params: {"run_id": 1, "run_page_url": "u"},
        "leer_job": lambda: {"settings": {"parameters": [], "tasks": []}},
        "consultar": lambda **kw: {},
        "responder": lambda *a, **k: None,
    }
    base.update(extra)
    return base


@pytest.fixture
def cliente():
    app = crear_app({"slack_signing_secret": SECRETO}, _deps())
    return app.test_client()


def test_sin_firma_devuelve_401(cliente):
    r = _post(cliente, "/slack/events", {"type": "event_callback"}, con_firma=False)
    assert r.status_code == 401


def test_url_verification_responde_el_challenge(cliente):
    r = _post(cliente, "/slack/events", {"type": "url_verification", "challenge": "abc"})
    assert r.status_code == 200
    assert r.get_json()["challenge"] == "abc"


def test_reintento_de_slack_no_lanza_nada():
    # Review Focus #3
    llamadas = []
    app = crear_app({"slack_signing_secret": SECRETO},
                    _deps(interpretar=lambda t: {"accion": "lanzar_lote",
                                                 "parametros": {"cantidad": 1}},
                          lanzar=lambda p: llamadas.append(p)))
    r = _post(app.test_client(), "/slack/events",
              {"type": "event_callback", "event": {"text": "lanza", "channel": "C1"}},
              retry=1)
    assert r.status_code == 200
    assert llamadas == []


def test_orden_no_valida_no_ofrece_boton():
    enviados = []
    app = crear_app({"slack_signing_secret": SECRETO},
                    _deps(interpretar=lambda t: {"accion": "lanzar_lote",
                                                 "parametros": {"cantidad": "10"}},
                          responder=lambda *a, **k: enviados.append(a)))
    _post(app.test_client(), "/slack/events",
          {"type": "event_callback", "event": {"text": "x", "channel": "C1"}})
    assert "Ejecutar" not in str(enviados)


def test_instagram_no_se_ejecuta():
    enviados = []
    app = crear_app({"slack_signing_secret": SECRETO},
                    _deps(interpretar=lambda t: {"accion": "lanzar_lote",
                                                 "parametros": {"cantidad": 1,
                                                                "canales": ["instagram"]}},
                          responder=lambda *a, **k: enviados.append(a)))
    _post(app.test_client(), "/slack/events",
          {"type": "event_callback", "event": {"text": "a instagram", "channel": "C1"}})
    assert "instagram" in str(enviados).lower()
    assert "Ejecutar" not in str(enviados)


def test_boton_ejecutado_dos_veces_solo_lanza_una():
    lanzados = []
    app = crear_app({"slack_signing_secret": SECRETO},
                    _deps(lanzar=lambda p: (lanzados.append(p),
                                            {"run_id": 1, "run_page_url": "u"})[1]))
    payload = {"type": "block_actions", "actions": [
        {"action_id": "ejecutar", "value": "uso-unico-1"}]}
    c = app.test_client()
    _post(c, "/slack/interactions", payload)
    _post(c, "/slack/interactions", payload)
    assert len(lanzados) == 1


def test_llamada_llm_usa_json_schema_temperatura_cero_y_clave_en_cabecera():
    from slackbot.app import llamar_llm_openrouter
    from slackbot.interpretar import ESQUEMA

    visto = {}

    class _R:
        def raise_for_status(self):
            pass

        def json(self):
            return {"choices": [{"message": {"content": "{\"accion\": \"no_entendido\", \"parametros\": {}}"}}]}

    def post(url, **kw):
        visto.update(kw, url=url)
        return _R()

    r = llamar_llm_openrouter("clave-x", "modelo-x", "hola", ESQUEMA, post=post)
    assert r == {"accion": "no_entendido", "parametros": {}}
    assert visto["json"]["temperature"] == 0
    rf = visto["json"]["response_format"]
    assert rf["type"] == "json_schema" and rf["json_schema"]["schema"] == ESQUEMA
    assert visto["headers"]["Authorization"] == "Bearer clave-x"
    assert "clave-x" not in visto["url"]


def test_boton_cancelar_no_lanza_nada():
    lanzados = []
    app = crear_app({"slack_signing_secret": SECRETO},
                    _deps(lanzar=lambda p: lanzados.append(p)))
    _post(app.test_client(), "/slack/interactions", {"type": "block_actions", "actions": [
        {"action_id": "cancelar", "value": ""}]})
    assert lanzados == []
