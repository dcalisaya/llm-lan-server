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

## Compatibilidad con la API de Ollama

Ollama gestiona su biblioteca y decide cuándo cargar y liberar modelos.
Se conserva el adaptador para clientes existentes. El lanzador clásico
`make ollama-bg` permanece disponible de forma explícita por compatibilidad.
La aplicación de escritorio y su ciclo de vida quedan bajo control del usuario.

El adaptador consulta la salud mediante `/api/version` y el modelo activo
mediante `/api/ps`. Requiere una sola entrada cargada. El catálogo de
instalados por sí solo no identifica el modelo en uso. La respuesta de
`/runtime` sigue disponible para consumidores de la API. La fuente
`ollama_api` queda fuera de la medición de motores.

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

El smoke clásico presupone un único modelo activo. El valor heredado
`slots: 1` de los adaptadores de catálogo en Python no demuestra que se
haya observado la concurrencia real.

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
- `splash_status_v9` requiere `BACKEND=splash` en `logs/server.env`, un
  único modelo con `owned_by=splash` y un `/status` de esquema 9 con
  `ready=true`. El proxy contrasta la ventana del catálogo con
  `maximum_context_tokens`, obtiene la concurrencia de
  `memory_plan.budget.concurrent_requests` y usa `identity.cache.build_id`
  como identificador de compilación. Es una identidad de caché declarada
  por el motor. Registra también la versión comercial por separado.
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
