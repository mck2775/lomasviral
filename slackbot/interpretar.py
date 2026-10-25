"""Interpretacion de lenguaje natural a una accion tipada del bot de Slack.

El LLM recibe el texto libre y el JSON Schema ``ESQUEMA`` y devuelve una
accion con sus parametros. Nada de lo que devuelve el LLM se da por bueno sin
pasar por ``validar``: tipos y rangos se comprueban aqui, en codigo.

``interpretar`` no lee secretos: el llamador inyecta ``llamar_llm``, que es
quien habla con OpenRouter (la clave viaja en cabecera ``Authorization``).
"""

from collections.abc import Callable
from typing import Any

MAX_CANTIDAD = 20
MAX_LIKES = 10_000_000
CANALES = ("tiktok", "youtube", "facebook")

ACCIONES_CONSULTA = ("consultar_estado", "listar_pendientes", "estado_videos")
ACCIONES = ("lanzar_lote", *ACCIONES_CONSULTA, "no_entendido")

ESQUEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "accion": {"type": "string", "enum": list(ACCIONES)},
        "parametros": {
            "type": "object",
            "properties": {
                "cantidad": {"type": ["integer", "null"], "minimum": 1, "maximum": MAX_CANTIDAD},
                "hashtags": {"type": ["array", "null"], "items": {"type": "string"}},
                "min_likes": {"type": ["integer", "null"], "minimum": 0, "maximum": MAX_LIKES},
                "top_n": {"type": ["integer", "null"], "minimum": 1},
                "usar_apify": {"type": ["boolean", "null"]},
                "canales": {
                    "type": ["array", "null"],
                    "items": {"type": "string", "enum": list(CANALES)},
                },
            },
            "additionalProperties": False,
        },
    },
    "required": ["accion", "parametros"],
    "additionalProperties": False,
}


def _no_entendido() -> dict:
    return {"accion": "no_entendido", "parametros": {}}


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
            "top_n": _entero(parametros.get("top_n"), "top_n", 1, None),
            "usar_apify": usar_apify,
            "canales": _canales(parametros.get("canales")),
        }

    if accion in ACCIONES_CONSULTA:
        return dict(parametros)
    if accion == "no_entendido":
        return {}
    raise ValueError(f"accion desconocida: {accion!r}")


def interpretar(texto: str, llamar_llm: Callable[[str, dict], dict]) -> dict:
    """Devuelve ``{"accion", "parametros"}`` validado, o ``no_entendido``.

    Un ValueError de ``validar`` se propaga: el llamador decide que responder.
    Un fallo del LLM, o una respuesta sin accion conocida, pide aclaracion.
    El mensaje de la excepcion del LLM no se devuelve ni se registra.
    """
    try:
        crudo = llamar_llm(texto, ESQUEMA)
    except Exception:
        return _no_entendido()

    if not isinstance(crudo, dict):
        return _no_entendido()
    accion = crudo.get("accion")
    if accion not in ACCIONES:
        return _no_entendido()

    parametros = crudo.get("parametros")
    if parametros is None:
        parametros = {}
    return {"accion": accion, "parametros": validar(accion, parametros)}
