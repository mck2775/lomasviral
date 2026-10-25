"""Interpretacion de lenguaje natural a una accion tipada del bot de Slack.

El LLM recibe el texto libre y el JSON Schema ``ESQUEMA`` y devuelve una
accion con sus parametros. Nada de lo que devuelve el LLM se da por bueno sin
pasar por ``validar``: tipos y rangos se comprueban aqui, en codigo.

``interpretar`` no lee secretos: el llamador inyecta ``llamar_llm``, que es
quien habla con OpenRouter (la clave viaja en cabecera ``Authorization``).
Ese llamador DEBE armar la peticion con ``response_format`` de tipo
``json_schema`` a partir de ``ESQUEMA`` y con ``temperature=0``; si no, la
respuesta deja de ser determinista y este modulo no puede garantizarlo solo.
"""

import logging
from collections.abc import Callable
from typing import Any

log = logging.getLogger("slackbot")

MAX_CANTIDAD = 20
MAX_LIKES = 10_000_000
MAX_TOP_N = 100
MAX_PENDIENTES = 100
CANALES = ("tiktok", "youtube", "facebook")

ACCIONES_CONSULTA = ("consultar_estado", "listar_pendientes", "estado_videos")
ACCIONES = ("lanzar_lote", *ACCIONES_CONSULTA, "no_entendido")

def _nulo(esquema: dict) -> dict:
    """Hace opcional un tipo combinando con `null` mediante `anyOf`.

    No se usa `"type": ["integer", "null"]`, que es JSON Schema valido pero el
    proveedor rechaza en salida estructurada: la peticion entera falla con
    HTTP 400. `anyOf` con `{"type": "null"}` si pasa.
    """
    return {"anyOf": [esquema, {"type": "null"}]}


_ENTERO = {"type": "integer"}
_TEXTO = {"type": "string"}

# Subconjunto estricto: todos los campos en `required` y `anyOf` para lo
# opcional. Los rangos (minimum/maximum) NO van aqui a proposito: el proveedor
# no los admite en modo estricto y `validar` ya los aplica en codigo, que es
# donde de verdad se garantizan.
ESQUEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "accion": {"type": "string", "enum": list(ACCIONES)},
        "parametros": {
            "type": "object",
            "properties": {
                "cantidad": _nulo(_ENTERO),
                "hashtags": _nulo({"type": "array", "items": _TEXTO}),
                "min_likes": _nulo(_ENTERO),
                "top_n": _nulo(_ENTERO),
                "usar_apify": _nulo({"type": "boolean"}),
                "canales": _nulo({"type": "array",
                                  "items": {"type": "string", "enum": list(CANALES)}}),
                # Parametros de las acciones de consulta. Van en el mismo
                # objeto porque `additionalProperties: False` impediria al
                # modelo emitirlos si no estuvieran declarados aqui.
                "run_id": _nulo(_TEXTO),
                "max": _nulo(_ENTERO),
                "desde": _nulo(_TEXTO),
                "canal": _nulo({"type": "string", "enum": list(CANALES)}),
            },
            "required": ["cantidad", "hashtags", "min_likes", "top_n", "usar_apify",
                         "canales", "run_id", "max", "desde", "canal"],
            "additionalProperties": False,
        },
    },
    "required": ["accion", "parametros"],
    "additionalProperties": False,
}


def _no_entendido() -> dict:
    return {"accion": "no_entendido", "parametros": {}}


def _motivo(e: Exception) -> str:
    """Explicacion corta de un fallo del LLM, sin datos del usuario.

    Solo se extraen el codigo HTTP y el campo ``error`` de OpenRouter, que son
    diagnosticos del proveedor. El cuerpo completo NO se registra: lleva el
    ``messages`` de la peticion, o sea el texto que escribio la persona.
    """
    respuesta = getattr(e, "response", None)
    if respuesta is None:
        return "sin respuesta HTTP"
    estado = getattr(respuesta, "status_code", "?")
    try:
        error = respuesta.json().get("error")
    except Exception:
        error = None
    if isinstance(error, dict):
        error = error.get("message") or error.get("code")
    # Acotado: un error del proveedor no debe llenar el log.
    return f"HTTP {estado}: {str(error)[:200]}" if error else f"HTTP {estado}"


def _entero(valor: Any, nombre: str, minimo: int, maximo: int | None) -> int | None:
    """Devuelve el entero validado, None si no viene, o lanza ValueError."""
    if valor is None:
        return None
    # bool es subclase de int: sin este filtro un `true` del LLM pasaria como 1.
    if isinstance(valor, bool) or not isinstance(valor, int):
        raise ValueError(f"{nombre} debe ser un entero, no {type(valor).__name__}")
    if valor < minimo or (maximo is not None and valor > maximo):
        raise ValueError(f"{nombre} fuera de rango ({minimo}..{maximo})")
    return valor


