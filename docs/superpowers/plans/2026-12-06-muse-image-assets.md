# Muse Image para assets — Plan de implementación

> **Para agentes:** SUB-SKILL OBLIGATORIO: usa superpowers:subagent-driven-development (recomendado) o superpowers:executing-plans para ejecutar este plan tarea por tarea. Los pasos usan casillas (`- [ ]`) para llevar el seguimiento.

**Objetivo:** Generar imágenes con `meta/muse-image` (OpenRouter) desde Databricks a demanda, con registro de costo, para decidir con 4 imágenes si el estilo convive con el vector plano del canal.

**Arquitectura:** Un módulo autocontenido (`scripts/util/muse_imagen.py`, solo `requests`) que habla con la API de imágenes de OpenRouter reusando el secreto `openrouter_api_key` del scope `tiktok_pipeline`. Un notebook de Databricks (`muse_assets`) que lo despliega por el volumen, genera las imágenes, las guarda en el volumen y deja una fila por imagen en una tabla Delta. **No toca el job `tiktok_produccion_diaria`.**

**Stack:** Python 3 (solo `requests`), pytest, Databricks CLI, Delta (Spark), Pillow (para la hoja de contacto, ya instalado).

**Spec:** `docs/superpowers/specs/2026-12-06-muse-image-assets-design.md`

## Restricciones globales

- Modelo: `meta/muse-image`; endpoint `POST https://openrouter.ai/api/v1/images`.
- Costo: **$0.01 por imagen**, sin recargo de OpenRouter. Tope de la sonda: 4 imágenes = $0.04.
- Secreto: `openrouter_api_key` del scope `tiktok_pipeline`. **Nunca se imprime.**
- Módulo **autocontenido**: el volumen usa layout plano (`videos/lib/scripts/`), así que
  ningún `from scripts.X import Y` entre módulos desplegados.
- Comentarios y mensajes en **español**, como el resto del repo.
- Aspect ratio por defecto `9:16` (TikTok/Reels/Shorts); válidos incluyen `1:1`, `4:5`, `16:9`.
- Rutas del volumen: `LIB=/Volumes/tiktok/default/videos/lib`, imágenes a
  `/Volumes/tiktok/default/videos/assets_muse/<AAAA-MM-DD>/`.
- Perfil CLI: `DEFAULT` (explícito, nunca autoseleccionado).
- El job diario **no se modifica** en ningún paso de este plan.

## Focos de revisión

Estas son las entradas y fallos que el spec implica pero ningún test cubre por defecto; cada una lleva su test en la tarea que la posee.

- OpenRouter puede devolver **menos imágenes que `n`** (documentado): el llamador debe verlo, no asumir `n`.
- La respuesta puede traer **`url` en vez de `b64_json`**: hay que decodificar ambos.
- **402** (sin saldo) debe ser fatal y con mensaje claro; no reintentar.
- Un prompt **vacío o solo espacios** no debe gastar una llamada.
- **`content_policy_violation`** (400) en un prompt válido no debe tumbar el lote entero.
- Si el **volumen destino no existe**, hay que crearlo, no fallar.

---

### Task 1: Módulo `muse_imagen.py`

**Archivos:**
- Crear: `scripts/util/muse_imagen.py`
- Test: `tests/test_muse_imagen.py`

**Interfaces:**
- Consume: nada (hoja del grafo).
- Produce:
  - `crear_cliente(dbutils) -> ClienteMuse` — lee el secreto; lanza `RuntimeError` accionable si falta.
  - `generar(cliente, prompt: str, aspect_ratio: str = "9:16", n: int = 1, output_format: str = "jpg") -> list[dict]` — devuelve una lista con **una entrada por imagen realmente generada**, cada una `{"bytes": bytes, "costo_usd": float}`.
  - Constante `COSTO_POR_IMAGEN = 0.01`.

- [ ] **Paso 1: Escribir los tests que fallan**

