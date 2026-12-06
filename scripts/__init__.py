"""Paquete `scripts`.

Tras la reorganización (commit 38ad83b) los módulos pasaron a `scripts/util/`,
pero muchos siguen importándose entre sí como `from scripts import common`,
`from scripts import transcribe`, etc. — la ruta vieja. Eso rompía 10 archivos
de test y también los imports internos (`escenarios` → `jesucitos` → `common`).

En vez de reescribir esos imports en una veintena de archivos, se añade
`scripts/util` al `__path__` del paquete: así `from scripts import X` vuelve a
resolver a `scripts/util/X.py`, sin mover nada y sin romper a quien ya usa la
ruta nueva `from scripts.util import X`.

Este archivo es solo para el repo. NO se copia al volumen de Databricks
(`/Volumes/tiktok/default/videos/lib/scripts/`), donde el layout es plano y los
notebooks importan `from scripts import X` directamente.
"""

import os

_UTIL = os.path.join(os.path.dirname(os.path.abspath(__file__)), "util")
if os.path.isdir(_UTIL) and _UTIL not in __path__:
    __path__.append(_UTIL)
