"""Verificacion de la firma de las peticiones entrantes de Slack.

Slack firma cada peticion con HMAC-SHA256 sobre la base
``v0:<timestamp>:<cuerpo crudo>`` usando el signing secret de la app.
"""

import hashlib
import hmac
import time

VENTANA_SEGUNDOS = 300


def firma_valida(
    secret: str,
    timestamp: str,
    cuerpo: bytes,
    firma: str,
    ahora: float | None = None,
) -> bool:
    """Devuelve True solo si la firma cuadra y el timestamp esta en ventana.

    Cualquier entrada mal formada devuelve False; nunca lanza excepciones
    ni incluye el secreto en mensajes.
    """
    if ahora is None:
        ahora = time.time()
    try:
        ts = int(timestamp)
        if abs(ahora - ts) > VENTANA_SEGUNDOS:
            return False
        base = f"v0:{timestamp}:".encode() + cuerpo
        esperada = "v0=" + hmac.new(secret.encode(), base, hashlib.sha256).hexdigest()
        return hmac.compare_digest(esperada.encode(), firma.encode())
    except ValueError:
        return False
