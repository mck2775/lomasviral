"""Cableado de produccion del Nucleo, compartido por los dos transportes
(``slackbot.app`` HTTP y ``slackbot.socket_mode``)."""

import functools

from slackbot import consultas
from slackbot import interpretar as interp
from slackbot.nucleo import enviar_slack, llamar_llm_openrouter


def construir_deps(cliente, sec, modelo) -> dict:
    """Devuelve las ``deps`` del Nucleo (ver el contrato en ``app.main``)."""
    from slackbot.acciones import JOB_LOTES, lanzar

    def llm(texto, esquema):
        return llamar_llm_openrouter(sec["openrouter_api_key"], modelo, texto, esquema)

    def responder(canal, texto, bloques=None):
        enviar_slack(sec["slack_bot_token"], canal, texto, bloques)

    def consultar(accion, parametros):
        if accion != "consultar_estado":
            # listar_pendientes y estado_videos leen las tablas del pipeline.
            # Devuelven datos crudos; quien los interpreta es texto_consulta.
            return consultas.consultar_datos(cliente, accion, parametros)
        run_id = parametros.get("run_id")
        if run_id is None:
            # list_runs pagina: solo se toma el primero, sin materializar.
            ultima = next(iter(cliente.jobs.list_runs(job_id=JOB_LOTES, limit=1)), None)
            if ultima is None:
                return {"run_id": None, "estado": "sin corridas"}
            run_id = ultima.run_id
        run = cliente.jobs.get_run(run_id=int(run_id))
        estado = run.state.result_state or run.state.life_cycle_state
        fallidas = [t.task_key for t in (run.tasks or [])
                    if t.state and t.state.result_state
                    and str(t.state.result_state.value) == "FAILED"]
        return {"run_id": run.run_id, "estado": getattr(estado, "value", estado),
                "tareas_fallidas": fallidas, "run_page_url": run.run_page_url}

    return {
        "interpretar": lambda texto: interp.interpretar(texto, llm),
        "lanzar": functools.partial(lanzar, cliente),
        "leer_job": lambda: cliente.jobs.get(job_id=JOB_LOTES).as_dict(),
        "consultar": consultar,
        "responder": responder,
    }
