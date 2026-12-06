# Muse Image para assets del canal — diseño

Fecha: 2026-12-06 · Estado: propuesto (pendiente de aprobación)

## Intención y por qué

El pipeline produce video con un lenguaje visual deliberado: escenarios y
personaje **vector plano**, dibujados con Pillow. La decisión está tomada y
documentada —la portada se dibuja, nunca se genera con un modelo, para que
comparta el trazo del video— y costó seis iteraciones de contraste.

El deseo original era «que Muse publique los videos». No es posible: Muse no
tiene API de video (Meta lo dejó en preview sin endpoint) y publicar depende de
las API de YouTube/TikTok/Facebook, que el job ya usa. Lo que sí existe y es
real es **Muse Image** (`meta/muse-image`), generación/edición de imágenes a
$0.01 por imagen, servida por OpenRouter —el proveedor que el pipeline ya usa—
con la clave ya guardada en el scope `tiktok_pipeline`.

Entonces el objetivo se reencuadró a: **assets nuevos que hoy no existen**,
sin tocar las portadas ni el kit del canal.

## Objetivo

Saber, con poco gasto, si Muse Image produce piezas que puedan convivir con el
lenguaje del canal, y dejar la herramienta lista para lo que sí encaje.

## No-objetivos

- Reemplazar las portadas de Pillow ni `kit_redes.py`.
- Generar video (no hay API).
- Tocar el job diario `tiktok_produccion_diaria`.

## Anti-objetivos (fracaso aunque funcione)

- Meter un paso **de pago y no determinista** al job diario antes de validar el
  estilo: eso rompería la reproducibilidad del kit y podría tumbar `generar_video`.
- Producir ilustración 3D genérica que no pegue con el vector plano del video.

## Restricciones

- La clave `openrouter_api_key` vive **solo** en el scope `tiktok_pipeline`; no
  está en la PC. Cualquier cosa que llame a Muse debe correr en Databricks.
- El volumen `/Volumes/tiktok/default/videos/lib` usa **layout plano**
  (`lib/scripts/llm.py`), no subcarpetas como el repo (`scripts/util/llm.py`).
  Los módulos desplegados deben ser **autocontenidos**; un
  `from scripts.util.X import ...` falla desplegado.
- Aspect ratio: `9:16` para TikTok/Reels/Shorts; `1:1` y `4:5` disponibles.
- Costo: $0.01 por imagen, sin recargo de OpenRouter. Límite de seguridad:
  una sonda de 4 imágenes = $0.04.

## Caminos considerados

| | Dónde | A favor | En contra |
|---|---|---|---|
| **A** | Rama nueva en `fetch_broll` dentro de `generar_video` | Cada corrida rellena sola lo que falta | Paso de pago y no determinista en el notebook más delicado; hay que poner tope y manejar fallos |
| **B** | Herramienta local junto a `kit_redes.py` | Riesgo cero para el job; iteración rápida | La clave no está en la PC; hay que llevarla; es manual |
| **C** | Notebook a demanda en Databricks (patrón sonda) | La clave ya está ahí; cero riesgo al job; deja registro de gasto | Manual; hay que desplegar el módulo al volumen |

**Elegido: C**, empezando con una sonda de 4 imágenes. Es el único camino donde
la clave está donde debe y el job no corre riesgo mientras se decide si el
estilo sirve. Si la sonda convence, C se convierte en A; si no, queda la
herramienta para piezas de otra marca sin haber tocado el job.

## El cómo (decidido)

**Módulo `scripts/util/muse_imagen.py`** (autocontenido, solo `requests`):

- `crear_cliente(dbutils)` lee `openrouter_api_key` del scope `tiktok_pipeline`
  y falla con mensaje accionable si no está (igual que `llm_openrouter.py`).
- `generar(cliente, prompt, aspect_ratio, n, output_format) -> list[bytes]`
  llama a `POST https://openrouter.ai/api/v1/images` con
  `model: "meta/muse-image"`. Reintenta 429/5xx con espera creciente; 401 y 402
  son fatales con mensaje claro (no se reintentan).
- Devolver también, por imagen, el costo reportado por la respuesta, y asociarlo
  a `$0.01` cuando la API no lo traiga.

**Notebook `muse_assets`** (workspace, patrón `sonda_openrouter`):

- Widgets: `prompts` (separados por `|`), `aspect_ratio` (def. `9:16`),
  `n` (def. 1), `output_format` (def. `jpg`), `prefijo`.
- Escribe las imágenes a
  `/Volumes/tiktok/default/videos/assets_muse/<AAAA-MM-DD>/<prefijo>_NN.jpg`.
- Escribe una fila por imagen a `tiktok.gold.muse_assets`:
  `fecha, prompt, aspect_ratio, ruta, bytes, costo_usd, modelo, run_id`.
  (Mismo espíritu que `tiktok.gold.sonda_openrouter`: la evidencia queda en una
  tabla Delta, porque en este workspace los logs de los runs no se materializan.)
- Tope duro: si `len(prompts) * n` supera el widget `max_imagenes` (def. 8), no
  llama a la API; avisa y sale.

**Sonda inicial (criterio de decisión):** 4 prompts con los escenarios que el
canal ya usa —`playa`, `noche`, `desierto`, `ciudad`— en `9:16`, y una hoja de
contacto que las ponga lado a lado con las mismas cuatro escenas dibujadas por
`scripts/escenarios.dibujar`. La pregunta a responder: **¿una imagen de Muse
puede ir junto a las vectoriales sin chocar?**

## Qué queda al builder

- Nombres exactos de la tabla y del notebook en el workspace.
- Si la sonda convence, la rama de `fetch_broll` (paso A) es otro cambio, con su
  propio tope de gasto y su manejo de fallos; **no** se construye en este tramo.
- Confirmar el esquema `tiktok.gold` para la tabla nueva.

## Conclusión de la sonda (2026-12-06)

Ejecutada con el notebook `muse_assets` (4 escenarios, $0.04; total del plan $0.05).
Comparativa: `build_tmp/comparativa_muse/comparativa_muse.png` (arriba Muse,
abajo el vector plano del canal, mismas cuatro escenas).

**Respuesta: sí, pero no son intercambiables.**

Muse Image **sí produce ilustración vectorial plana**, no el 3D genérico que era
el riesgo. Está en la misma familia visual: planos de color, sin textura
fotorrealista, paletas compatibles. Una imagen de Muse no desentona *por estilo*.

Lo que sí cambia es **el nivel de detalle**. Las escenas de Muse traen palmera,
velero, rocas, gaviotas, dunas con matices, ventanas encendidas una por una. Las
vectoriales del canal son mucho más sobrias: un degradado de cielo y dos o tres
formas. Puestas en el mismo fotograma, las del canal se ven **vacías** al lado de
las de Muse.

Consecuencia para el diseño: Muse sirve como **asset con identidad propia** (fondo
rico, pieza de otra marca, imagen suelta), pero **no** como reemplazo directo de
un escenario vectorial dentro de un video ya compuesto, porque el contraste de
densidad se nota. Si algún día se conecta a `fetch_broll` (paso A), debe entrar
como *otra* fuente —con su propio criterio de cuándo usarla—, no como sustituta
silenciosa de `escenarios.dibujar`.

Decisión: **no se construye el paso A.** La herramienta queda disponible para
assets sueltos, que es donde encaja sin romper nada.
