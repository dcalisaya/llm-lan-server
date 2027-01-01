# Contrato de adaptador de backend (v1)

Define cómo el proxy, `status.py` y el Lab leen un motor de inferencia sin
depender de su API nativa. Implementación de referencia:
[`src/server/adapters.py`](../src/server/adapters.py); pruebas en
`tests/test_adapters.py`. Habilita los motores opcionales de
[ADR-001 D3](adr/001-engine-platform-assistant.md).

Versión del contrato: `ADAPTER_CONTRACT_VERSION = 1`. Un cambio incompatible
sube la versión y se documenta aquí.

## Principios

- Los adaptadores son **puros**: interpretan respuestas ya obtenidas y no hacen
  I/O. El transporte, la autenticación y el paso de JSON/SSE siguen en el
  proxy, que permanece agnóstico al modelo y al motor.
- Un dato que el motor no expone se declara en `unavailable`; nunca se inventa.
- El ID público estable del proxy no depende del adaptador.

## Operaciones

| Operación | Método | Contrato |
|---|---|---|
| Salud | `parse_health(status, payload) -> bool` | `health_path` consultado por el llamador. llama.cpp: HTTP 200 en `/health`. Splash y mirai: HTTP 200 y catálogo no vacío en `/v1/models`. |
| Catálogo | `parse_catalog(payload) -> Catalog` | `/v1/models` estilo OpenAI. Entradas con `root` son alias; el modelo activo es la primera entrada sin `root`. Si todas llevaran `root`, se usa la primera (el smoke E2E sigue exigiendo exactamente un activo sin alias). Entradas mal formadas se ignoran. Catálogo vacío → `active_id = None`. |
| Modelo activo y contexto | `parse_runtime(runtime_payload, catalog_payload) -> RuntimeInfo` | llama.cpp usa `/props`; los motores sin `/props` usan solo el catálogo. Catálogo vacío en estos últimos lanza `ValueError`. |
| Errores | `normalize_error(status, payload) -> dict` | Cuerpos con forma OpenAI (`error` objeto) se preservan intactos; otros se envuelven con `type: backend_error`. |
| Inicio | Fuera del adaptador | Los scripts `start-*-bg.sh` registran `BACKEND=<nombre>` en el estado; `get_adapter(nombre)` selecciona el adaptador. |

## `RuntimeInfo`

Campos: `backend`, `source`, `model`, `context`, `slots`, `model_path`,
`build_info` y `unavailable`. `context`, `slots`, `model_path` y `build_info`
son `None` cuando no están disponibles, y su nombre aparece en `unavailable`.
`to_dict()` añade `contract_version`.

## Adaptadores incluidos

| Nombre | Fuente de metadatos | No disponible |
|---|---|---|
| `llama.cpp` | `/props` (+ catálogo como respaldo del nombre) | según payload |
| `splash` | `/v1/models` | `slots`, `model_path`; `context` si el catálogo no lo declara |
| `mirai` | `/v1/models` | `slots`, `model_path`, `build_info`; `context` si no se declara |

## Ollama (implementado, validado y expuesto operativamente)

El contrato v1 está definido, por lo que la integración de Ollama se
consideró (ADR-001 D3: «se considerará después de definir el contrato»):
`OllamaAdapter` está implementado como parser puro (sin I/O, como los demás),
registrado en `ADAPTERS` y validado contra un daemon real (Ollama 0.40.26,
macOS). La ruta soportada es la de consola (`brew install ollama` +
`ollama serve`), no la App de macOS: el repositorio opera motores por
CLI/daemon y no depende de una GUI ni de su ciclo de vida propio (política de
ADR-001 D3). La exposición operativa se implementó y validó: etiqueta de
`/runtime` vía el estado `BACKEND` y `start-ollama-bg.sh` / `make ollama-bg`
con ownership del daemon. El onboarding guiado aún no lo ofrece.

### Fricciones de ADR-001 D3 y cómo las resuelve el adaptador

