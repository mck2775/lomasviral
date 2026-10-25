# Operación del pipeline multicanal

Job `tiktok_produccion_diaria` (id `813880207704409`), workspace
`https://dbc-e83fc5f3-f80b.cloud.databricks.com`.

Genera 1 video por corrida y lo distribuye a TikTok (borrador), YouTube Shorts
y Facebook Reels.

## Cadencia

`0 0 2,8,14,20 * * ?` — 4 corridas al día en UTC.

**Por qué cuatro y no seis:** TikTok limita a **5 subidas al inbox por ventana
móvil de 24 h** (`spam_risk_too_many_pending_share`). A seis diarias, una de
cada seis se perdía por construcción. Cuatro deja margen para reintentos.

## Cupo del inbox: el techo real

TikTok documenta en `inbox/video/init/`: «there may be at most 5 pending shares
within any 24-hour period». El cupo cuenta **borradores pendientes**, no
subidas: se libera cuando el dueño publica o borra desde la app.

Medido el 2026-10-24 en `tiktok.bronze.tiktok_uploads`: **33 de 40 intentos**
fueron `SKIPPED_INBOX_FULL` (82 %). La causa no era el cupo en sí, sino el lazo
que lo rodeaba:

| Defecto | Efecto | Arreglo |
|---|---|---|
| `allow_resubmit=true` | Desactivaba el SHA-256; el mismo archivo se reenviaba | `false` |
| `max_retries=3` en `subir_borrador` | 3 reintentos de un error determinista | `0` |
| `max_pendientes=2`, orden ascendente | Re-encolaba los pendientes más viejos, ya fallidos | `1`, orden descendente, excluye saltados <24 h |
| Sin comprobación previa de cupo | 14 `init` en 4 min con cupo agotado | `scripts/cuota.py` corta antes de la red |

**Para llegar a 20/día hay que salir del inbox.** El cupo de 5/24 h no se puede
subir desde el código. La vía es Direct Post (`post/publish/video/init/`), cuya
task `publicar_tiktok_directo` ya está en el DAG, **desactivada** hasta que la
app «Lomasviral» pase la auditoría de Content Posting. Hoy responde
`unaudited_client_can_only_post_to_private_accounts`.


## DAG

```
guiones_60s → generar_video ─┬→ listar_pendientes → subir_borradores ─┐
                             ├→ publicar_youtube ────────────────────┤
                             └→ publicar_facebook ───────────────────┴→ cerrar_distribucion
```

`listar_pendientes` corre **antes** de la subida y compone la cola: los videos
nuevos más hasta `max_pendientes` (=2) pendientes de corridas anteriores.

## Los tres canales

| Canal | Modo | Requisito |
|---|---|---|
| TikTok | Borrador en el inbox | Publicar a mano desde la app |
| YouTube | Privado | Auditoría de Google para pasar a público |
| Facebook | Público | Token de página de «Alguien que te escucha» |

### TikTok

Sube a `inbox/video/init/`, que solo necesita el scope `video.upload`. El video
queda como borrador; **hay que abrirlo en la app y publicarlo**. Si no se
publica, no pasa nada: el cupo cuenta subidas, no borradores acumulados.

Los videos saltados se reintentan solos en corridas posteriores.

### YouTube

`videos.insert` en modo resumable. Los proyectos de Google Cloud creados tras
2020-07-28 suben **todo en privado** hasta pasar la auditoría
(Cloud Console → Pantalla de consentimiento OAuth → Enviar para verificación).
Mientras tanto, `privacy=private` en el job es lo correcto; cambiarlo a
`public` no tendría efecto.

Cuota: 10 000 unidades/día, 1 600 por subida → 6 videos/día como techo teórico,
pero el límite que manda hoy es el de TikTok.

### Facebook

Reels en la página **«Alguien que te escucha»** (id `101563571995144`,
`facebook.com/alguienqueteescucha`). Ese id es el que `/me/accounts` devuelve con
permisos para publicar. **MCK ZONE (`104360577922877`) era el nombre anterior de
la misma página**: cualquier referencia a ese id en el código o en notas viejas
está obsoleta.

**El token caduca, y este es el punto frágil del sistema:**

| Origen | Duración |
|---|---|
| Explorer, token de usuario | ~1 hora |
| Explorer, token de página | ~1 hora |
| `/me/accounts` con token de usuario de 60 días | **sin caducidad** |

