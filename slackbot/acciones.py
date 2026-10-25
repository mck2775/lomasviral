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

JOB_LOTES = 638404369584915

# Tarea del job que publica en cada canal. TikTok no aparece: su publicacion
# va dentro de subir_borradores y no se desactiva por canal.
TAREAS_CANAL = {"youtube": "publicar_youtube", "facebook": "publicar_facebook"}

# Parametro validado -> nombre del parametro en el job. Solo se sobrescribe
# lo que no es None.
_PARAMETROS_JOB = ("cantidad", "hashtags", "min_likes", "top_n", "usar_apify")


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
    eliminadas = {tarea for canal, tarea in TAREAS_CANAL.items() if canal not in canales}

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
    espera = cliente.jobs.run_now(job_id=JOB_LOTES, job_parameters=payload["job_parameters"])
    run_id = int(espera.run_id)
    run_page_url = cliente.jobs.get_run(run_id=run_id).run_page_url
    return {"run_id": run_id, "run_page_url": run_page_url}
