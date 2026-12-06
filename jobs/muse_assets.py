# Databricks notebook source
# MAGIC %md
# MAGIC # Muse Image — assets a demanda
# MAGIC
# MAGIC Genera imágenes con `meta/muse-image` (OpenRouter, $0.01 por imagen) y las
# MAGIC deja en el volumen, con una fila por imagen en `tiktok.gold.muse_assets`.
# MAGIC
# MAGIC Es una herramienta **a demanda**, no parte del job diario: sirve para
# MAGIC probar si el estilo de Muse convive con el vector plano del canal y, si
# MAGIC convence, para producir assets. No toca `tiktok_produccion_diaria`.
# MAGIC
# MAGIC Los prompts se pasan separados por `|`. El widget `max_imagenes` es un
# MAGIC tope duro: si `prompts × n` lo supera, el notebook sale sin llamar a la
# MAGIC API (nunca se gasta a ciegas).
# MAGIC
# MAGIC ⚠️ **Mira la tabla, no el estado del run.** Si la API rechaza todos los
# MAGIC prompts, el run sale en VERDE a propósito: lanzar una excepción haría que
# MAGIC Databricks reintentara la tarea, re-ejecutara el notebook y **volviera a
# MAGIC cobrar** las imágenes (verificado: la tarea se reintenta y `max_retries: 0`
# MAGIC no lo evita). La señal fiable son las filas con `estado='error'`.

# COMMAND ----------

import json
import sys
from datetime import date
from pathlib import Path

dbutils.widgets.text("prompts", "", "Prompts separados por |")
dbutils.widgets.text("aspect_ratio", "9:16", "Aspect ratio")
dbutils.widgets.text("n", "1", "Imágenes por prompt")
dbutils.widgets.text("output_format", "jpeg", "Formato (jpeg/png/webp)")
dbutils.widgets.text("prefijo", "sonda", "Prefijo del archivo")
dbutils.widgets.text("max_imagenes", "8", "Tope duro de imágenes por corrida")

LIB = "/Volumes/tiktok/default/videos/lib"
ASSETS_DIR = "/Volumes/tiktok/default/videos/assets_muse"
TABLA = "tiktok.gold.muse_assets"

sys.path.insert(0, LIB)
# El volumen usa layout PLANO: el módulo está en `lib/scripts/muse_imagen.py`,
# no en `lib/scripts/util/`. Importarlo como `scripts.util.muse_imagen` falla
# desplegado con `ModuleNotFoundError: No module named 'scripts.util'`.
from scripts import muse_imagen  # noqa: E402

print("Librería importada desde", LIB)

# COMMAND ----------

prompts = [p.strip() for p in dbutils.widgets.get("prompts").split("|")]
prompts = [p for p in prompts if p]  # se descartan los vacíos
aspect_ratio = dbutils.widgets.get("aspect_ratio").strip() or "9:16"
n = int(dbutils.widgets.get("n").strip() or "1")
output_format = dbutils.widgets.get("output_format").strip() or "jpeg"
prefijo = dbutils.widgets.get("prefijo").strip() or "sonda"
max_imagenes = int(dbutils.widgets.get("max_imagenes").strip() or "8")

if not prompts:
    raise ValueError("El widget 'prompts' está vacío: no hay nada que generar.")

pedidas = len(prompts) * n
if pedidas > max_imagenes:
    print(f"⚠️  Se pidieron {pedidas} imágenes y el tope es {max_imagenes}. "
          "No se llama a la API. Sube 'max_imagenes' si de verdad las quieres.")
    dbutils.notebook.exit("tope_excedido")

print(f"Se generarán hasta {pedidas} imágenes en {aspect_ratio} ({output_format}).")
print(f"Costo estimado: ${pedidas * muse_imagen.COSTO_POR_IMAGEN:.2f}")

# COMMAND ----------

cliente = muse_imagen.crear_cliente(dbutils)

hoy = date.today().isoformat()
destino = Path(ASSETS_DIR) / hoy
destino.mkdir(parents=True, exist_ok=True)