1. **Modelo activo:** Ollama puede tener varios modelos instalados y cargar
   uno o varios a la vez. La fuente de verdad de lo cargado es
   `GET /api/ps` (`{"models": [{"name", "size", "details", "expires_at", …}]}`).
   El adaptador toma como activo el único modelo cargado; con cero o varios
   cargados, `active_id = None` y el enrutamiento se niega a adivinar (igual
   que el smoke E2E). El catálogo público (`/v1/models`) lista instalados, no
   cargados, por lo que no sirve para seleccionar el activo.
2. **Sin `/props`:** el contexto efectivo se obtiene de la entrada de
   `/api/ps` (`context_length`) y, como respaldo, de `POST /api/show`
   (`model_info` con `<arch>.context_length`; `/api/show` es solo POST — GET
   devuelve 405). Si ninguno está presente, se declara en `unavailable`.
   Salud: `GET /api/version` (HTTP 200 con `version` = daemon vivo).
3. **Ownership:** Ollama posee su biblioteca de modelos (`ollama pull`/`rm`).
   El adaptador y el proxy nunca descargan ni borran modelos ni leen
   `config/models.yaml` para Ollama; la descarga queda bajo control de la
   persona, igual que con `scripts/download-model.sh`.

### Superficie del adaptador (implementada)

- `parse_health(status, payload)` → HTTP 200 con `version` en `/api/version`.
- `parse_catalog(payload, loaded_payload=None)` → `served_ids` de `/v1/models`
  (instalados); `active_id` solo cuando `loaded_payload` (`/api/ps`) trae
  exactamente un modelo (con cero o varios, `None`). El segundo argumento es
  opcional: los adaptadores existentes lo ignoran.
- `parse_runtime(runtime_payload, catalog_payload=None)` → `model` y
  `context` desde `/api/ps` (contexto efectivo); respaldo desde `/api/show`
  (`model_info`); `unavailable` para `slots`/`model_path`/`build_info`, que
  Ollama no expone en esas cargas. Lanza `ValueError` si `/api/ps` no trae
  exactamente un modelo cargado.
- Errores: `normalize_error` del contrato. La capa OpenAI de Ollama emite
  forma OpenAI (incluido SSE compatible con el chat streaming), que se
  conserva intacta; el paso del proxy no cambió (verificado con smoke E2E).

### Checklist de validación (daemon real: Ollama 0.40.26, macOS)

- [x] Instalación y arranque por consola (`brew install ollama` +
      `ollama serve`); el daemon se detuvo tras validar. El modelo de prueba
      `qwen3:0.6b` (522 653 767 B) queda en la biblioteca local de Ollama;
      borrarlo es decisión de la persona.
- [x] Formas reales verificadas: `/api/version`, `/api/tags`, `/v1/models`,
      `/api/ps` (cargado y vacío) y `/api/show` (POST).
- [x] `OllamaAdapter` con parseo defensivo + `unavailable`; 8 pruebas con las
      formas capturadas (`tests/test_adapters.py`).
- [x] E2E proxy→Ollama: smoke pasó (chat JSON + SSE, un modelo activo
      resuelto); `--vision` falló claro (HTTP 400) sobre el modelo de solo
      texto. `smoke.py` aceptó backends sin `/health` (señal de salud por
      catálogo, la misma regla del proxy y de `status.py`).
- [x] Exposición operativa: scripts de arranque y etiqueta de `/runtime`
      implementados y validados.
- [ ] Onboarding guiado (aplazado hasta que el piloto demande un segundo motor).

### Hallazgos de la validación

- `/api/ps` expone el contexto **efectivo** (`context_length`: 32768 para
  qwen3:0.6b), `expires_at` (keep-alive de 5 minutos por defecto) y el
  footprint de runtime (`size`/`size_vram`: ~4.2 GB para un modelo de 522 MB
  con KV f16 a 32K — coherente con el modelo de caché KV medido en el ADR).
- `/v1/models` lista modelos **instalados**, no cargados: nunca selecciona
  el activo por sí solo.
- Limitación preexistente: `/runtime` del proxy etiqueta como `splash` a los
  backends de solo catálogo que llegan por el respaldo de `/props` (también
  afecta a mirai). Conectar Ollama como backend de primera clase forma parte
  de la decisión de exposición, no del contrato.