El objetivo, por tanto, no es «renovar a menudo» sino **llegar una sola vez a un
token de página que no caduque**. Los dos canjes que lo consiguen son:

1. `GET /oauth/access_token` con `grant_type=fb_exchange_token` — token corto de
   usuario → token de usuario de 60 días.
2. `GET /me/accounts` con ese token → `access_token` de la página, **permanente**.

Para hacerlo, en una ventana de PowerShell normal (no desde Claude Code, que
manda a segundo plano los comandos que esperan entrada):

```powershell
cd C:\Users\lopee\tiktok-pipeline
powershell -ExecutionPolicy Bypass -File jobs\canjear_token_facebook.ps1
```

Pide el **App Secret** y un token de **usuario** corto del Explorer. Antes de
guardar nada comprueba dos cosas con `POST /{page_id}/video_reels`: que
`debug_token` devuelva `expires_at = 0` (sin caducidad) y que la sesión de
publicación abra. Si la caducidad no es 0, **aborta sin escribir en el scope** —
así el job nunca vuelve a usar un token muerto.

`jobs/guardar_token_pagina.ps1` es la versión corta: salta el canje 1 y solo
deriva el token de página de uno de usuario ya largo. Sirve para repetir el paso
2, no para conseguir la permanencia desde cero.

**`/me/accounts` devuelve `{"data": []}` aunque todo esté bien.** Con la Nueva
Experiencia de Páginas, la lista puede venir vacía mientras `debug_token`
demuestra que los cuatro scopes están concedidos sobre la página correcta. No es
un fallo de permisos ni de rol: por eso `canjear_token_facebook.ps1` tiene un
segundo camino que pide el `access_token` por id directo
(`GET /{page_id}?fields=access_token`). Si ambos fallan ahí sí falta algo, casi
siempre `business_management` por estar la página en un portafolio empresarial.

## Secretos

Scope `tiktok_pipeline`:

| Clave | Qué es |
|---|---|
| `youtube_client_id` | Cliente OAuth de Google |
| `youtube_client_secret` | Secreto del mismo cliente (`GOCSPX-`) |
| `youtube_refresh_token` | Refresh token (`1//`) |
| `fb_page_id` | `101563571995144` («Alguien que te escucha») |
| `fb_page_access_token` | Token de **página** |
| `fb_graph_version` | `v26.0` |

Ningún token se imprime nunca. Para verificar YouTube sin exponerlo:

```
python -I C:\Users\lopee\AppData\Local\Temp\verificar_youtube.py
```

## Problemas conocidos

**`SKIPPED_INBOX_FULL` en masa.** El cupo de 5/24 h está gastado. Es normal tras
una ráfaga; se resuelve esperando. Si es sistemático, revisa que el cron no
supere 4/día.

**`start_400` en Facebook.** Token caducado (código 190, subcódigo 463). Ejecuta
`canjear_token_facebook.ps1` para obtener uno permanente desde cero.

**Nombres `_v2`.** Los renders antiguos se guardaron como `<base>_v2.mp4`
mientras `gold.guiones_usados` usa el nombre canónico. `listar_pendientes`
normaliza ambos lados; si añades código que compare nombres, haz lo mismo o
re-subirás videos ya publicados.

**Dos eras de carpetas.** Los renders nuevos se guardan en
`videos/AAAA/MM/DD/` junto a un `descripciones_reels.md` del lote; los antiguos
están planos en la raíz del volumen. Nunca concatenes `VIDEOS_DIR + nombre`:
usa `rutas.resolver()` (y `rutas.companero()` para el `.txt`), que mira ambas.
El nombre del mp4 no cambia en ninguna era.

**`timeout_seconds` o `environment_key` en una tarea `for_each`.** La API los
rechaza en la tarea exterior. Van solo en la tarea interior.

## Tablas

| Tabla | Contenido |
|---|---|
| `tiktok.gold.guiones_usados` | Todo lo generado |
| `tiktok.bronze.tiktok_uploads` | Lo que llegó (o no) al inbox |
| `tiktok.bronze.distribucion_video` | Estado por (video, canal) |

## Ficheros

