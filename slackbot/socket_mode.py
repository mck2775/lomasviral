"""Transporte Socket Mode del bot de Slack.

Abre una conexion saliente (sin puerto ni peticiones entrantes) y traduce cada
sobre a llamadas del ``Nucleo``. La logica vive en ``slackbot.nucleo``.

Hilos: ``SocketModeClient`` ya entrega cada sobre en un hilo de su propio
pool, asi que el procesador trabaja directamente en ese hilo, sin hilo extra.
El ack se envia a mano antes de trabajar (el SDK no hace auto-ack; eso es Bolt).

Reconexion: el SDK se crea con ``auto_reconnect_enabled=False`` y la
reconexion la gobierna ``ejecutar_con_reconexion``, que pide URL nueva y mide
el exito con ``is_connected()`` (``connect()`` del SDK no lanza ante un fallo
de red).

Secretos: los tokens solo se leen del entorno y este modulo nunca los
registra; ante un fallo solo loguea el tipo de excepcion. El SDK de Slack, en
cambio, loguea el mensaje de sus errores de conexion, por eso su logger se
sube a WARNING en ``main``.

Puerto: Slack ya no envia peticiones entrantes, pero una Databricks App exige
que algo escuche en ``DATABRICKS_APP_PORT``; si nada se enlaza, la plataforma
da la app por caida y la reinicia. ``main`` levanta ``arrancar_servidor_salud``
en ese puerto (solo responde 200, no expone nada del bot) y el bucle del socket
corre en el hilo principal.
"""

import logging
import os
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer

from slackbot.cableado import construir_deps
from slackbot.nucleo import Nucleo

log = logging.getLogger("slackbot")

ESPERA_INICIAL = 1.0
ESPERA_MAX = 60.0
_VISTOS_MAX = 500
# Errores de autenticacion: reintentar no sirve.
_ERRORES_FATALES = ("invalid_auth", "not_allowed_token_type")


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


def _seguro(fn, *args):
    try:
        fn(*args)
    except Exception as e:  # nunca el mensaje: podria arrastrar datos sensibles
        log.error("fallo al procesar sobre: %s", type(e).__name__)


def traducir(tipo, payload, nucleo, vistos=None) -> None:
    """Despacha un sobre al Nucleo. Nunca lanza: lo malformado se descarta."""
    try:
        if not isinstance(payload, dict):
            return
        if tipo == "events_api":
            evento = payload.get("event")
            if not isinstance(evento, dict):
                return
            clase = evento.get("type")
            if clase not in ("app_mention", "message"):
                return
            # Propio bot, ediciones, borrados, etc.: cualquier subtype se ignora.
            if evento.get("bot_id") or evento.get("subtype"):
                return
            # `app_mention` es una mencion explicita: se atiende siempre.
            # `message` llega de TODO canal donde este el bot, mencione o no,
            # y no queremos gastar una llamada al LLM ni responder «no te
            # entendi» a la conversacion de otras personas. Solo se atiende
            # si es un mensaje directo (channel_type "im").
            if clase == "message" and evento.get("channel_type") != "im":
                return
            texto, canal = evento.get("text"), evento.get("channel")
            if not texto or not canal:
                return
            ts = evento.get("ts")
            # Sin ts no se deduplica: (canal, None) bloquearia el canal entero.
            if vistos is not None and ts is not None and not vistos.nuevo((canal, ts)):
                return
            _seguro(nucleo.atender, texto, canal)
        elif tipo == "interactive":
            if payload.get("type") != "block_actions":
                return
            canal = ((payload.get("channel") or {}).get("id")
                     or (payload.get("container") or {}).get("channel_id"))
            if not canal:
                return  # sin canal no se puede responder: lanzar seria invisible
            acciones = payload.get("actions")
            if not isinstance(acciones, list):
                return
            for accion in acciones:
                if not isinstance(accion, dict):
                    continue
                valor = accion.get("value", "")
                if accion.get("action_id") == "ejecutar":
                    _seguro(nucleo.ejecutar, valor, canal)
                elif accion.get("action_id") == "cancelar":
                    _seguro(nucleo.cancelar, valor, canal)
    except Exception as e:
        log.error("sobre malformado: %s", type(e).__name__)


