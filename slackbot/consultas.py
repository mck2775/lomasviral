"""Consultas SQL del bot contra las tablas del pipeline.

Devuelve los datos crudos que espera ``nucleo.texto_consulta``:
``{"generados": [...], "subidas": [...], "filas": [...]}``. No decide que
significa cada estado: eso vive en ``acciones.clasificar_tiktok`` y en
``slack.texto_estado_videos``.

``subidas`` sale ordenada por ``uploaded_at`` DESC a proposito: cuando un video
tiene varios intentos, ``clasificar_tiktok`` usa el motivo de la primera fila.

Ninguna consulta imprime ni devuelve secretos: solo nombres de video, estados
y URLs publicas.
"""

import logging
import os
import time

log = logging.getLogger("slackbot")

# Tope de filas por consulta. Un lote son decenas de videos; 500 deja margen
# sin arriesgar un resultado enorme que Slack no sabria pintar.
LIMITE = 500

# El warehouse se puede fijar por entorno; si no, se toma el primero visible.
VARIABLE_WAREHOUSE = "SQL_WAREHOUSE_ID"

_SQL_GENERADOS = (
    "SELECT video_name FROM tiktok.gold.guiones_usados {donde} "
    "ORDER BY generado_en DESC LIMIT " + str(LIMITE)
)

_SQL_SUBIDAS = (
    "SELECT video_name, status, fail_reason, uploaded_at "
    "FROM tiktok.bronze.tiktok_uploads ORDER BY uploaded_at DESC LIMIT " + str(LIMITE)
)

_SQL_FILAS = (
    "SELECT video_name, canal, estado, url, motivo_fallo, actualizado_en "
    "FROM tiktok.bronze.distribucion_video {donde} "
    "ORDER BY actualizado_en DESC LIMIT " + str(LIMITE)
)


def _filas(respuesta) -> list[dict]:
    """Convierte un resultado de ``execute_statement`` en dicts por columna."""
    manifest = getattr(respuesta, "manifest", None)
    esquema = getattr(manifest, "schema", None) if manifest else None
    columnas = getattr(esquema, "columns", None) if esquema else None
    if not columnas:
        return []
    nombres = [c.name for c in columnas]
    resultado = getattr(respuesta, "result", None)
    datos = getattr(resultado, "data_array", None) if resultado else None
    if not datos:
        return []
    # Un NULL de SQL llega como null en el JSON: se deja como None y son los
    # formateadores (`slack._valor`) quienes lo tratan.
    return [dict(zip(nombres, fila)) for fila in datos]


def _estado(respuesta) -> str:
    estado = getattr(getattr(respuesta, "status", None), "state", None)
    return str(getattr(estado, "value", estado) or "")


# Estados de una sentencia que todavia puede terminar bien.
_EN_CURSO = ("PENDING", "RUNNING")
# Tope de espera total. El `wait_timeout` de execute_statement es de 30 s y un
# warehouse serverless en frio tarda mas en arrancar: sin esta espera, la
# primera consulta tras un rato parado fallaba siempre.
ESPERA_MAX_SQL = 120.0
SONDEO_SQL = 1.0


def ejecutar(cliente, sql: str, parametros: list[dict], warehouse_id: str,
             esperar=time.sleep, reloj=time.monotonic,
             espera_max: float = ESPERA_MAX_SQL) -> list[dict]:
    """Ejecuta una consulta y devuelve sus filas como dicts.

    Si la sentencia queda en ``PENDING``/``RUNNING`` al agotarse el
    ``wait_timeout``, se sondea hasta ``espera_max`` segundos. Lanza
    ``RuntimeError`` si no llega a SUCCEEDED. El mensaje lleva el estado,
    nunca los valores de los parametros.
    """
    respuesta = cliente.statement_execution.execute_statement(
        warehouse_id=warehouse_id,
        statement=sql,
        parameters=parametros,
        wait_timeout="30s",
    )
    limite = reloj() + espera_max
    while _estado(respuesta) in _EN_CURSO and reloj() < limite:
        esperar(SONDEO_SQL)
        respuesta = cliente.statement_execution.get_statement(respuesta.statement_id)
    estado = _estado(respuesta)
    if estado != "SUCCEEDED":
        raise RuntimeError(f"sql: {estado or 'sin estado'}")
    return _filas(respuesta)


def id_warehouse(cliente) -> str:
    """Warehouse de ``SQL_WAREHOUSE_ID`` o, si no esta, el primero visible.

    Lanza ``RuntimeError`` si no hay ninguno: sin warehouse no hay consulta
    posible, y el mensaje lo dice sin inventarse un id.
    """
    fijado = os.environ.get(VARIABLE_WAREHOUSE)
    if fijado:
        return fijado
    try:
        primero = next(iter(cliente.warehouses.list()), None)
    except Exception as e:
        # Con el warehouse fijado por entorno este listado no se toca; sin el,
        # un PermissionDenied aqui significa que el SP no ve ningun warehouse.
        raise RuntimeError(f"no se pudo listar warehouses: {type(e).__name__}") from None
    if primero is None or not getattr(primero, "id", None):
        raise RuntimeError("no hay SQL warehouse visible para el bot")
    return primero.id


def _donde(desde, canal, columna_fecha: str, con_canal: bool) -> tuple[str, list[dict]]:
    """Arma el WHERE y sus parametros. Nunca interpola valores en el SQL.

    ``con_canal`` distingue las tablas que tienen columna ``canal``
    (``distribucion_video``) de las que no (``guiones_usados``): filtrar por una
    columna inexistente haria fallar la consulta entera.
    """
    from databricks.sdk.service.sql import StatementParameterListItem

    # El SDK exige objetos, no dicts: llama `p.as_dict()` en execute_statement.
    condiciones, parametros = [], []
    if desde:
        condiciones.append(f"{columna_fecha} >= :desde")
        parametros.append(StatementParameterListItem(
            name="desde", value=desde, type="DATE"))
    if canal and con_canal:
        condiciones.append("canal = :canal")
        parametros.append(StatementParameterListItem(
            name="canal", value=canal, type="STRING"))
    return ("WHERE " + " AND ".join(condiciones)) if condiciones else "", parametros


def consultar_datos(cliente, accion: str, parametros: dict,
                    warehouse_id: str | None = None) -> dict:
    """Devuelve ``{generados, subidas, filas}`` para una accion de consulta.

    ``listar_pendientes`` solo necesita las dos primeras listas;
    ``estado_videos`` anade ``filas`` (YouTube y Facebook). ``accion`` ya viene
    validada por ``interpretar.validar``.
    """
    parametros = parametros or {}
    wh = warehouse_id or id_warehouse(cliente)

    donde, params = "", []
    if accion == "estado_videos":
        donde, params = _donde(parametros.get("desde"), None, "generado_en", False)
    elif accion != "listar_pendientes":
        raise ValueError(f"consulta no soportada: {accion!r}")

    generados = ejecutar(cliente, _SQL_GENERADOS.format(donde=donde), params, wh)
    subidas = ejecutar(cliente, _SQL_SUBIDAS, [], wh)
    if accion == "listar_pendientes":
        return {"generados": generados, "subidas": subidas, "filas": []}

    donde_filas, params_filas = _donde(parametros.get("desde"),
                                       parametros.get("canal"),
                                       "actualizado_en", True)
    filas = ejecutar(cliente, _SQL_FILAS.format(donde=donde_filas),
                     params_filas, wh)
    return {"generados": generados, "subidas": subidas, "filas": filas}