```python
# tests/test_muse_imagen.py
import json
import pytest

from scripts.util import muse_imagen


class _Resp:
    def __init__(self, status, payload):
        self.status_code = status
        self._payload = payload
        self.text = json.dumps(payload)

    def json(self):
        return self._payload


def _cliente(monkeypatch, respuestas):
    """Cliente con requests.post sustituido por una cola de respuestas."""
    cola = list(respuestas)
    llamadas = []

    def falso_post(url, headers=None, json=None, timeout=None):
        llamadas.append({"url": url, "json": json, "headers": headers})
        return cola.pop(0)

    monkeypatch.setattr(muse_imagen.requests, "post", falso_post)
    return muse_imagen.ClienteMuse("clave-de-prueba"), llamadas


def test_prompt_vacio_no_gasta_llamada(monkeypatch):
    cliente, llamadas = _cliente(monkeypatch, [])
    with pytest.raises(ValueError):
        muse_imagen.generar(cliente, "   ")
    assert llamadas == []


def test_decodifica_b64_y_cobra_el_precio_fijo(monkeypatch):
    import base64
    b64 = base64.b64encode(b"PNGDATA").decode()
    cliente, llamadas = _cliente(monkeypatch, [
        _Resp(200, {"data": [{"b64_json": b64, "media_type": "image/jpeg"}]}),
    ])
    salida = muse_imagen.generar(cliente, "una playa al amanecer")
    assert salida[0]["bytes"] == b"PNGDATA"
    assert salida[0]["costo_usd"] == muse_imagen.COSTO_POR_IMAGEN
    cuerpo = llamadas[0]["json"]
    assert cuerpo["model"] == "meta/muse-image"
    assert cuerpo["aspect_ratio"] == "9:16"
    assert llamadas[0]["url"] == muse_imagen.URL


def test_acepta_url_en_vez_de_b64(monkeypatch):
    cliente, _ = _cliente(monkeypatch, [
        _Resp(200, {"data": [{"url": "https://openrouter.ai/tmp/x.jpg"}]}),
    ])

    class _Get:
        content = b"JPGBYTES"

    monkeypatch.setattr(muse_imagen.requests, "get", lambda *a, **k: _Get())
    salida = muse_imagen.generar(cliente, "playa")
    assert salida[0]["bytes"] == b"JPGBYTES"


def test_devuelve_solo_las_imagenes_recibidas(monkeypatch):
    import base64
    una = base64.b64encode(b"A").decode()
    cliente, _ = _cliente(monkeypatch, [_Resp(200, {"data": [{"b64_json": una}]})])
    salida = muse_imagen.generar(cliente, "playa", n=3)
    assert len(salida) == 1  # se pidieron 3, llegó 1: no se inventan


def test_402_es_fatal_y_no_reintenta(monkeypatch):
    cliente, llamadas = _cliente(monkeypatch, [_Resp(402, {"error": "sin saldo"})])
    with pytest.raises(RuntimeError, match="402"):
        muse_imagen.generar(cliente, "playa")
    assert len(llamadas) == 1


def test_503_reintenta_y_luego_va(monkeypatch):
    import base64
    b64 = base64.b64encode(b"X").decode()
    cliente, llamadas = _cliente(monkeypatch, [
        _Resp(503, {"error": "unavailable"}),
        _Resp(200, {"data": [{"b64_json": b64}]}),
    ])
    salida = muse_imagen.generar(cliente, "playa")
    assert salida[0]["bytes"] == b"X"
    assert len(llamadas) == 2


def test_usa_el_costo_del_usage_si_viene(monkeypatch):
    import base64
    b64 = base64.b64encode(b"Y").decode()
    cliente, _ = _cliente(monkeypatch, [
        _Resp(200, {"data": [{"b64_json": b64}], "usage": {"cost": 0.011}}),
    ])
    assert muse_imagen.generar(cliente, "playa")[0]["costo_usd"] == 0.011
```

- [ ] **Paso 2: Correr los tests y verificar que fallan**

Ejecutar: `.venv/Scripts/python.exe -m pytest tests/test_muse_imagen.py -v`
Esperado: FAIL con `ModuleNotFoundError: No module named 'scripts.util.muse_imagen'`

- [ ] **Paso 3: Implementar `scripts/util/muse_imagen.py`**

Firma y valores exactos: `URL = "https://openrouter.ai/api/v1/images"`, `MODELO = "meta/muse-image"`, `SCOPE = "tiktok_pipeline"`, `CLAVE_SECRETO = "openrouter_api_key"`, `COSTO_POR_IMAGEN = 0.01`, `REINTENTOS = 3`, `ESPERA_BASE = 4.0`, `TIMEOUT = 300`. Reusar el patrón de `scripts/util/llm_openrouter.py` para `crear_cliente` (mismo mensaje accionable, manejo de `bytes`), los reintentos (429 y 5xx con espera creciente), y el trato fatal de 401/402. El cuerpo de la petición lleva `model`, `prompt`, `aspect_ratio`, `n`, `output_format`, `response_format: "b64_json"`. Cada entrada de `data` se resuelve así: si trae `b64_json`, `base64.b64decode`; si trae `url`, descargarla con `requests.get` (y no guardar la URL: caduca a las 24 h). El costo por imagen es `usage.cost / len(data)` si `usage.cost` viene; si no, `COSTO_POR_IMAGEN`. **El módulo no puede importar otros módulos del repo.**

