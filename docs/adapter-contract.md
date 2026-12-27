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

## Ollama (no incluido)

Se mantiene fuera hasta resolver las fricciones de ADR-001 D3. Con este
contrato, un adaptador futuro debe:

1. **Modelo activo:** identificar el modelo cargado (p. ej. vía `/api/ps`) y
   mapearlo al ID público estable sin alterar el catálogo.
2. **Sin `/props`:** obtener contexto de otra fuente o declararlo en
   `unavailable`.
3. **Ownership:** documentar quién descarga y borra modelos; no fingir que usa
   `config/models.yaml`.

`get_adapter("ollama")` lanza `KeyError` a propósito.

## Estado de integración

El proxy (`src/server/app.py`) interpreta sus cargas de backend mediante
`get_adapter`: `/runtime` parsea `/props` con el adaptador de llama.cpp (con
respaldo del catálogo para el nombre del modelo) y la ruta de Splash/mirai con
el adaptador de catálogo; `_backend_model_catalog` resuelve el modelo activo
con `parse_catalog`. `scripts/status.py` usa la regla de salud del contrato
para el respaldo de catálogo de Splash/mirai.

Las formas de respuesta de `/runtime` y del catálogo público son contractuales
y no cambiaron con la migración (pruebas de forma en `tests/test_helpers.py`,
red de seguridad completa en la suite existente). El envoltorio de errores del
proxy conserva su normalización propia (incluye `param` y `code` como cadena,
con respaldo de texto crudo); el Lab no consume cargas de backend —solo el
resolvedor de motor—, por lo que allí no hay nada que migrar.
