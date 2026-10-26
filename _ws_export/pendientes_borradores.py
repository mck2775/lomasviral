# Databricks notebook source
# MAGIC %md
# MAGIC # Pendientes: videos generados que aún no llegaron al inbox
# MAGIC
# MAGIC Publica en `taskValues` la lista de videos que existen en el volumen pero que
# MAGIC nunca entraron a TikTok (o que se saltaron porque el inbox estaba lleno).
# MAGIC
# MAGIC La verdad está en `gold.guiones_usados` (todo lo generado) menos
# MAGIC `bronze.tiktok_uploads` (todo lo que sí se envió). Se recalcula desde cero en
# MAGIC cada corrida en vez de llevar un contador: así un reintento nunca duplica un
# MAGIC video ni se pierde uno que falló a medias.

# COMMAND ----------

import os

dbutils.widgets.text("max_pendientes", "3", "Tope de videos a re-subir por corrida (0 = todos)")

GENERADOS = "tiktok.gold.guiones_usados"
SUBIDOS = "tiktok.bronze.tiktok_uploads"
VIDEOS_DIR = "/Volumes/tiktok/default/videos"

try:
    MAX_PENDIENTES = max(0, int(dbutils.widgets.get("max_pendientes") or 0))
except ValueError:
    MAX_PENDIENTES = 3
    print("max_pendientes invalido; se usa 3.")

# COMMAND ----------

pendientes = spark.sql(
    f"""
    SELECT g.video_name, CAST(g.video_fuente_id AS STRING) AS video_fuente_id
    FROM {GENERADOS} g
    LEFT JOIN (
        SELECT DISTINCT video_name
        FROM {SUBIDOS}
        WHERE status IN ('SEND_TO_USER_INBOX', 'PUBLISH_COMPLETE')
    ) s ON s.video_name = g.video_name
    WHERE s.video_name IS NULL
    ORDER BY g.generado_en
    """
).collect()

# Solo los que siguen existiendo en disco: un video borrado a mano no puede
# subirse, y encolarlo haría fallar la iteración del for_each.
existentes = []
for fila in pendientes:
    nombre = fila["video_name"]
    if os.path.isfile(f"{VIDEOS_DIR}/{nombre}"):
        existentes.append({"video_name": nombre})
    else:
        print(f"AVISO: {nombre} ya no está en el volumen; se ignora.")

# El inbox de TikTok tiene un cupo de borradores. Re-subir todo de golpe lo vuelve
# a llenar y deja el resto en SKIPPED_INBOX_FULL, así que se recorta por corrida.
total = len(existentes)
if MAX_PENDIENTES and total > MAX_PENDIENTES:
    print(f"AVISO: {total} pendientes; se suben solo {MAX_PENDIENTES} en esta corrida.")
    existentes = existentes[:MAX_PENDIENTES]

print(f"Pendientes de subir: {len(existentes)} de {total} totales")
for p in existentes:
    print("  -", p["video_name"])

# Solo reporte: no se re-sube desde aqui. El tope existe para avisar de cuantos
# caben por corrida si el operador decide drenarlos a mano.
dbutils.jobs.taskValues.set(key="videos", value=existentes)
dbutils.jobs.taskValues.set(key="pendientes", value=len(existentes))
dbutils.jobs.taskValues.set(key="pendientes_totales", value=total)

# COMMAND ----------

dbutils.notebook.exit(str(len(existentes)))