- [ ] **Paso 4: Correr los tests y verificar que pasan**

Ejecutar: `.venv/Scripts/python.exe -m pytest tests/test_muse_imagen.py -v`
Esperado: PASS (7 tests)

- [ ] **Paso 5: Correr la suite completa para comprobar que nada se rompió**

Ejecutar: `.venv/Scripts/python.exe -m pytest -q`
Esperado: PASS (los mismos de antes más los 7 nuevos)

- [ ] **Paso 6: Commit**

```bash
git add scripts/util/muse_imagen.py tests/test_muse_imagen.py
git commit -m "feat(muse): módulo de generación de imágenes con meta/muse-image vía OpenRouter"
```

---

### Task 2: Notebook `muse_assets` y despliegue

**Archivos:**
- Crear: `jobs/muse_assets.py` (fuente del notebook, formato Databricks: primera línea `# Databricks notebook source`, celdas separadas por `# COMMAND ----------`)
- Referencia de patrón: `empaquetar_lote.py` (widgets + `LIB` + `sys.path.insert`)

**Interfaces:**
- Consume: `scripts.util.muse_imagen` (Tarea 1) — `crear_cliente(dbutils)` y `generar(cliente, prompt, aspect_ratio, n, output_format)`.
- Produce: imágenes en `/Volumes/tiktok/default/videos/assets_muse/<AAAA-MM-DD>/<prefijo>_NN.<ext>` y filas en la tabla `tiktok.gold.muse_assets`.

- [ ] **Paso 1: Escribir el notebook fuente**

Widgets: `prompts` (def. `""`, separados por `|`), `aspect_ratio` (def. `9:16`), `n` (def. `1`), `output_format` (def. `jpg`), `prefijo` (def. `sonda`), `max_imagenes` (def. `8`). Lógica de la celda principal, en este orden:
1. Partir `prompts` por `|`, quitar espacios y **descartar los vacíos**.
2. Si `len(prompts) * n > max_imagenes`: `print` del motivo y **salir sin llamar a la API** (no lanzar: la salida limpia es el comportamiento deseado).
3. `crear_cliente(dbutils)`; por cada prompt, `generar(...)` dentro de un `try/except Exception` que imprime el error y **continúa con el siguiente** (un prompt bloqueado no tumba el lote).
4. `Path(destino).mkdir(parents=True, exist_ok=True)` y escribir cada imagen.
5. Construir una lista de filas y escribirla con Spark: `spark.createDataFrame(filas).write.mode("append").saveAsTable("tiktok.gold.muse_assets")`. Columnas: `fecha` (`date`), `prompt` (`string`), `aspect_ratio` (`string`), `ruta` (`string`), `bytes` (`int`), `costo_usd` (`double`), `modelo` (`string`), `run_id` (`string`).
6. `print` de un resumen: cuántas se pidieron, cuántas salieron, costo total.

Si la tabla no existe, `saveAsTable` la crea; no hace falta un `CREATE TABLE` aparte.

- [ ] **Paso 2: Verificar que el notebook compila como Python**

Ejecutar: `.venv/Scripts/python.exe -m py_compile jobs/muse_assets.py`
Esperado: sin salida (exit 0).

- [ ] **Paso 3: Desplegar el módulo al volumen**

```bash
databricks fs cp scripts/util/muse_imagen.py dbfs:/Volumes/tiktok/default/videos/lib/scripts/muse_imagen.py --overwrite --profile DEFAULT
```
Esperado: `... uploaded` sin error. Verificar con:
```bash
databricks fs ls dbfs:/Volumes/tiktok/default/videos/lib/scripts/ --profile DEFAULT
```
Esperado: aparece `muse_imagen.py` junto a `llm.py`, `escenarios.py`, etc.

- [ ] **Paso 4: Importar el notebook al workspace**

```bash
databricks workspace import /Workspace/Users/<tu-usuario>/tiktok_ingest/muse_assets --file jobs/muse_assets.py --language PYTHON --format SOURCE --overwrite --profile DEFAULT
```
Esperado: `... imported`. (Mismo prefijo `tiktok_ingest/` que la sonda de OpenRouter, para tenerlas juntas.)

- [ ] **Paso 5: Correr la sonda con 1 prompt barato**

