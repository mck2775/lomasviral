"""Transporte Socket Mode del bot de Slack.

Abre una conexion saliente (sin puerto ni peticiones entrantes) y traduce cada
sobre a llamadas del ``Nucleo``. La logica vive en ``slackbot.nucleo``.

Hilos: ``SocketModeClient`` ya entrega cada sobre en un hilo de su propio
pool, asi que ``procesar`` trabaja directamente en ese hilo, sin hilo extra.
El ack se envia antes de trabajar (Slack exige ack rapido).

Los tokens solo se leen del entorno y nunca se registran: ante un fallo solo
se loguea el tipo de excepcion.
"""

import functools
import logging
import os
import threading
import time

from slackbot import interpretar as interp
from slackbot.nucleo import Nucleo, enviar_slack, llamar_llm_openrouter

log = logging.getLogger("slackbot")

ESPERA_INICIAL = 1.0
ESPERA_MAX = 60.0
_VISTOS_MAX = 500


class _Vistos:
    """Memoria acotada de (canal, ts): una mencion llega como app_mention y
    como message; se atiende una sola vez."""

    def __init__(self, maximo=_VISTOS_MAX):
        self._maximo = maximo
        self._datos = {}
        self._lock = threading.Lock()

    def nuevo(self, clave) -> bool:
        with self._lock:
            if clave in self._datos:
                return False
            self._datos[clave] = None
            if len(self._datos) > self._maximo:
                self._datos.pop(next(iter(self._datos)))
            return True


def traducir(tipo, payload, nucleo, vistos=None) -> None:
    """Despacha un sobre al Nucleo. Nunca lanza: lo malformado se descarta."""
    try:
        if not isinstance(payload, dict):
            return
        if tipo == "events_api":
            evento = payload.get("event")
            if not isinstance(evento, dict):
                return
            if evento.get("type") not in ("app_mention", "message"):
                return
            # Propio bot, ediciones, borrados, etc.: cualquier subtype se ignora.
            if evento.get("bot_id") or evento.get("subtype"):
                return
            texto, canal = evento.get("text"), evento.get("channel")
            if not texto or not canal:
                return
            if vistos is not None and not vistos.nuevo((canal, evento.get("ts"))):
                return
            nucleo.atender(texto, canal)
        elif tipo == "interactive":
            if payload.get("type") != "block_actions":
                return
            canal = (payload.get("channel") or {}).get("id")
            for accion in payload.get("actions") or []:
                if not isinstance(accion, dict):
                    continue
                valor = accion.get("value", "")
                if accion.get("action_id") == "ejecutar":
                    nucleo.ejecutar(valor, canal)
                elif accion.get("action_id") == "cancelar":
                    nucleo.cancelar(valor, canal)
    except Exception as e:  # nunca el mensaje: podria arrastrar datos sensibles
        log.error("fallo al procesar sobre: %s", type(e).__name__)


def construir_deps(cliente, sec, modelo) -> dict:
    """Mismo cableado de produccion que ``slackbot.app.main``."""
    from slackbot.acciones import JOB_LOTES, lanzar

    def llm(texto, esquema):
        return llamar_llm_openrouter(sec["openrouter_api_key"], modelo, texto, esquema)

    def responder(canal, texto, bloques=None):
        enviar_slack(sec["slack_bot_token"], canal, texto, bloques)

    def consultar(accion, parametros):
        if accion != "consultar_estado":
            return {"no_disponible": True}
        run_id = parametros.get("run_id")
        if run_id is None:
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

    return {
        "interpretar": lambda texto: interp.interpretar(texto, llm),
        "lanzar": functools.partial(lanzar, cliente),
        "leer_job": lambda: cliente.jobs.get(job_id=JOB_LOTES).as_dict(),
        "consultar": consultar,
        "responder": responder,
    }


def _escuchar(cliente_socket, nucleo):
    from slack_sdk.socket_mode.response import SocketModeResponse

    vistos = _Vistos()

    def procesar(client, req):
        try:
            client.send_socket_mode_response(
                SocketModeResponse(envelope_id=req.envelope_id))
        except Exception as e:
            log.error("fallo al hacer ack: %s", type(e).__name__)
        traducir(req.type, req.payload, nucleo, vistos)

    cliente_socket.socket_mode_request_listeners.append(procesar)


def ejecutar_con_reconexion(cliente_socket, sondeo=5.0, dormir=time.sleep,
                            seguir=lambda: True):
    """Mantiene la conexion: si cae, reintenta con espera creciente."""
    espera = ESPERA_INICIAL
    while seguir():
        try:
            if not cliente_socket.is_connected():
                cliente_socket.connect()
                espera = ESPERA_INICIAL
                log.info("socket mode conectado")
            dormir(sondeo)
        except Exception as e:  # solo el tipo: nada de tokens
            log.error("socket caido (%s); reintento en %.0fs", type(e).__name__, espera)
            dormir(espera)
            espera = min(espera * 2, ESPERA_MAX)


def main():
    from databricks.sdk import WorkspaceClient
    from slack_sdk import WebClient
    from slack_sdk.socket_mode import SocketModeClient

    from slackbot import config

    logging.basicConfig(level=logging.INFO)
    app_token = os.environ["SLACK_APP_TOKEN"]
    bot_token = os.environ["SLACK_BOT_TOKEN"]
    cliente = WorkspaceClient()
    clave = os.environ.get("OPENROUTER_API_KEY") or config.secretos(cliente)["openrouter_api_key"]
    sec = {"slack_bot_token": bot_token, "openrouter_api_key": clave}
    modelo = os.environ.get("OPENROUTER_MODEL", "anthropic/claude-sonnet-4.5")

    nucleo = Nucleo(sec, construir_deps(cliente, sec, modelo))
    socket = SocketModeClient(app_token=app_token, web_client=WebClient(token=bot_token))
    _escuchar(socket, nucleo)
    ejecutar_con_reconexion(socket)


if __name__ == "__main__":
    main()