def crear_procesador(nucleo, vistos=None):
    """Listener para ``SocketModeClient``: ack primero, luego el Nucleo."""
    from slack_sdk.socket_mode.response import SocketModeResponse

    vistos = vistos if vistos is not None else _Vistos()

    def procesar(client, req):
        try:
            client.send_socket_mode_response(
                SocketModeResponse(envelope_id=req.envelope_id))
        except Exception as e:
            log.error("fallo al hacer ack: %s", type(e).__name__)
        traducir(req.type, req.payload, nucleo, vistos)

    return procesar


def _es_fatal(e) -> bool:
    try:
        return e.response["error"] in _ERRORES_FATALES
    except Exception:
        return False


def ejecutar_con_reconexion(cliente_socket, sondeo=5.0, dormir=time.sleep,
                            seguir=lambda: True):
    """Mantiene la conexion; si cae, reintenta con espera creciente.

    Pide URL nueva en cada intento y mide el exito con ``is_connected()``.
    Con ``invalid_auth`` / ``not_allowed_token_type`` lanza ``SystemExit``.
    """
    espera = ESPERA_INICIAL
    while seguir():
        if cliente_socket.is_connected():
            espera = ESPERA_INICIAL
            dormir(sondeo)
            continue
        try:
            cliente_socket.connect_to_new_endpoint()
        except Exception as e:  # solo el tipo: nada de tokens
            if _es_fatal(e):
                log.error("autenticacion rechazada por Slack (%s): no se reintenta",
                          type(e).__name__)
                raise SystemExit(1)
            log.error("fallo al conectar (%s)", type(e).__name__)
        if cliente_socket.is_connected():
            log.info("socket mode conectado")
            espera = ESPERA_INICIAL
            dormir(sondeo)
        else:
            log.error("socket sin conexion; reintento en %.0fs", espera)
            dormir(espera)
            espera = min(espera * 2, ESPERA_MAX)


PUERTO_POR_DEFECTO = 8000


def puerto_salud(entorno=None) -> int:
    """Puerto que exige la plataforma: ``DATABRICKS_APP_PORT`` o 8000 en local."""
    entorno = os.environ if entorno is None else entorno
    crudo = entorno.get("DATABRICKS_APP_PORT", "")
    try:
        return int(crudo)
    except (TypeError, ValueError):
        return PUERTO_POR_DEFECTO


class _ManejadorSalud(BaseHTTPRequestHandler):
    """Responde 200 a cualquier ruta. No lee ni expone nada del bot."""

    def do_GET(self):
        self.send_response(200)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.end_headers()
        self.wfile.write(b"ok")

    def do_HEAD(self):
        self.send_response(200)
        self.end_headers()

    def log_message(self, formato, *args):
        # El logger por defecto escribe a stderr cada sondeo de la plataforma.
        log.debug("salud: " + formato, *args)


def crear_servidor_salud(puerto=None) -> HTTPServer:
    """Servidor de salud sin arrancar. El test lo levanta en un puerto efimero."""
    return HTTPServer(("0.0.0.0", puerto_salud() if puerto is None else puerto),
                      _ManejadorSalud)


def arrancar_servidor_salud(puerto=None):
    """Enlaza el puerto en un hilo daemon y devuelve ``(servidor, hilo)``.

    El hilo es daemon a proposito: el proceso no debe quedarse vivo solo para
    atender el puerto si el hilo principal termina. Devuelve el servidor para
    que quien lo arranque pueda cerrarlo (`shutdown()`), que es lo que hace el
    test.
    """
    servidor = crear_servidor_salud(puerto)
    hilo = threading.Thread(target=servidor.serve_forever, daemon=True,
                            name="salud")
    hilo.start()
    log.info("servidor de salud escuchando en el puerto %s",
             servidor.server_address[1])
    return servidor, hilo


