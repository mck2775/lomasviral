"""Nucleo del bot de Slack, independiente del transporte (HTTP o Socket Mode).

Contiene la logica de ``atender`` (texto libre), ``ejecutar`` y ``cancelar``
(botones). No sabe nada de Flask ni de HTTP: todo lo que toca red entra por
``deps`` (``interpretar``, ``lanzar``, ``leer_job``, ``consultar``,
``responder``).

El registro de botones ya consumidos (``usados``) vive en la instancia, nunca
a nivel de modulo. Ninguna orden se ejecuta sin pasar por ``validar`` y por el
boton «Ejecutar». Los secretos solo viajan en la cabecera ``Authorization``;
no se registran.
"""

import json
import logging
import threading
import uuid

from slackbot import interpretar as interp
from slackbot.acciones import agrupar_por_canal, clasificar_tiktok
from slackbot.slack import tarjeta_confirmacion, texto_estado_videos, texto_resultado

log = logging.getLogger("slackbot")

OPENROUTER_URL = "https://openrouter.ai/api/v1/chat/completions"
INSTRUCCION = (
    "Conviertes ordenes en espanol (o ingles) sobre un pipeline de videos "
    "cortos en una accion del bot. Responde SOLO con el JSON del esquema.\n"
    "\n"
    "Acciones:\n"
    "- lanzar_lote: producir un lote nuevo de videos. Exige 'cantidad'. "
    "Ej.: «hazme 5 videos», «lanza un lote de 3 para tiktok».\n"
    "- consultar_estado: estado de una corrida del job. Parametro opcional "
    "'run_id'. Ej.: «como va la corrida», «estado del job».\n"
    "- listar_pendientes: guiones generados que aun no se han subido. "
    "Ej.: «que hay pendiente», «que videos faltan por subir».\n"
    "- estado_videos: videos ya subidos y su resultado por canal. Parametros "
    "opcionales 'desde' (AAAA-MM-DD) y 'canal'. "
    "Ej.: «estado de los videos», «como van los videos», «que se subio hoy a "
    "tiktok», «resumen de los videos».\n"
    "- no_entendido: solo si la frase no es una orden sobre videos, o no se "
    "puede mapear a ninguna de las anteriores con seguridad.\n"
    "\n"
    "Ante la duda entre no_entendido y una consulta, prefiere la consulta: "
    "preguntar por videos es siempre estado_videos o listar_pendientes, segun "
    "se refiera a lo ya publicado o a lo que falta. Usa no_entendido solo para "
    "saludos, charla o temas ajenos al pipeline.\n"
    "En 'parametros' incluye solo lo que el usuario haya dicho; el resto va "
    "como null. No inventes valores."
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



def predeterminados(leer_job) -> dict:
    try:
        params = leer_job()["settings"].get("parameters", [])
    except Exception as e:  # solo el tipo: el mensaje podria traer datos
        log.error("no se pudo leer el job para los valores por defecto: %s",
                  type(e).__name__)
        return None
    return {p["name"]: p["default"] for p in params if p.get("default") is not None}


def texto_consulta(accion, datos, parametros=None) -> str:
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


class Nucleo:
    def __init__(self, secretos: dict, deps: dict):
        self.secretos = secretos
        self.deps = deps
        self.usados: set[str] = set()  # identificadores de boton ya consumidos
        self._candado = threading.Lock()

    def enviar_slack(self, canal, texto, bloques=None, post=None):
        return enviar_slack(self.secretos["slack_bot_token"], canal, texto,
                            bloques, post=post)

    def llamar_llm_openrouter(self, modelo, texto, esquema, post=None):
        return llamar_llm_openrouter(self.secretos["openrouter_api_key"], modelo,
                                     texto, esquema, post=post)

    def atender(self, texto, canal):
        responder = self.deps["responder"]
        try:
            orden = self.deps["interpretar"](texto)
            accion = orden.get("accion") or "no_entendido"
            parametros = interp.validar(accion, orden.get("parametros") or {})
        except ValueError as e:
            responder(canal, str(e))
            return
        if accion == "no_entendido":
            responder(canal, "No entendi la orden. Puedes reformularla?")
        elif accion == "lanzar_lote":
            valor = json.dumps({"id": uuid.uuid4().hex, "a": accion, "p": parametros})
            pred = predeterminados(self.deps["leer_job"])
            bloques = tarjeta_confirmacion(accion, parametros, pred or {}, valor)
            if pred is None:
                aviso = {"type": "section", "text": {"type": "mrkdwn", "text":
                         "No pude leer los valores por defecto del job; "
                         "lo no mencionado usara lo que tenga el job."}}
                bloques.insert(len(bloques) - 1, aviso)
            responder(canal, "Confirma la accion", bloques)
        else:
            try:
                datos = self.deps["consultar"](accion=accion, parametros=parametros)
                texto_resp = texto_consulta(accion, datos, parametros)
            except Exception as e:
                # El detalle va al log; a Slack solo el tipo. El consejo cambia
                # segun la accion: hablar del «identificador de la corrida» ante
                # un fallo de SQL manda a la persona a mirar donde no esta el
                # problema.
                # Solo el mensaje de NUESTROS RuntimeError, que lleva estados y
                # tipos y nunca valores ni SQL: es lo que separa «faltan
                # permisos» de «el warehouse tardo». El de una excepcion ajena
                # (el SDK) no se registra, porque no controlamos que contiene.
                detalle = ""
                if type(e) is RuntimeError:
                    detalle = f": {e}"
                log.error("consultar fallo (%s): %s%s", accion,
                          type(e).__name__, detalle)
                if accion == "consultar_estado":
                    ayuda = "Revisa el identificador de la corrida."
                else:
                    ayuda = ("No pude leer las tablas del pipeline. "
                             "Puede faltar permiso o tardar el warehouse; "
                             "revisa el log de la app.")
                responder(canal, f"No pude hacer la consulta "
                                 f"({type(e).__name__}). {ayuda}")
                return
            responder(canal, texto_resp)

    def decir(self, canal, texto, run_id=None):
        try:
            self.deps["responder"](canal, texto)
        except Exception as e:
            if run_id is not None:
                log.error("corrida %s lanzada, pero la respuesta fallo: %s",
                          run_id, type(e).__name__)
            else:
                log.error("la respuesta fallo: %s", type(e).__name__)

    def ejecutar(self, valor, canal):
        try:
            carga = json.loads(valor)
            ident = carga["id"]
            if carga["a"] != "lanzar_lote" or not isinstance(ident, str):
                raise ValueError
            # Los parametros del boton se revalidan: nunca se lanza con vacios.
            parametros = interp.validar("lanzar_lote", carga["p"])
        except (ValueError, KeyError, TypeError):
            self.decir(canal, "Esa confirmacion ya no es valida, pidemelo otra vez.")
            return
        # Un solo uso por boton: se consume antes de lanzar, y se queda
        # consumido aunque lanzar falle (no sabemos si el run llego a nacer).
        # La red (responder) va fuera del candado.
        with self._candado:
            repetido = ident in self.usados
            self.usados.add(ident)
        if repetido:
            self.decir(canal, "Esa orden ya se ejecuto.")
            return
        try:
            run = self.deps["lanzar"](parametros)
        except Exception as e:
            log.error("lanzar fallo: %s", type(e).__name__)
            self.decir(canal, f"No pude lanzar el job ({type(e).__name__}).")
            return
        self.decir(canal, texto_resultado({"run_id": run.get("run_id"), "estado": "lanzado",
                                      "run_page_url": run.get("run_page_url")}),
              run_id=run.get("run_id"))

    def cancelar(self, valor, canal):
        # Cancelar consume el id igual que Ejecutar: la tarjeta queda invalida.
        try:
            ident = json.loads(valor)["id"]
            if isinstance(ident, str):
                with self._candado:
                    self.usados.add(ident)
        except (ValueError, KeyError, TypeError):
            pass
        self.decir(canal, "Cancelado.")