# El run_id sirve para AUDITAR el gasto (columna de la tabla).
#
# HONESTIDAD SOBRE ESTE CAMPO: en el serverless de este workspace el notebook
# NO puede ver su propio run id. Se probaron, todas sin éxito (2026-12-06):
#   - currentRunId().get() / .toString()      -> no existe el método
#   - el JSON del contexto (jobRunId/runId)  -> no trae la clave
#   - spark.conf spark.databricks.job.runId, jobId,
#     clusterUsageTags.jobId / jobRunId      -> no están definidas
#   - DATABRICKS_JOB_RUN_ID / DATABRICKS_RUN_ID  -> no existen
# La columna queda en "desconocido" y NO es un fallo del notebook.
#
# Lo que sí da trazabilidad es la MARCA: va en el nombre del archivo
# (`<prefijo>_<AAAAMMDD_HHMMSS>_NN.ext`), es única por ejecución y está en la
# columna `ruta`. Para ligar una fila a una ejecución, usar la ruta.
run_id = muse_imagen.resolver_run_id([
    lambda: json.loads(
        dbutils.notebook.entry_point.getDbutils().notebook().getContext().toJson()
    ).get("jobRunId"),
    lambda: dbutils.notebook.entry_point.getDbutils().notebook().getContext().currentRunId().get(),
    lambda: spark.conf.get("spark.databricks.job.runId"),
])

# La marca nombra los archivos y es independiente del run_id: dos intentos de la
# misma corrida (Databricks reintenta) comparten run_id y colisionarían.
marca = muse_imagen.marca_de_ejecucion()

filas = []
generadas = 0
costo_total = 0.0

for prompt in prompts:
    try:
        imagenes = muse_imagen.generar(cliente, prompt, aspect_ratio, n, output_format)
    except Exception as exc:
        # Un prompt bloqueado (p. ej. content_policy_violation) no tumba el lote,
        # pero SÍ se registra: en este workspace los logs no se materializan, y un
        # fallo tragado es invisible (la trampa de `subir_cola`).
        error = f"{type(exc).__name__}: {exc}"
        print(f"  ✗ falló «{prompt[:60]}»: {error}")
        filas.append({
            "fecha": hoy, "prompt": prompt, "aspect_ratio": aspect_ratio,
            "ruta": "", "bytes": 0, "costo_usd": 0.0,
            "modelo": muse_imagen.MODELO, "run_id": run_id,
            "estado": "error", "error": error[:1000],
        })
        continue

    for i, imagen in enumerate(imagenes):
        # La marca (el run_id) va en el nombre para que dos corridas del mismo
        # día con el mismo prefijo NO se sobrescriban: sin ella, la segunda
        # pisaba los archivos de la primera y la tabla quedaba con dos filas
        # apuntando a la misma ruta y a prompts distintos.
        nombre = muse_imagen.nombre_archivo(prefijo, marca, generadas + i, output_format)
        ruta = destino / nombre
        ruta.write_bytes(imagen["bytes"])
        filas.append({
            "fecha": hoy, "prompt": prompt, "aspect_ratio": aspect_ratio,
            "ruta": str(ruta), "bytes": len(imagen["bytes"]),
            "costo_usd": float(imagen["costo_usd"]),
            "modelo": muse_imagen.MODELO, "run_id": run_id,
            "estado": "ok", "error": "",
        })
        costo_total += float(imagen["costo_usd"])
    generadas += len(imagenes)

print(f"✓ {generadas} imágenes en {destino}")

# COMMAND ----------

if filas:
    df = spark.createDataFrame(filas)
    df.write.mode("append").saveAsTable(TABLA)
    print(f"✓ {len(filas)} filas en {TABLA} ({generadas} imágenes)")
else:
    print("Sin filas que registrar.")

print(f"Resumen: {pedidas} pedidas, {generadas} generadas, costo ${costo_total:.2f}")

# COMMAND ----------

# NO se lanza excepción cuando no se generó nada, a propósito.
#
# Se probó a lanzarla para que el run quedara en rojo, y es peor: Databricks
# REINTENTA la tarea fallida (verificado: intentos 0 y 1, y `max_retries: 0` en
# la tarea NO lo evita), así que el notebook se ejecuta entero otra vez,
# regenera las imágenes y las VUELVE A COBRAR. Un estado de run engañoso es
# menos grave que gastar dos veces.
#
# La señal fiable NO es el estado del run: son las filas de la tabla. Si hay
# filas con estado='error', mira la columna `error`. Misma lección que
# `subir_cola`, que reportaba SUCCESS mientras TikTok rechazaba todo.
if pedidas > 0 and generadas == 0:
    print(f"⚠️  Se pidieron {pedidas} imágenes y no se generó NINGUNA. "
          f"El run sale en verde a propósito (un fallo se reintentaría y volvería a cobrar). "
          f"Motivos en {TABLA}, columnas estado/error.")