def _secreto_o_entorno(cliente, variable, clave) -> str:
    """Valor de la variable de entorno; si falta, se lee del scope.

    Dentro de una Databricks App no hay una sesion donde nadie exporte nada: el
    contenedor arranca solo. El entorno sirve para depurar en local; en la App
    los tokens llegan del scope, que es donde se custodian.
    """
    # `.strip()` no es cosmetico: un token guardado con un salto de linea al
    # final produce `Bearer xapp-...\r\n` y el SDK revienta con
    # `Invalid header value`. Paso de verdad en el primer despliegue: el
    # secreto se cargo con `Read-Host` + tuberia y arrastro el `\r\n`.
    valor = os.environ.get(variable)
    if valor:
        return valor.strip()
    from slackbot import config
    try:
        return config.secreto(cliente, clave).strip()
    except Exception as e:
        # El tipo va en el mensaje: distinguir «la clave no existe» de «al
        # service principal le falta READ» o de un fallo de red es la
        # diferencia entre dar de alta un secreto ya existente y conceder un
        # permiso. Nunca va el valor ni el mensaje de la excepcion.
        raise SystemExit(
            f"no se pudo leer {variable} (ni en el entorno ni en el scope): "
            f"{type(e).__name__}") from None


_PREFIJOS = {"SLACK_APP_TOKEN": "xapp-", "SLACK_BOT_TOKEN": "xoxb-"}


def _validar_forma(variable: str, valor: str) -> str:
    """Comprueba el prefijo del token sin exponer nunca su valor.

    Existe por una fuga real: con un token invalido, `slack_sdk` registra la
    cabecera `Authorization` completa en su propio error, asi que el token
    acabo en claro en `databricks apps logs`. Cortarlo aqui, antes de entregar
    el valor, evita esa ruta: el error sale con el prefijo esperado y el
    nombre de la variable, nada del valor.
    """
    prefijo = _PREFIJOS.get(variable)
    if prefijo is None or valor.startswith(prefijo):
        return valor
    # Ni un caracter del valor: solo su longitud, que basta para distinguir
    # «vacio» de «es otro token».
    raise SystemExit(
        f"{variable} no empieza por {prefijo!r} (longitud {len(valor)}): "
        "revisa el secreto en el scope")


def _clave_openrouter(cliente) -> str:
    return _secreto_o_entorno(cliente, "OPENROUTER_API_KEY", "openrouter_api_key")


def main():
    from databricks.sdk import WorkspaceClient
    from slack_sdk import WebClient
    from slack_sdk.socket_mode import SocketModeClient

    logging.basicConfig(level=logging.INFO)
    logging.getLogger("slack_sdk").setLevel(logging.WARNING)
    # PRIMERO el puerto, luego cualquier red: crear el WorkspaceClient y leer
    # del scope son llamadas que pueden tardar o reintentarse, y la plataforma
    # da la app por caida si el puerto sigue cerrado.
    arrancar_servidor_salud()

    cliente = WorkspaceClient()
    app_token = _validar_forma(
        "SLACK_APP_TOKEN",
        _secreto_o_entorno(cliente, "SLACK_APP_TOKEN", "slack_app_token"))
    bot_token = _validar_forma(
        "SLACK_BOT_TOKEN",
        _secreto_o_entorno(cliente, "SLACK_BOT_TOKEN", "slack_bot_token"))
    sec = {"slack_bot_token": bot_token,
           "openrouter_api_key": _clave_openrouter(cliente)}
    modelo = os.environ.get("OPENROUTER_MODEL", "anthropic/claude-sonnet-4.5")

    nucleo = Nucleo(sec, construir_deps(cliente, sec, modelo))
    socket = SocketModeClient(app_token=app_token,
                              web_client=WebClient(token=bot_token),
                              auto_reconnect_enabled=False)
    socket.socket_mode_request_listeners.append(crear_procesador(nucleo))
    ejecutar_con_reconexion(socket)


if __name__ == "__main__":
    main()
