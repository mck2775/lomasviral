"""Lectura de secretos del bot desde el scope de Databricks ``tiktok_pipeline``.

Los valores nunca se imprimen ni se registran.
"""

import base64

SCOPE = "tiktok_pipeline"
CLAVES = ("slack_signing_secret", "slack_bot_token", "openrouter_api_key")


def secreto(cliente, clave) -> str:
    """Lee una sola clave del scope (decodificada)."""
    crudo = cliente.secrets.get_secret(scope=SCOPE, key=clave).value
    return base64.b64decode(crudo).decode("utf-8")


def secretos(cliente=None) -> dict:
    """Devuelve ``{nombre: valor}`` leyendo cada clave del scope."""
    if cliente is None:
        from databricks.sdk import WorkspaceClient
        cliente = WorkspaceClient()
    salida = {}
    for clave in CLAVES:
        crudo = cliente.secrets.get_secret(scope=SCOPE, key=clave).value
        salida[clave] = base64.b64decode(crudo).decode("utf-8")
    return salida