## Estado de integración

El proxy (`src/server/app.py`) interpreta sus cargas de backend mediante
`get_adapter`: `/runtime` parsea `/props` con el adaptador de llama.cpp (con
respaldo del catálogo para el nombre del modelo); cuando `/props` no existe,
el adaptador de catálogo se selecciona con el `BACKEND` que los scripts de
arranque registran en `logs/server.env` (sin pista o desconocida → splash,
compatibilidad histórica). Splash/mirai reportan por el catálogo OpenAI;
Ollama por `/api/ps` (modelo cargado, bajo demanda: antes de la primera
petición `/runtime` responde 503, que es honesto: nada está cargado).
`_backend_model_catalog` resuelve el modelo activo con `parse_catalog` (el
adaptador por defecto para la forma OpenAI universal). `scripts/status.py`
usa la regla de salud del contrato: catálogo para Splash/mirai y
`/api/version` para Ollama.

Las formas de respuesta de `/runtime` y del catálogo público son contractuales
y no cambiaron con la migración (pruebas de forma en `tests/test_helpers.py`,
red de seguridad completa en la suite existente). El envoltorio de errores del
proxy conserva su normalización propia (incluye `param` y `code` como cadena,
con respaldo de texto crudo); el Lab no consume cargas de backend —solo el
resolvedor de motor—, por lo que allí no hay nada que migrar.

Limitaciones conocidas (documentadas, no bloqueantes): el smoke E2E asume un
único modelo activo (Ollama con varios instalados lo confunde — seguimiento
pendiente); la forma legacy de `/runtime` reporta `slots: 1` para backends de
catálogo; `status.py` no informa la versión de Ollama (no expone build en
`/runtime`). Regresión descubierta y corregida al exponer Ollama:
`get_adapter()` exigía el argumento `name`; el catálogo del proxy lo llamaba
sin argumento → `TypeError` capturado → sin reescritura del ID público al
modelo activo (latente desde la migración: llama.cpp tolera IDs de modelo y
el smoke usa el ID resuelto del backend; Ollama, estricto, la expuso).
Corregida con parámetro opcional por defecto (llama.cpp) + prueba de
regresión.

## Identidad de medición en el proxy Rust

El informe de benchmark v1 añade `identity.source` y `identity.digest`
opcionales. El historial antiguo se puede leer. Para mediciones nuevas el
cliente exige `backend_local: true` en `/v1/server`, un modelo público único
y coincidencia de `backend_model` con el modelo de `/runtime`. El motor y
su compilación deben estar presentes. El proxy publica `identity_source`
para distinguir tres fuentes admitidas.

- `supervisor` vincula la sesión gestionada de llama.cpp con el PID observado
  y la compilación de `/props`. Por sí solo, un protocolo similar a llama.cpp
  en un servidor externo queda como `protocol_hint`.
- `ollama_api` usa la ruta de Ollama indicada por el lanzador clásico en
  `logs/server.env`. Exige un solo modelo en `/api/ps`, su digest y una versión
  de `/api/version`. El modelo debe coincidir con el catálogo del proxy.
- `catalog_v1` admite un motor externo por la ruta de catálogo, sin `/props`.
  El servicio o su adaptador declara un único modelo en `GET /v1/models`
  con la extensión opcional `llm_lan`. Ejemplo de respuesta del motor.

```json
{
  "data": [{
    "id": "modelo-q4",
    "llm_lan": {
      "schema_version": 1,
      "engine": "motor-ejemplo",
      "build": "1.2.3",
      "context": 8192,
      "slots": 1
    }
  }]
}
```

La extensión debe reflejar el proceso activo. Usa cadenas para motor y
compilación, y enteros positivos para contexto y ranuras si se conocen.
El cliente contrasta el catálogo con una segunda lectura a través de
`/runtime`. Ambas proceden del mismo servidor. Esta consistencia no
certifica el binario ni la igualdad de pesos. Una etiqueta heredada de los
registros o una API OpenAI genérica son insuficientes para medir.