| Ruta | Para qué |
|---|---|
| `jobs/multicanal.job.json` | Definición del job |
| `jobs/reordenar_pendientes.py` | Recablea el DAG |
| `jobs/ajustar_cadencia_tiktok.py` | Cron y `max_pendientes` |
| `jobs/despausar.py` | Genera el payload de despausado |
| `docs/superpowers/specs/2026-10-24-bot-slack-databricks-design.md` | Diseño del bot de Slack (lenguaje natural → jobs) |
| `jobs/guardar_token_pagina.ps1` | Renueva el token de Facebook |
| `jobs/set_youtube_secrets.ps1` | Carga y verifica credenciales de Google |
| `pendientes_borradores.py` | Notebook de la cola (desplegado en el workspace) |
| `scripts/rutas.py` | Resuelve mp4 en la raíz y en `AAAA/MM/DD` |
| `scripts/descripciones.py` | Compone el `descripciones_reels.md` del lote |

Los dos módulos de `scripts/` se copian al volumen (`videos/lib/scripts/`) con
`databricks fs cp --overwrite`; los notebooks los importan desde ahí.

## Bot de Slack

App de Databricks `tiktok-slack-bot` (código en `slackbot/`). Recibe un mensaje
en lenguaje natural, lo interpreta con un LLM y lanza o consulta jobs del
pipeline. Diseño y plan:
[spec](superpowers/specs/2026-10-24-bot-slack-databricks-design.md) ·
[plan](superpowers/plans/2026-10-24-bot-slack-databricks.md).

### Acciones

| Acción | Qué hace | Estado |
|---|---|---|
| `lanzar_lote` | Lanza un run del job de lotes con los parámetros indicados | Operativa |
| `consultar_estado` | Consulta el estado de un run | Operativa |
| `listar_pendientes` | Lista videos pendientes de subir | **No conectada**: responde «todavía no está conectada» |
| `estado_videos` | Estado de videos por canal | **No conectada**: responde «todavía no está conectada» |

`listar_pendientes` y `estado_videos` están pendientes de su consulta SQL. El
bot las reconoce pero no devuelven datos todavía; no cuentes con ellas. Cuando
se conecten, `consultar` devolverá datos crudos
(`{"generados", "subidas", "filas"}`, con `subidas` ordenado por fecha
descendente y `canal` en cada fila) y la ruta hará el cruce con
`clasificar_tiktok`; el contrato está en el docstring de `slackbot.app.main`.

### Flujo

mensaje → interpretación → **tarjeta de confirmación** → botón **Ejecutar**.

La tarjeta muestra los parámetros entendidos (`cantidad`, `hashtags`,
`min_likes`...) y marca «por defecto del job» los que no se indicaron. Mientras
no se pulse Ejecutar no se crea ningún run. Cada petición se verifica con la
firma de Slack.

**Instagram queda fuera.** Los canales soportados son los tres del pipeline
(TikTok, YouTube, Facebook); una petición que mencione Instagram no se ejecuta.

### Puesta en marcha

Los ejecuta una persona, a mano. El valor de cada secreto se introduce por
entrada estándar cuando el comando lo pide; **nunca se escribe en un archivo ni
en la línea de comandos**.

```
databricks apps create tiktok-slack-bot --profile DEFAULT
databricks secrets put-secret tiktok_pipeline slack_bot_token --profile DEFAULT
databricks secrets put-secret tiktok_pipeline slack_signing_secret --profile DEFAULT
```

Claves nuevas en el scope `tiktok_pipeline`: `slack_bot_token` y
`slack_signing_secret`.

`app.yaml` y `requirements.txt` están en la **raíz** del repo: `app.yaml` define
la carpeta de código de la app y `python -m slackbot.app` necesita ver el
paquete `slackbot/` desde ella. Despliegue:

```
databricks apps deploy tiktok-slack-bot --source-code-path <ruta-del-workspace-a-la-raiz-del-repo> --profile DEFAULT
```

Permisos para el service principal de la app: **READ** sobre el scope de
secretos `tiktok_pipeline` y **CAN_MANAGE_RUN** sobre el job de lotes
(`638404369584915`). Después, la app debe aparecer en `databricks apps list`.

`max_pendientes`: si el lote incluye TikTok, el bot lo fija a 5 (cupo del inbox
por 24 h) en vez de heredar el `0` del job, que significa «todos».
