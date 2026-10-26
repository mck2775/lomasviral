# Databricks notebook source
# MAGIC %md
# MAGIC # Publicar los videos que quedaron privados
# MAGIC
# MAGIC Hasta el 2026-10-25 el job pasaba `privacy: "private"` literal a
# MAGIC `publicar_youtube`, así que **todos** los videos se subieron privados. El
# MAGIC job ya está corregido (`youtube_privacy`), pero `publicar_youtube` se salta
# MAGIC lo que ya está `PUBLICADO_PRIVADO`: el parámetro nuevo solo alcanza a los
# MAGIC videos futuros.
# MAGIC
# MAGIC Este notebook cambia la privacidad de los ya subidos con `videos.update`,
# MAGIC que solo toca `status` y no vuelve a subir el binario.
# MAGIC
# MAGIC Reglas:
# MAGIC - Solo procesa filas con `estado = 'PUBLICADO_PRIVADO'` y `id_externo` no vacío.
# MAGIC - `dry_run` por defecto en `true`: primero se ve qué haría.
# MAGIC - `videos.update` consume 50 unidades de cuota por llamada, frente a 1600 de
# MAGIC   una subida: 10 videos son 500 unidades y caben en las 10 000 diarias.
# MAGIC   Aun así, si la cuota se agota se corta y se deja constancia.
# MAGIC - Si YouTube rechaza un video, se sigue con los demás: un fallo aislado no
# MAGIC   debe impedir arreglar el resto.

# COMMAND ----------

import requests
from databricks.sdk import WorkspaceClient

dbutils.widgets.dropdown("dry_run", "true", ["true", "false"])
dbutils.widgets.text("privacidad", "public", "Nueva privacidad: public | unlisted | private")

SCOPE = "tiktok_pipeline"
DISTRIBUCION = "tiktok.bronze.distribucion_video"
CANAL = "youtube"
TOKEN_URL = "https://oauth2.googleapis.com/token"
UPDATE_URL = "https://www.googleapis.com/youtube/v3/videos"

w = WorkspaceClient()
dry_run = dbutils.widgets.get("dry_run").strip().lower() == "true"
privacidad = dbutils.widgets.get("privacidad").strip() or "public"

if privacidad not in ("public", "unlisted", "private"):
    raise ValueError(f"privacidad inválida: {privacidad!r}")

print(f"dry_run={dry_run} privacidad={privacidad}")

# COMMAND ----------

# MAGIC %md ## 1. Token de acceso desde el refresh token

# COMMAND ----------

resp = requests.post(
    TOKEN_URL,
    data={
        "client_id": dbutils.secrets.get(SCOPE, "youtube_client_id"),
        "client_secret": dbutils.secrets.get(SCOPE, "youtube_client_secret"),
        "refresh_token": dbutils.secrets.get(SCOPE, "youtube_refresh_token"),
        "grant_type": "refresh_token",
    },
    timeout=60,
)
if resp.status_code != 200:
    # El cuerpo del error de OAuth no lleva el token, así que es seguro mostrarlo.
    raise RuntimeError(f"OAuth de YouTube devolvió {resp.status_code}: {resp.text[:200]}")

TOKEN = resp.json()["access_token"]
HEADERS = {"Authorization": f"Bearer {TOKEN}"}
print("token obtenido")

# COMMAND ----------

# MAGIC %md ## 2. Qué videos hay que cambiar

# COMMAND ----------

filas = spark.sql(
    f"""SELECT video_name, id_externo, url
        FROM {DISTRIBUCION}
        WHERE canal = '{CANAL}'
          AND estado = 'PUBLICADO_PRIVADO'
          AND id_externo IS NOT NULL AND id_externo <> ''
        ORDER BY actualizado_en"""
).collect()

print(f"Videos privados a los que cambiar la privacidad: {len(filas)}")
for f in filas:
    print(f"  {f['id_externo']}  {f['video_name']}")

# COMMAND ----------

# MAGIC %md ## 3. Cambiar la privacidad

# COMMAND ----------

cambiados, fallidos, saltados = [], [], []

for fila in filas:
    video_id = fila["id_externo"]
    if dry_run:
        print(f"  [dry_run] {video_id} -> {privacidad}")
        saltados.append(video_id)
        continue

    # `part=status` es obligatorio: sin él la API interpreta que se envía el
    # recurso completo y borraría snippet/categoría si no se reenvían.
    r = requests.put(
        UPDATE_URL,
        params={"part": "status"},
        headers={**HEADERS, "Content-Type": "application/json"},
        json={"id": video_id,
              "status": {"privacyStatus": privacidad,
                         "selfDeclaredMadeForKids": False}},
        timeout=120,
    )

    if r.status_code >= 400:
        detalle = ""
        motivo = ""
        try:
            err = r.json().get("error", {})
            motivo = (err.get("errors") or [{}])[0].get("reason", "")
            detalle = err.get("message", "")[:200]
        except Exception:
            detalle = r.text[:200]

        if motivo == "quotaExceeded":
            print(f"CUOTA AGOTADA tras {len(cambiados)} cambios; se corta aquí.")
            saltados.append(video_id)
            break

        print(f"  FALLÓ {video_id} ({r.status_code} {motivo}): {detalle}")
        fallidos.append((video_id, motivo or f"http_{r.status_code}"))
        continue

    nuevo = ((r.json().get("status") or {}).get("privacyStatus") or "").lower()
    print(f"  {video_id}: ahora {nuevo or '(sin respuesta)'}")
    cambiados.append(video_id)

    # Solo se marca PUBLICADO si YouTube confirma que de verdad lo está: si
    # respondiera `unlisted` y se registrara `PUBLICADO`, la tabla mentiría y
    # el subidor se saltaría el video para siempre.
    if nuevo == "public":
        nombre_sql = fila["video_name"].replace("'", "''")
        spark.sql(
            f"""UPDATE {DISTRIBUCION}
                SET estado = 'PUBLICADO', actualizado_en = current_timestamp()
                WHERE video_name = '{nombre_sql}' AND canal = '{CANAL}'"""
        )

# COMMAND ----------

# MAGIC %md ## 4. Resumen

# COMMAND ----------

print("=" * 50)
print(f"cambiados: {len(cambiados)} | fallidos: {len(fallidos)} | "
      f"sin tocar: {len(saltados)} | dry_run: {dry_run}")
for vid, motivo in fallidos:
    print(f"  falló {vid}: {motivo}")

if fallidos and not dry_run:
    # Un fallo parcial no debe parecer éxito: el run tiene que quedar en rojo
    # para que se revise, aunque la mayoría se hayan arreglado.
    raise RuntimeError(f"{len(fallidos)} de {len(filas)} no se pudieron cambiar")

dbutils.notebook.exit(f"cambiados={len(cambiados)} fallidos={len(fallidos)}")
