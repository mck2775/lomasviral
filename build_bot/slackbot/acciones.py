"""Construccion y lanzamiento del job de lotes a partir de una orden validada.

No crea, modifica ni borra jobs: solo lanza uno existente (``JOB_LOTES``)
con ``run_now``. Del job se toman los parametros por defecto y las tareas;
sobre eso se sobrescriben solo los parametros que la orden menciono y se
quitan las tareas de los canales que no se pidieron.

``construir_lanzamiento`` confia en que ``parametros`` ya viene validado por
``interpretar.validar``: no lo revalida.
"""

import copy
from typing import Any

from slackbot.nombres import canonico

JOB_LOTES = 638404369584915

# Tarea del job que publica en cada canal. TikTok no tiene tarea propia de
# publicacion: su subida vive dentro de `subir_borradores`, que es la tarea
# que hay que sacar cuando no se pide TikTok. Dejarla siempre dentro gastaria
# cupo del inbox (5 por ventana de 24 h) en una red que nadie pidio.
TAREAS_CANAL = {
    "tiktok": "subir_borradores",
    "youtube": "publicar_youtube",
    "facebook": "publicar_facebook",
}

# Tareas que solo tienen sentido si corre la tarea de la que cuelgan. Si se
# quita `subir_borradores` y se deja `listar_pendientes`, esta compone una cola
# de subida que ya nadie consume.
TAREAS_DEPENDIENTES = {"subir_borradores": ("listar_pendientes",)}

# Parametro validado -> nombre del parametro en el job. Solo se sobrescribe
# lo que no es None.
_PARAMETROS_JOB = ("cantidad", "hashtags", "min_likes", "top_n", "usar_apify",
                   "max_pendientes")

# El inbox de TikTok admite 5 borradores pendientes por ventana de 24 h. El job
# trae `max_pendientes` = "0", que en `pendientes_borradores.py` significa
# "todos": heredarlo intentaria subir todo y quemaria la corrida en reintentos
# contra un 403. Por eso, si el lote incluye TikTok se fija al cupo, salvo que
# la orden pida otro valor de forma explicita.
CUPO_INBOX_TIKTOK = 5


def _valor_parametro(clave: str, valor: Any) -> str:
    """Convierte el valor validado al texto que espera el job."""
    if clave == "hashtags":
        return ",".join(valor)
    if clave == "usar_apify":
        # Los widgets del notebook comparan con "true" / "false" en minusculas.
        return "true" if valor else "false"
    return str(valor)


def construir_lanzamiento(parametros: dict, job: dict) -> dict:
    """Devuelve ``{"job_parameters", "tasks"}`` listo para ``run_now``.

    ``job`` es la definicion viva del job (``{"settings": {...}}``). Los
    parametros no mencionados (None) conservan el valor por defecto del job.
    Las tareas de canal no pedido se eliminan de la lista, y las dependencias
    que apuntaban a ellas se quitan de las tareas que quedan, para que el job
    no falle al lanzarse con una dependencia colgando. No muta ``job``.
    """
    ajustes = job["settings"]

    job_parameters = {
        p["name"]: "" if p.get("default") is None else str(p["default"])
        for p in ajustes.get("parameters", [])
    }
    for clave in _PARAMETROS_JOB:
        valor = parametros.get(clave)
        if valor is not None:
            job_parameters[clave] = _valor_parametro(clave, valor)

    canales = parametros["canales"]
    if "tiktok" in canales and parametros.get("max_pendientes") is None:
        job_parameters["max_pendientes"] = str(CUPO_INBOX_TIKTOK)
    eliminadas = {tarea for canal, tarea in TAREAS_CANAL.items() if canal not in canales}
    # Lo que cuelga de una tarea eliminada se va con ella: dejarlo compondria
    # una cola que ya nadie consume.
    for tarea in list(eliminadas):
        eliminadas.update(TAREAS_DEPENDIENTES.get(tarea, ()))

    tasks: list[dict] = []
    for tarea in copy.deepcopy(ajustes["tasks"]):
        if tarea["task_key"] in eliminadas:
            continue
        if "depends_on" in tarea:
            restantes = [d for d in tarea["depends_on"] if d["task_key"] not in eliminadas]
            if restantes:
                tarea["depends_on"] = restantes
            else:
                del tarea["depends_on"]
        tasks.append(tarea)

    return {"job_parameters": job_parameters, "tasks": tasks}