def _hashtags(valor: Any) -> list[str] | None:
    """Quita la almohadilla y los espacios. Lista vacia equivale a None."""
    if valor is None:
        return None
    if not isinstance(valor, list):
        raise ValueError("hashtags debe ser una lista")
    limpios: list[str] = []
    for h in valor:
        if not isinstance(h, str):
            raise ValueError("hashtags: cada elemento debe ser texto")
        normal = h.strip().lstrip("#").strip()
        if not normal:
            raise ValueError("hashtags: hay un elemento vacio")
        limpios.append(normal)
    return limpios or None


def _canales(valor: Any) -> list[str]:
    if not isinstance(valor, list) or not valor:
        raise ValueError(f"canal: hace falta al menos uno de {', '.join(CANALES)}")
    for c in valor:
        if c not in CANALES:
            raise ValueError(f"canal desconocido: {c!r}")
    return list(valor)


def validar(accion: str, parametros: dict) -> dict:
    """Comprueba tipos y rangos de los parametros y devuelve su forma limpia.

    Lanza ValueError con el motivo si algo esta fuera de rango. No corrige en
    silencio: una cantidad de 10 como texto o un canal ajeno se rechaza.
    """
    if not isinstance(parametros, dict):
        raise ValueError("parametros debe ser un objeto")

    if accion == "lanzar_lote":
        cantidad = parametros.get("cantidad")
        if cantidad is None:
            raise ValueError("cantidad es obligatoria")
        min_likes = parametros.get("min_likes")
        usar_apify = parametros.get("usar_apify")
        if usar_apify is not None and not isinstance(usar_apify, bool):
            raise ValueError("usar_apify debe ser booleano")
        return {
            "cantidad": _entero(cantidad, "cantidad", 1, MAX_CANTIDAD),
            "hashtags": _hashtags(parametros.get("hashtags")),
            "min_likes": _entero(min_likes, "min_likes", 0, MAX_LIKES),
            "top_n": _entero(parametros.get("top_n"), "top_n", 1, MAX_TOP_N),
            "usar_apify": usar_apify,
            "canales": _canales(parametros.get("canales")),
        }

    # Las acciones de consulta tambien se filtran: `additionalProperties: False`
    # en ESQUEMA es una promesa al modelo, no una garantia de codigo, y una
    # clave inventada llegaria tal cual a la consulta SQL de la tarea 5.
    if accion == "consultar_estado":
        run_id = parametros.get("run_id")
        if run_id is not None and not isinstance(run_id, str):
            raise ValueError("run_id debe ser texto")
        return {"run_id": run_id.strip() or None if run_id else None}

    if accion == "listar_pendientes":
        return {"max": _entero(parametros.get("max"), "max", 1, MAX_PENDIENTES)}

    if accion == "estado_videos":
        desde = parametros.get("desde")
        if desde is not None and not isinstance(desde, str):
            raise ValueError("desde debe ser una fecha en texto (AAAA-MM-DD)")
        canal = parametros.get("canal")
        if canal is not None and canal not in CANALES:
            raise ValueError(f"canal desconocido: {canal!r}")
        return {"desde": desde, "canal": canal}

    if accion == "no_entendido":
        return {}
    raise ValueError(f"accion desconocida: {accion!r}")


def interpretar(texto: str, llamar_llm: Callable[[str, dict], dict]) -> dict:
    """Devuelve ``{"accion", "parametros"}`` validado, o ``no_entendido``.

    Un ValueError de ``validar`` se propaga: el llamador decide que responder.
    Un fallo del LLM, o una respuesta sin accion conocida, pide aclaracion.

    El motivo del fallo SI se registra (tipo de excepcion, codigo HTTP y el
    ``error`` de OpenRouter), porque sin el «no entendi» es indistinguible de
    «la clave es invalida», «el modelo no existe» o «el proveedor rechaza el
    esquema». Nunca se registra el mensaje crudo de la excepcion ni la clave:
    el primero puede arrastrar el cuerpo de la peticion, que lleva el texto del
    usuario.
    """
    try:
        crudo = llamar_llm(texto, ESQUEMA)
    except Exception as e:
        log.error("el LLM fallo (%s): %s", type(e).__name__, _motivo(e))
        return _no_entendido()

    if not isinstance(crudo, dict):
        log.warning("el LLM devolvio %s, no un objeto", type(crudo).__name__)
        return _no_entendido()
    accion = crudo.get("accion")
    if accion not in ACCIONES:
        # El valor viene del modelo y no del usuario, pero se acota: se nombra
        # igualmente porque sin el, un esquema mal enviado no se distingue.
        log.warning("el LLM devolvio una accion desconocida: %r", accion)
        return _no_entendido()

    parametros = crudo.get("parametros")
    if parametros is None:
        parametros = {}
    return {"accion": accion, "parametros": validar(accion, parametros)}
