"""Rutas HTTP del bot de Slack: eventos (texto libre) e interacciones (botones).

Solo cablea HTTP: verificacion de firma, parseo del cuerpo y el hilo que evita
pasar de los 3 s de Slack. La logica vive en ``slackbot.nucleo.Nucleo``.
Slack exige respuesta en 3 s: el trabajo va en un hilo daemon y la ruta solo
espera un instante a que acabe.

Los secretos solo se usan para HMAC (signing secret); no se registran ni
viajan en URLs.
"""

import functools
import json
import logging
import threading
import urllib.parse

from flask import Flask, jsonify, request

from slackbot import interpretar as interp
from slackbot.firma import firma_valida
# enviar_slack y llamar_llm_openrouter se reexportan: main() los usa y los
# tests existentes los importan desde aqui.
from slackbot.nucleo import Nucleo, enviar_slack, llamar_llm_openrouter

log = logging.getLogger("slackbot")

# Segundos que la ruta espera al hilo antes de contestar 200 a Slack.
ESPERA_MAX = 2.0


def _en_hilo(fn):
    def seguro():
        try:
            fn()
        except Exception as e:  # nunca el mensaje: podria arrastrar datos sensibles
            log.error("fallo en tarea de fondo: %s", type(e).__name__)
    t = threading.Thread(target=seguro, daemon=True)
    t.start()
    t.join(ESPERA_MAX)



def _cuerpo_json(cuerpo: bytes, form: bool = False) -> dict | None:
    """Devuelve el objeto del cuerpo, o None si no se puede parsear."""
    try:
        if form:
            payload = urllib.parse.parse_qs(cuerpo.decode("utf-8")).get("payload", [""])[0]
            datos = json.loads(payload)
        else:
            datos = json.loads(cuerpo or b"{}")
    except ValueError:  # JSONDecodeError y UnicodeDecodeError
        return None
    return datos if isinstance(datos, dict) else None


def crear_app(secretos: dict, deps: dict) -> Flask:
    app = Flask(__name__)
    secreto = secretos["slack_signing_secret"]
    nucleo = Nucleo(secretos, deps)

    def autenticada(cuerpo: bytes) -> bool:
        return firma_valida(secreto,
                            request.headers.get("X-Slack-Request-Timestamp"),
                            cuerpo,
                            request.headers.get("X-Slack-Signature"))

    @app.post("/slack/events")
    def eventos():
        cuerpo = request.get_data()
        if not autenticada(cuerpo):
            return "", 401
        datos = _cuerpo_json(cuerpo)
        if datos is None:
            return "", 200  # ilegible: se descarta, nunca 500 (Slack reintentaria)
        if datos.get("type") == "url_verification":
            return jsonify({"challenge": datos.get("challenge")})
        # Slack reintenta si tardamos: reprocesar duplicaria la orden.
        if request.headers.get("X-Slack-Retry-Num") is not None:
            return "", 200
        evento = datos.get("event") or {}
        if evento.get("bot_id") or evento.get("subtype"):
            return "", 200
        texto, canal = evento.get("text"), evento.get("channel")
        if texto:
            _en_hilo(lambda: nucleo.atender(texto, canal))
        return "", 200

    @app.post("/slack/interactions")
    def interacciones():
        cuerpo = request.get_data()
        if not autenticada(cuerpo):
            return "", 401
        if request.headers.get("X-Slack-Retry-Num") is not None:
            return "", 200
        form = "json" not in (request.content_type or "")
        datos = _cuerpo_json(cuerpo, form)
        if datos is None:
            return "", 200
        canal = (datos.get("channel") or {}).get("id")
        for accion in datos.get("actions") or []:
            if accion.get("action_id") == "ejecutar":
                _en_hilo(lambda v=accion.get("value", ""): nucleo.ejecutar(v, canal))
            elif accion.get("action_id") == "cancelar":
                _en_hilo(lambda v=accion.get("value", ""): nucleo.cancelar(v, canal))
        return "", 200

    return app


def main():
    """Arranca la app en Databricks Apps.

    Contrato de ``deps["consultar"](accion=, parametros=)``: devuelve datos
    crudos y la ruta hace el cruce con ``acciones.clasificar_tiktok``.

    - ``consultar_estado``: ``{"run_id", "estado", "tareas_fallidas", "run_page_url"}``.
    - ``listar_pendientes`` y ``estado_videos``:
      ``{"generados": [{"video_name", ...}], "subidas": [{"video_name",
      "status", "fail_reason"}], "filas": [{"canal", ...}]}``.
      ``subidas`` debe venir ordenado por fecha descendente (el motivo de un
      pendiente sale de la primera fila). Cada fila de ``filas`` necesita el
      campo ``canal`` (``estado_videos``). ``listar_pendientes`` solo necesita
      ``generados`` y ``subidas``, y respeta ``max``.
    - ``{"no_disponible": True}`` si la consulta no esta conectada.

    Puede lanzar excepciones (p. ej. ``ValueError``, ``NotFound``): la ruta las
    captura y responde un aviso al usuario.
    """
    import os

    from databricks.sdk import WorkspaceClient

    from slackbot import config
    from slackbot.acciones import JOB_LOTES, lanzar

    cliente = WorkspaceClient()
    sec = config.secretos(cliente)
    modelo = os.environ.get("OPENROUTER_MODEL", "anthropic/claude-sonnet-4.5")

    def llm(texto, esquema):
        return llamar_llm_openrouter(sec["openrouter_api_key"], modelo, texto, esquema)

    def responder(canal, texto, bloques=None):
        enviar_slack(sec["slack_bot_token"], canal, texto, bloques)

    def consultar(accion, parametros):
        if accion != "consultar_estado":
            return {"no_disponible": True}
        run_id = parametros.get("run_id")
        if run_id is None:
            # list_runs pagina: solo se toma el primero, sin materializar.
            ultima = next(iter(cliente.jobs.list_runs(job_id=JOB_LOTES, limit=1)), None)
            if ultima is None:
                return {"run_id": None, "estado": "sin corridas"}
            run_id = ultima.run_id
        run = cliente.jobs.get_run(run_id=int(run_id))
        estado = run.state.result_state or run.state.life_cycle_state
        fallidas = [t.task_key for t in (run.tasks or [])
                    if t.state and t.state.result_state
                    and str(t.state.result_state.value) == "FAILED"]
        return {"run_id": run.run_id, "estado": getattr(estado, "value", estado),
                "tareas_fallidas": fallidas, "run_page_url": run.run_page_url}

    deps = {
        "interpretar": lambda texto: interp.interpretar(texto, llm),
        "lanzar": functools.partial(lanzar, cliente),
        "leer_job": lambda: cliente.jobs.get(job_id=JOB_LOTES).as_dict(),
        "consultar": consultar,
        "responder": responder,
    }
    crear_app(sec, deps).run(host="0.0.0.0", port=int(os.environ.get("PORT", "8000")))


if __name__ == "__main__":
    main()