def lanzar(cliente, parametros: dict) -> dict:
    """Lanza una corrida del job de lotes y devuelve su identificador y enlace.

    Devuelve ``{"run_id": int, "run_page_url": str}``.

    Dos argumentos a proposito. La tarea 7 no inyecta esta funcion directamente
    en ``crear_app``, que espera una de un solo argumento: la construye alli con
    ``functools.partial(lanzar, cliente)``. No anadir aqui una variante de un
    argumento; la separacion vive en ``crear_app``.
    """
    job = cliente.jobs.get(job_id=JOB_LOTES).as_dict()
    payload = construir_lanzamiento(parametros, job)
    espera = cliente.jobs.run_now(
        job_id=JOB_LOTES,
        job_parameters=payload["job_parameters"],
        # `only` es lo unico que hace efectivo el filtro de canales: las
        # tareas van en la definicion del job, no en `job_parameters`. Sin
        # esto la orden «solo TikTok» publicaria tambien en YouTube y Facebook.
        only=[t["task_key"] for t in payload["tasks"]],
    )
    run_id = int(espera.run_id)
    try:
        run_page_url = cliente.jobs.get_run(run_id=run_id).run_page_url
    except Exception:
        # La corrida ya esta lanzada: si esto falla, devolver un error haria
        # que el usuario reintentara y lanzaria una segunda corrida. Se pierde
        # el enlace, no la corrida.
        run_page_url = None
    return {"run_id": run_id, "run_page_url": run_page_url}


# Estados de `tiktok.bronze.tiktok_uploads` que cuentan como subido: llego al
# inbox (SEND_TO_USER_INBOX) o se publico de verdad (PUBLISH_COMPLETE).
# SKIPPED_INBOX_FULL no se intento por cupo y no cuenta.
ESTADOS_OK = frozenset({"SEND_TO_USER_INBOX", "PUBLISH_COMPLETE"})


def clasificar_tiktok(generados: list[dict], subidas: list[dict]) -> dict:
    """Cruza lo generado con lo que llego a TikTok.

    Devuelve ``{"en_inbox": [str], "pendientes": [{"video_name", "motivo"}]}``.
    Los nombres se comparan con ``canonico`` en ambos lados, para que
    ``x_v2.mp4`` y ``x.mp4`` sean el mismo video.

    Si un video tiene varias filas en ``subidas`` y alguna esta en
    ``ESTADOS_OK``, cuenta como subido aunque otras filas sean fallos (p. ej.
    un SKIPPED de ayer y un PUBLISH_COMPLETE de hoy). Si ninguna esta en
    ``ESTADOS_OK``, el motivo sale de la primera fila en orden de entrada; por
    eso el llamador debe ordenar ``subidas`` por fecha descendente, o el
    motivo mostrado puede ser el de un intento viejo.
    """
    por_nombre: dict[str, list[dict]] = {}
    for fila in subidas:
        por_nombre.setdefault(canonico(fila.get("video_name")), []).append(fila)

    en_inbox: list[str] = []
    pendientes: list[dict] = []
    for generado in generados:
        nombre = canonico(generado.get("video_name"))
        filas = por_nombre.get(nombre, [])
        if any(f.get("status") in ESTADOS_OK for f in filas):
            en_inbox.append(nombre)
            continue
        if not filas:
            motivo = "sin registro"
        else:
            primera = filas[0]
            motivo = primera.get("fail_reason") or primera.get("status") or "desconocido"
        pendientes.append({"video_name": nombre, "motivo": motivo})

    return {"en_inbox": en_inbox, "pendientes": pendientes}


def agrupar_por_canal(filas: list[dict]) -> dict[str, list[dict]]:
    """Agrupa las filas por su campo ``canal``, preservando el orden de entrada.

    Solo aparecen los canales presentes en ``filas``; no se inventan canales
    vacios (en particular TikTok, que no tiene filas en ``distribucion_video``).
    """
    grupos: dict[str, list[dict]] = {}
    for fila in filas:
        grupos.setdefault(fila["canal"], []).append(fila)
    return grupos
