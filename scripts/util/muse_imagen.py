"""Genera imágenes con `meta/muse-image` vía la API de imágenes de OpenRouter.

Muse Image es el modelo de imagen de Meta; OpenRouter lo sirve a $0.01 por
imagen, sin recargo, con la misma clave (`openrouter_api_key`) que ya usa el
pipeline para los guiones. No hay que crear cuenta nueva ni secreto nuevo.

Se usa la ruta `/api/v1/images`, distinta de `/api/v1/chat/completions`: el
modelo de imagen no se pide por chat. La respuesta trae una entrada por imagen
en `data`, con `b64_json` (por defecto) o una `url` temporal, que caduca a las
24 h y por eso nunca se guarda.

El módulo es **autocontenido** a propósito, igual que `llm_openrouter.py`: se
copia al volumen `/Volumes/tiktok/default/videos/lib/scripts/`, que usa layout
plano, así que un `from scripts.util.X import ...` fallaría desplegado.
"""

from __future__ import annotations

import base64
import time

import requests

URL = "https://openrouter.ai/api/v1/images"
MODELO = "meta/muse-image"
SCOPE = "tiktok_pipeline"
CLAVE_SECRETO = "openrouter_api_key"

# Precio publicado de Muse Image en OpenRouter. Se usa como respaldo cuando la
# respuesta no trae `usage.cost`; si lo trae, manda lo que diga la respuesta.
COSTO_POR_IMAGEN = 0.01

# 429 y 5xx son transitorios; 401/402 no. Mismo criterio que `llm_openrouter`.
REINTENTOS = 3
ESPERA_BASE = 4.0
TIMEOUT = 300

# OpenRouter rechaza cualquier otra cosa con HTTP 400 `invalid_value`. En
# particular NO acepta "jpg": hay que mandar "jpeg".
FORMATOS_VALIDOS = ("png", "jpeg", "webp", "svg", "gif")
ALIAS_FORMATO = {"jpg": "jpeg"}


def _normalizar_formato(formato: str) -> str:
    """Traduce 'jpg' a 'jpeg' y rechaza lo que la API no admite.

    Se hace aquí y no en la API porque "jpg" es lo natural de escribir y el 400
    de OpenRouter no dice cómo arreglarlo. Un formato inválido no debe gastar
    una llamada.
    """
    limpio = (formato or "").strip().lower()
    limpio = ALIAS_FORMATO.get(limpio, limpio)
    if limpio not in FORMATOS_VALIDOS:
        raise ValueError(
            f"output_format inválido: {formato!r}. Válidos: "
            f"{', '.join(FORMATOS_VALIDOS)} (y 'jpg' como alias de 'jpeg')."
        )
    return limpio


def marca_de_ejecucion(ahora: str | None = None) -> str:
    """Marca única por EJECUCIÓN, para nombrar los archivos.

    Existe porque el nombre `{prefijo}_{indice}` NO era único: dos corridas del
    mismo día con el mismo prefijo escribían en las mismas rutas, la segunda
    sobrescribía los archivos de la primera, y la tabla quedaba con dos filas
    apuntando a la misma ruta y a prompts distintos — el registro durable
    describía mal el artefacto.

    Es deliberadamente independiente del `run_id`: Databricks reintenta una
    tarea fallida re-ejecutando el notebook, y dos intentos comparten run_id,
    así que usarlo como marca volvería a colisionar. El reloj, no.
    """
    return ahora or time.strftime("%Y%m%d_%H%M%S")


def resolver_run_id(fuentes: list) -> str:
    """Primer valor usable de una lista de funciones; `desconocido` si no hay.

    Se prueban varias fuentes porque `currentRunId()` no existe en serverless:
    si solo se consultara esa, la columna `run_id` de la tabla quedaría en
    `desconocido` y las filas no se podrían ligar a la corrida que las produjo
    — justo lo que hace falta para auditar el gasto. Cada fuente se llama
    dentro de un `try`: que una no exista no debe impedir probar la siguiente.
    """
    for fuente in fuentes or []:
        try:
            valor = fuente()
        except Exception:
            continue
        texto = str(valor).strip() if valor is not None else ""
        if texto and texto.lower() not in ("none", "null", "desconocido"):
            return texto
    return "desconocido"


def nombre_archivo(prefijo: str, marca: str, indice: int, ext: str) -> str:
    """Nombre de archivo único por corrida. `marca` viene de `marca_de_run`."""
    return f"{prefijo}_{marca}_{indice:02d}.{ext}"


class ClienteMuse:
    """Cliente mínimo: guarda la clave y expone `generar`. Nunca la imprime."""

    def __init__(self, clave: str):
        self._clave = clave

    def generar(self, prompt: str, aspect_ratio: str = "9:16", n: int = 1,
                output_format: str = "jpeg") -> list[dict]:
        return generar(self, prompt, aspect_ratio, n, output_format)


