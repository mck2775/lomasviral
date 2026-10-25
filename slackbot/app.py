"""Rutas HTTP del bot de Slack: eventos (texto libre) e interacciones (botones).

Todo lo que toca red entra por ``deps`` (``interpretar``, ``lanzar``,
``leer_job``, ``consultar``, ``responder``), asi los tests no necesitan red.
Slack exige respuesta en 3 s: el trabajo va en un hilo daemon y la ruta solo
espera un instante a que acabe.

El registro de botones ya consumidos vive por instancia de app (en el cierre
de ``crear_app``), no a nivel de modulo: no se comparte entre instancias.

Ninguna orden se ejecuta sin pasar por ``validar`` y por el boton «Ejecutar».
Los secretos solo se usan para HMAC (signing secret) y cabecera
``Authorization``; no se registran ni viajan en URLs.
"""

import functools
import json
import logging
import threading
import urllib.parse
import uuid

from flask import Flask, jsonify, request

from slackbot import interpretar as interp
from slackbot.acciones import agrupar_por_canal, clasificar_tiktok
from slackbot.firma import firma_valida
from slackbot.slack import tarjeta_confirmacion, texto_estado_videos, texto_resultado

log = logging.getLogger("slackbot")

# Segundos que la ruta espera al hilo antes de contestar 200 a Slack.
ESPERA_MAX = 2.0
OPENROUTER_URL = "https://openrouter.ai/api/v1/chat/completions"
INSTRUCCION = (
    "Convierte la orden del usuario en una accion del bot de videos. "
    "Responde solo con el JSON del esquema. Si no esta claro, accion no_entendido."
)


def llamar_llm_openrouter(clave, modelo, texto, esquema, post=None):
    """Llama al LLM con salida JSON estructurada y temperatura 0."""
    if post is None:
        import requests
        post = requests.post
    r = post(
        OPENROUTER_URL,
        headers={"Authorization": f"Bearer {clave}"},
        json={
            "model": modelo,
            "temperature": 0,
            "messages": [{"role": "system", "content": INSTRUCCION},
                         {"role": "user", "content": texto}],
            "response_format": {
                "type": "json_schema",
                "json_schema": {"name": "orden", "strict": False, "schema": esquema},
            },
        },
        timeout=30,
    )
    r.raise_for_status()
    return json.loads(r.json()["choices"][0]["message"]["content"])


def enviar_slack(token, canal, texto, bloques=None, post=None):
    """Publica con chat.postMessage; falla si Slack contesta ``ok: false``.

    Slack devuelve HTTP 200 aunque falle (bot fuera del canal, token invalido,
    ``value`` de mas de 2000 caracteres), asi que se comprueba el campo ``ok``.
    La excepcion lleva solo el campo ``error``, nunca el token.
    """
    if post is None:
        import requests
        post = requests.post
    cuerpo = {"channel": canal, "text": texto}
    if bloques:
        cuerpo["blocks"] = bloques
    r = post("https://slack.com/api/chat.postMessage",
             headers={"Authorization": f"Bearer {token}"}, json=cuerpo, timeout=15)
    r.raise_for_status()
    datos = r.json()
    if not datos.get("ok"):
        raise RuntimeError(f"slack: {datos.get('error', 'desconocido')}")


def _en_hilo(fn):
    def seguro():
        try:
            fn()
        except Exception as e:  # nunca el mensaje: podria arrastrar datos sensibles
            log.error("fallo en tarea de fondo: %s", type(e).__name__)
    t = threading.Thread(target=seguro, daemon=True)
    t.start()
    t.join(ESPERA_MAX)


def _predeterminados(leer_job) -> dict:
    try:
        params = leer_job()["settings"].get("parameters", [])
    except Exception as e:  # solo el tipo: el mensaje podria traer datos
        log.error("no se pudo leer el job para los valores por defecto: %s",
                  type(e).__name__)
        return None
    return {p["name"]: p["default"] for p in params if p.get("default") is not None}