```bash
databricks jobs submit --json @- --profile DEFAULT <<'JSON'
{"run_name":"muse_sonda_1","tasks":[{"task_key":"muse","notebook_task":{"notebook_path":"/Workspace/Users/<tu-usuario>/tiktok_ingest/muse_assets","base_parameters":{"prompts":"un cielo nocturno con estrellas, ilustracion vectorial plana, sin texto","prefijo":"prueba1"}}}]}
JSON
```
Esperado: la corrida termina `SUCCESS` y aparece un archivo en `assets_muse/<fecha>/prueba1_00.jpg`. Verificar:
```bash
databricks fs ls dbfs:/Volumes/tiktok/default/videos/assets_muse/ --profile DEFAULT
```
Y la fila en la tabla:
```sql
SELECT fecha, prompt, ruta, costo_usd FROM tiktok.gold.muse_assets ORDER BY fecha DESC LIMIT 5;
```

- [ ] **Paso 6: Commit**

```bash
git add jobs/muse_assets.py
git commit -m "feat(muse): notebook muse_assets para generar y registrar imágenes a demanda"
```

---

### Task 3: Sonda de criterio — Muse frente al vector plano

**Archivos:**
- Modificar: `jobs/muse_assets.py` (solo si hiciera falta ajustar widgets; si no, no se toca)

**Interfaces:**
- Consume: el notebook desplegado de la Tarea 2.
- Produce: una hoja de contacto para decidir; no es código de producción.

- [ ] **Paso 1: Correr la sonda de 4 escenarios**

Los cuatro que el canal ya usa: `playa`, `noche`, `desierto`, `ciudad`. Mismo estilo de prompt para los cuatro (en español, pidiendo **ilustración vectorial plana, sin texto, vertical**), para que la comparación sea limpia:

```
playa al atardecer, ilustracion vectorial plana, sin texto, vertical | noche estrellada sobre el mar, ilustracion vectorial plana, sin texto, vertical | desierto con dunas y sol bajo, ilustracion vectorial plana, sin texto, vertical | ciudad de noche con ventanas encendidas, ilustracion vectorial plana, sin texto, vertical
```
Esperado: 4 archivos en `assets_muse/<fecha>/` y 4 filas nuevas en la tabla. **Costo: $0.04.**

- [ ] **Paso 2: Generar la hoja de contacto**

Script local (usa el intérprete con Pillow, `C:\Users\lopee\tiktok-pipeline\.venv\Scripts\python.exe`): traer las 4 imágenes de Muse con `databricks fs cp` a una carpeta local, dibujar con `scripts/escenarios.dibujar` las mismas 4 escenas, y pegar en una tira 2×4 (arriba Muse, abajo vectorial) a ~400 px de ancho. Guardar en `build_tmp/portada_final/comparativa_muse.png`.

- [ ] **Paso 3: Responder la pregunta del spec y decidir**

La pregunta es: **¿una imagen de Muse puede ir junto a las vectoriales sin chocar?** Escribir la conclusión (sí / no / con retoque) en una nota corta al final del spec, con la ruta de la comparativa. Esa nota decide si algún día se construye el paso A (`fetch_broll`), que **no** se construye aquí.

- [ ] **Paso 4: Commit**

```bash
git add docs/superpowers/specs/2026-12-06-muse-image-assets-design.md
git commit -m "docs(muse): conclusión de la sonda de estilo"
```

---

## Autoevaluación

- **Cobertura del spec:** módulo (T1), notebook que escribe al volumen y a `tiktok.gold.muse_assets` (T2), tope duro `max_imagenes` (T2), sonda de 4 escenarios + comparativa (T3), reuso de `openrouter_api_key` (T1), no tocar el job (restricción global). Todo cubierto.
- **Tipos:** `crear_cliente(dbutils) -> ClienteMuse` y `generar(...) -> list[dict]` son idénticos en T1 y T2. `ClienteMuse` es el nombre que usan los tests.
- **Proporción:** plan corto a propósito; los cuerpos de código van solo donde la firma no basta (el algoritmo de resolución b64/url y el orden de la celda del notebook).
- **Decisión abierta menor (tuya):** la tabla quedó en `tiktok.gold` por paralelismo con `sonda_openrouter`; si prefieres `bronze` (insumos, no publicable), cámbialo en el Paso 1 de la T2 y en los `SELECT`.

**Nota de verificación pendiente:** reemplaza `<tu-usuario>` por tu usuario de Databricks (lo da `databricks current-user me --profile DEFAULT`).
