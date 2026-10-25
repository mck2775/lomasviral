"""Mensajes de Slack: tarjeta de confirmacion y textos de respuesta.

Solo presentacion: no ordena ni clasifica nada. Quien llama entrega los datos
ya preparados.
"""

MAX_LISTA = 15


def _seccion(texto: str) -> dict:
    return {"type": "section", "text": {"type": "mrkdwn", "text": texto}}


def _lista(items: list[str]) -> str:
    texto = "\n".join(items[:MAX_LISTA])
    if len(items) > MAX_LISTA:
        texto += f"\n… y {len(items) - MAX_LISTA} más"
    return texto


def _valor(v) -> str:
    if isinstance(v, (list, tuple)):
        return ", ".join(str(x) for x in v)
    return str(v)


def tarjeta_confirmacion(accion: str, parametros: dict, predeterminados: dict,
                         valor_boton: str) -> list[dict]:
    bloques = [_seccion(f"*¿Confirmas esta acción?* `{accion}`")]

    entendido = []
    if parametros.get("cantidad") is not None:
        entendido.append(f"• Cantidad: {parametros['cantidad']}")
    if parametros.get("canales") is not None:
        entendido.append(f"• Canales: {_valor(parametros['canales'])}")
    if entendido:
        bloques.append(_seccion("*Lo que entendí*\n" + "\n".join(entendido)))

    filtros = []
    if parametros.get("hashtags") is not None:
        filtros.append(f"• Hashtags: {_valor(parametros['hashtags'])}")
    if parametros.get("min_likes") is not None:
        filtros.append(f"• Mínimo de likes: {parametros['min_likes']}")
    if filtros:
        bloques.append(_seccion("*Búsqueda*\n" + "\n".join(filtros)))

    # Lo no mencionado (None) y lo que solo existe en el job se toma del job.
    claves = [k for k, v in parametros.items() if v is None]
    claves += [k for k in predeterminados if k not in parametros]
    por_defecto = []
    for k in claves:
        if k in predeterminados:
            por_defecto.append(f"• {k}: {_valor(predeterminados[k])} (por defecto)")
        else:
            por_defecto.append(f"• {k}: valor por defecto del job")
    if por_defecto:
        bloques.append(_seccion("*No mencionado, se usa lo del job*\n"
                                + "\n".join(por_defecto)))

    bloques.append({
        "type": "actions",
        "elements": [
            {"type": "button", "action_id": "ejecutar", "style": "primary",
             "text": {"type": "plain_text", "text": "Ejecutar"},
             "value": valor_boton},
            {"type": "button", "action_id": "cancelar",
             "text": {"type": "plain_text", "text": "Cancelar"},
             "value": ""},
        ],
    })
    return bloques


def texto_resultado(run: dict) -> str:
    lineas = [f"Run {run['run_id']}: {run['estado']}"]
    fallidas = run.get("tareas_fallidas")
    if fallidas:
        lineas.append("Tareas fallidas: " + ", ".join(fallidas))
    lineas.append(run["run_page_url"])
    return "\n".join(lineas)


def texto_estado_videos(clasificacion: dict, por_canal: dict) -> str:
    en_inbox = clasificacion.get("en_inbox", [])
    pendientes = clasificacion.get("pendientes", [])
    partes = []

    if en_inbox:
        partes.append("*En el inbox*\n" + _lista(en_inbox))
    if pendientes:
        partes.append("*Pendientes*\n" + _lista(
            [f"{p['video_name']}: {p['motivo']}" for p in pendientes]))

    for canal, filas in por_canal.items():
        if not filas:
            partes.append(f"*{canal}*\nsin registro")
        else:
            partes.append(f"*{canal}*\n" + _lista(
                [f"{f['video_name']} - {f['estado']} - {f['url']}" for f in filas]))

    if not partes:
        return "No hay videos en el inbox, ni pendientes, ni registros por canal."
    return "\n\n".join(partes)