def _texto_consulta(accion, datos, parametros=None) -> str:
    datos = datos or {}
    if datos.get("no_disponible"):
        return "Esa consulta todavia no esta conectada."
    if accion == "consultar_estado":
        return texto_resultado(datos)
    clasif = clasificar_tiktok(datos.get("generados", []), datos.get("subidas", []))
    if accion == "listar_pendientes":
        pendientes = clasif["pendientes"]
        tope = (parametros or {}).get("max")
        if tope:
            pendientes = pendientes[:tope]
        return texto_estado_videos({"pendientes": pendientes}, {})
    return texto_estado_videos(clasif, agrupar_por_canal(datos.get("filas", [])))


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
    usados: set[str] = set()  # identificadores de boton ya consumidos
    candado = threading.Lock()

    def autenticada(cuerpo: bytes) -> bool:
        return firma_valida(secreto,
                            request.headers.get("X-Slack-Request-Timestamp"),
                            cuerpo,
                            request.headers.get("X-Slack-Signature"))

    def atender(texto, canal):
        responder = deps["responder"]
        try:
            orden = deps["interpretar"](texto)
            accion = orden.get("accion") or "no_entendido"
            parametros = interp.validar(accion, orden.get("parametros") or {})
        except ValueError as e:
            responder(canal, str(e))
            return
        if accion == "no_entendido":
            responder(canal, "No entendi la orden. Puedes reformularla?")
        elif accion == "lanzar_lote":
            valor = json.dumps({"id": uuid.uuid4().hex, "a": accion, "p": parametros})
            pred = _predeterminados(deps["leer_job"])
            bloques = tarjeta_confirmacion(accion, parametros, pred or {}, valor)
            if pred is None:
                aviso = {"type": "section", "text": {"type": "mrkdwn", "text":
                         "No pude leer los valores por defecto del job; "
                         "lo no mencionado usara lo que tenga el job."}}
                bloques.insert(len(bloques) - 1, aviso)
            responder(canal, "Confirma la accion", bloques)
        else:
            try:
                datos = deps["consultar"](accion=accion, parametros=parametros)
                texto_resp = _texto_consulta(accion, datos, parametros)
            except Exception as e:
                log.error("consultar fallo: %s", type(e).__name__)
                responder(canal, "No pude hacer la consulta "
                                 f"({type(e).__name__}). Revisa el identificador "
                                 "de la corrida e intentalo de nuevo.")
                return
            responder(canal, texto_resp)

    def decir(canal, texto, run_id=None):
        try:
            deps["responder"](canal, texto)
        except Exception as e:
            if run_id is not None:
                log.error("corrida %s lanzada, pero la respuesta fallo: %s",
                          run_id, type(e).__name__)
            else:
                log.error("la respuesta fallo: %s", type(e).__name__)

    def ejecutar(valor, canal):
        try:
            carga = json.loads(valor)
            ident = carga["id"]
            if carga["a"] != "lanzar_lote" or not isinstance(ident, str):
                raise ValueError
            # Los parametros del boton se revalidan: nunca se lanza con vacios.
            parametros = interp.validar("lanzar_lote", carga["p"])
        except (ValueError, KeyError, TypeError):
            decir(canal, "Esa confirmacion ya no es valida, pidemelo otra vez.")
            return
        # Un solo uso por boton: se consume antes de lanzar, y se queda
        # consumido aunque lanzar falle (no sabemos si el run llego a nacer).
        # La red (responder) va fuera del candado.
        with candado:
            repetido = ident in usados
            usados.add(ident)
        if repetido:
            decir(canal, "Esa orden ya se ejecuto.")
            return
        try:
            run = deps["lanzar"](parametros)
        except Exception as e:
            log.error("lanzar fallo: %s", type(e).__name__)
            decir(canal, f"No pude lanzar el job ({type(e).__name__}).")
            return
        decir(canal, texto_resultado({"run_id": run.get("run_id"), "estado": "lanzado",
                                      "run_page_url": run.get("run_page_url")}),
              run_id=run.get("run_id"))

    def cancelar(valor, canal):
        # Cancelar consume el id igual que Ejecutar: la tarjeta queda invalida.
        try:
            ident = json.loads(valor)["id"]
            if isinstance(ident, str):
                with candado:
                    usados.add(ident)
        except (ValueError, KeyError, TypeError):
            pass
        decir(canal, "Cancelado.")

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
            _en_hilo(lambda: atender(texto, canal))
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
                _en_hilo(lambda v=accion.get("value", ""): ejecutar(v, canal))
            elif accion.get("action_id") == "cancelar":
                _en_hilo(lambda v=accion.get("value", ""): cancelar(v, canal))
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
