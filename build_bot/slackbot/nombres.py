"""Normalizacion de nombres de video para comparar lo generado con lo subido.

El render puede llamar ``x_v2.mp4`` a un video que luego se registra como
``x.mp4``. Quitar el sufijo ``_v2`` de la base permite que ambos nombres
coincidan.

La misma regla vive duplicada en ``pendientes_borradores.py``: ese notebook
se despliega suelto en el workspace de Databricks y no puede importar de
este paquete. Si cambia una, cambiar la otra.
"""

import os

SUFIJO_VERSION = "_v2"


def canonico(nombre: str | None) -> str:
    """Devuelve el nombre sin el sufijo de version de la base.

    ``"x_v2.mp4"`` -> ``"x.mp4"``. Un nombre sin sufijo se devuelve igual.
    Solo se mira el sufijo de la base, no al principio del nombre, asi que
    ``"v2_x.mp4"`` no cambia. ``None`` se trata como cadena vacia.
    """
    if not nombre:
        return ""
    base, ext = os.path.splitext(nombre)
    if base.endswith(SUFIJO_VERSION):
        return base[: -len(SUFIJO_VERSION)] + ext
    return nombre
