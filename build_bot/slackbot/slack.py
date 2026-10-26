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


def _tiene_valor(v) -> bool:
    if v is None:
        return False
    if isinstance(v, (str, list, tuple, dict, set)):
        return len(v) > 0
    return True


def _valor(v) -> str:
    if isinstance(v, (list, tuple)):
        return ", ".join(str(x) for x in v)
    return str(v)


_ETIQUETAS = {"cantidad": "Cantidad", "canales": "Canales",
              "hashtags": "Hashtags", "min_likes": "Mínimo de likes"}


def tarjeta_confirmacion(accion: str, parametros: dict, predeterminados: dict,
                         valor_boton: str) -> list[dict]:
    bloques = [_seccion(f"*¿Confirmas esta acción?* `{accion}`")]

    def lineas(claves):
        return [f"• {_ETIQUETAS.get(k, k)}: {_valor(parametros[k])}"
                for k in claves if _tiene_valor(parametros.get(k))]

    desconocidas = [k for k in parametros if k not in _ETIQUETAS]
    for titulo, claves in (("Lo que entendí", ("cantidad", "canales")),
                           ("Búsqueda", ("hashtags", "min_likes")),
                           ("Otros parámetros", desconocidas)):
        ls = lineas(claves)
        if ls:
            bloques.append(_seccion(f"*{titulo}*\n" + "\n".join(ls)))

    # Lo no mencionado (sin valor) y lo que solo existe en el job se toma del job.
    claves = [k for k, v in parametros.items() if not _tiene_valor(v)]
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
            {"type": "button", "action_id": "ejecutar",
             "text": {"type": "plain_text", "text": "Ejecutar"},
             "value": valor_boton},
            {"type": "button", "action_id": "cancelar",
             "text": {"type": "plain_text", "text": "Cancelar"},
             "value": valor_boton},
        ],
    })
    return bloques


def texto_resultado(run: dict) -> str:
    lineas = [f"Run {run.get('run_id')}: {run.get('estado')}"]
    fallidas = run.get("tareas_fallidas")
    if fallidas:
        lineas.append("Tareas fallidas: " + ", ".join(fallidas))
    if run.get("run_page_url"):
        lineas.append(run["run_page_url"])
    return "\n".join(lineas)


def _pendiente(p: dict) -> str:
    nombre = p.get("video_name") or "(sin nombre)"
    return f"{nombre}: {p['motivo']}" if p.get("motivo") else nombre


def _fila(f: dict) -> str:
    trozos = [f.get("video_name") or "(sin nombre)", f.get("estado"), f.get("url")]
    return " - ".join(str(t) for t in trozos if t)


def texto_estado_videos(clasificacion: dict, por_canal: dict) -> str:
    en_inbox = clasificacion.get("en_inbox", [])
    pendientes = clasificacion.get("pendientes", [])
    partes = []

    if en_inbox:
        partes.append("*En el inbox*\n" + _lista(en_inbox))
    if pendientes:
        partes.append("*Pendientes*\n" + _lista([_pendiente(p) for p in pendientes]))

    for canal, filas in por_canal.items():
        if not filas:
            partes.append(f"*{canal}*\nsin registro")
        else:
            partes.append(f"*{canal}*\n" + _lista([_fila(f) for f in filas]))

    if not partes:
        return "No hay videos en el inbox, ni pendientes, ni registros por canal."
    return "\n\n".join(partes)