def crear_cliente(dbutils) -> ClienteMuse:
    """Crea el cliente con la clave `openrouter_api_key` del scope.

    Si el secreto no existe, lanza con un mensaje accionable en vez de devolver
    un cliente que falle después con un error opaco.
    """
    try:
        clave = dbutils.secrets.get(SCOPE, CLAVE_SECRETO)
    except Exception as exc:
        raise RuntimeError(
            f"No se pudo leer '{CLAVE_SECRETO}' del scope '{SCOPE}' "
            f"({type(exc).__name__}). Guarda la clave con: "
            f"databricks secrets put-secret {SCOPE} {CLAVE_SECRETO}"
        ) from exc

    if isinstance(clave, bytes):
        clave = clave.decode("utf-8")
    if not clave or not str(clave).strip():
        raise RuntimeError(f"El secreto '{CLAVE_SECRETO}' está vacío en '{SCOPE}'.")

    return ClienteMuse(str(clave).strip())


def _bytes_de_entrada(entrada: dict) -> bytes:
    """Resuelve una entrada de `data` a bytes, venga en base64 o en URL.

    La URL que devuelve OpenRouter es temporal (24 h), así que se descarga en
    el momento y no se propaga: lo que se guarda son los bytes.
    """
    if entrada.get("b64_json"):
        return base64.b64decode(entrada["b64_json"])
    if entrada.get("url"):
        respuesta = requests.get(entrada["url"], timeout=TIMEOUT)
        respuesta.raise_for_status()
        return respuesta.content
    raise RuntimeError(f"Entrada de imagen sin 'b64_json' ni 'url': {str(entrada)[:200]}")


def generar(cliente, prompt: str, aspect_ratio: str = "9:16", n: int = 1,
            output_format: str = "jpeg") -> list[dict]:
    """Pide `n` imágenes a Muse Image y devuelve las que llegaron de verdad.

    Devuelve una lista con una entrada por imagen **realmente generada**
    (`{"bytes": bytes, "costo_usd": float}`). El proveedor puede devolver menos
    de las pedidas, así que el llamador no debe asumir `n`.

    Lanza `ValueError` si el prompt viene vacío o el formato no es válido (no
    gasta una llamada) y `RuntimeError` en los fallos irrecuperables (401, 402,
    HTTP 4xx).
    """
    if cliente is None:
        raise RuntimeError("Cliente Muse no disponible (crear_cliente devolvió None)")
    if not (prompt or "").strip():
        raise ValueError("El prompt está vacío: no se gasta una llamada a la API.")
    output_format = _normalizar_formato(output_format)

    cuerpo = {
        "model": MODELO,
        "prompt": prompt,
        "aspect_ratio": aspect_ratio,
        "n": n,
        "output_format": output_format,
        "response_format": "b64_json",
    }
    cabeceras = {
        "Authorization": f"Bearer {cliente._clave}",
        "Content-Type": "application/json",
    }

    ultimo_error = None
    for intento in range(REINTENTOS):
        try:
            resp = requests.post(URL, headers=cabeceras, json=cuerpo, timeout=TIMEOUT)
        except Exception as exc:
            ultimo_error = f"error de red ({type(exc).__name__})"
            print(f"  muse: {ultimo_error}, intento {intento + 1}/{REINTENTOS}")
            time.sleep(ESPERA_BASE * (intento + 1))
            continue

        if resp.status_code == 429 or resp.status_code >= 500:
            ultimo_error = f"HTTP {resp.status_code}"
            print(f"  muse: {ultimo_error} (transitorio), intento {intento + 1}/{REINTENTOS}")
            time.sleep(ESPERA_BASE * (intento + 1))
            continue

        if resp.status_code == 401:
            raise RuntimeError(
                "OpenRouter rechazó la clave (HTTP 401): revisa "
                f"'{CLAVE_SECRETO}' en el scope '{SCOPE}'."
            )
        if resp.status_code == 402:
            raise RuntimeError(
                "OpenRouter respondió 402 (pago requerido): revisa el saldo "
                "de la cuenta antes de reintentar."
            )
        if resp.status_code >= 400:
            try:
                detalle = resp.json().get("error", {})
                detalle = detalle.get("message", "") if isinstance(detalle, dict) else str(detalle)
            except Exception:
                detalle = resp.text[:200]
            raise RuntimeError(
                f"OpenRouter devolvió HTTP {resp.status_code}: {str(detalle)[:200]}"
            )

        datos = resp.json()
        entradas = datos.get("data") or []
        if not entradas:
            raise RuntimeError(f"OpenRouter no devolvió imágenes: {str(datos)[:200]}")

        # El costo por imagen: si la respuesta lo reporta, se reparte entre las
        # imágenes que llegaron; si no, se usa el precio publicado.
        costo_total = None
        uso = datos.get("usage") or {}
        if isinstance(uso, dict) and uso.get("cost") is not None:
            costo_total = float(uso["cost"])
        costo_unitario = (costo_total / len(entradas)) if costo_total is not None else COSTO_POR_IMAGEN

        salida = []
        for entrada in entradas:
            salida.append({
                "bytes": _bytes_de_entrada(entrada),
                "costo_usd": costo_unitario,
            })
        return salida

    raise RuntimeError(f"OpenRouter falló tras {REINTENTOS} intentos: {ultimo_error}")
