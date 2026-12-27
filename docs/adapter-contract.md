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

## Ollama (considerado; implementación pendiente de validación)

El contrato v1 está definido, por lo que la integración de Ollama puede
considerarse (ADR-001 D3: «se considerará después de definir el contrato»).
La ruta soportada es la de consola (`brew install ollama` + `ollama serve`),
no la App de macOS: el repositorio opera motores por CLI/daemon y no depende
de una GUI ni de su ciclo de vida propio (política de ADR-001 D3). Ollama no
está instalado en las plataformas de referencia; el adaptador se implementará
como parser puro (sin I/O, como los demás) y se registrará en `ADAPTERS` solo
después de validarlo contra un daemon real. Hasta entonces
`get_adapter("ollama")` lanza `KeyError` a propósito, y el onboarding no lo
ofrece.

### Fricciones de ADR-001 D3 y cómo las resuelve el adaptador

1. **Modelo activo:** Ollama puede tener varios modelos instalados y cargar
   uno o varios a la vez. La fuente de verdad de lo cargado es
   `GET /api/ps` (`{"models": [{"name", "size", "details", "expires_at", …}]}`).
   El adaptador toma como activo el único modelo cargado; con cero o varios
   cargados, `active_id = None` y el enrutamiento se niega a adivinar (igual
   que el smoke E2E). El catálogo público (`/v1/models`) lista instalados, no
   cargados, por lo que no sirve para seleccionar el activo.
2. **Sin `/props`:** el contexto se obtiene de `POST /api/show` (clave
   `model_info` con `<arch>.context_length`, o el blob `parameters` con
   `num_ctx`/`context_length`); si ninguno está presente, se declara en
   `unavailable`. Salud: `GET /api/version` (HTTP 200 = daemon vivo).
3. **Ownership:** Ollama posee su biblioteca de modelos (`ollama pull`/`rm`).
   El adaptador y el proxy nunca descargan ni borran modelos ni leen
   `config/models.yaml` para Ollama; la descarga queda bajo control de la
   persona, igual que con `scripts/download-model.sh`.

### Superficie esperada del adaptador (diseño)

- `parse_health(status, payload)` → HTTP 200 en `/api/version`.
- `parse_catalog(payload, loaded_payload=None)` → `served_ids` de `/v1/models`
  (instalados); `active_id` solo cuando `loaded_payload` (`/api/ps`) trae
  exactamente un modelo. El segundo argumento es opcional: los adaptadores
  existentes lo ignoran.
- `parse_runtime(loaded_payload, show_payload)` → `model` desde el nombre en
  `/api/ps`; `context` desde `/api/show` o `None` + `unavailable`.
- Errores: `normalize_error` del contrato. La capa OpenAI de Ollama emite
  forma OpenAI (incluido SSE compatible con el chat streaming), que se
  conserva intacta; el paso del proxy no cambia.

### Checklist de validación (requiere daemon real)

- [ ] Instalar y arrancar Ollama (`brew install ollama` + `ollama serve`):
      decisión de la persona; el repositorio no instala motores.
- [ ] `ollama pull` de un modelo pequeño con sesión propia; confirmar nombres
      y tamaños reales antes de fijarlos en cualquier registro.
- [ ] Verificar las formas reales de `/api/ps`, `/api/show`, `/v1/models` y
      `/api/version` contra el daemon y ajustar el parser a lo observado
      (parseo defensivo + `unavailable` para lo no expuesto).
- [ ] Probar con el proxy (ruta `/runtime` y enrutamiento de modelos) y
      `make smoke`, incluido el fallo claro de `--vision` si el modelo no
      anuncia visión.
- [ ] Registrar en `ADAPTERS`, retirar el `KeyError` documentado y decidir si
      entra en el onboarding (el ADR exige las tres fricciones resueltas).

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
