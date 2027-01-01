# ADR-005: Retiro de Python por cobertura funcional y lectores canónicos de `.env`

- **Estado:** Aceptado como criterio de poda; la retirada efectiva de componentes se hace una por una, con evidencia.
- **Ámbito:** frontera Rust/Python tras la consolidación del workspace de Cargo, lectura de `.env`/`server.env`, y destino de `workflows/`.
- **Relación:** [ADR-001](001-engine-platform-assistant.md) (resolución de motor D1, asistente D4), [ADR-004](004-onboarding-fresh-install.md) (onboarding), [ADR-003 (propuesto)](003-product-first-operational-compatibility.md).

## Contexto

Tras centralizar Rust en `rust/` (workspace único), Python y Rust implementan
superficies paralelas con cobertura distinta: el proxy Rust es el
predeterminado pero el Python sigue siendo el fallback (`LLM_LAN_PROXY=python`,
`--reload`); el supervisor Rust solo arranca llama.cpp, mientras que
`splash`/`mirai`/`ollama` se lanzan desde shell; y `src/server/adapters.py`
sigue siendo el único lugar que interpreta `/api/ps` + `/api/show` de Ollama y
las reglas de salud de cada motor. Retirar Python por volumen de código, sin
criterios, rompería esa cobertura.

## D1 — Criterios de retiro de un componente Python

Un componente Python puede retirarse solo cuando se cumplen **todos**:

1. **Paridad funcional verificada en Rust** para cada motor y caso que hoy
   cubre el Python (llama.cpp, splash, mirai, ollama), no solo el caso base.
   La paridad se demuestra con pruebas de contrato equivalentes a las que hoy
   cubren el componente, no con inspección visual.
2. **Paridad de contrato externo**: mismo `schema_version`, mismas rutas,
   mismos estados degradados y mismos errores (401, 503, backend caído). Un
   cambio silencioso en `/runtime` o `/v1/models` es una regresión, aunque el
   código nuevo sea más corto.
3. **Sin dependencia de arranque**: ningún launcher, Makefile ni prueba usa
   el componente Python como ruta predeterminada o única. El fallback debe
   poder eliminarse sin dejar comandos rotos.
4. **Cobertura en la plataforma objetivo**: verificado en macOS Apple Silicon
   **y** en Linux x86_64 (la estructura Rust aún no se ha validado en Linux).
5. **Migración documentada** en la guía de operaciones correspondiente antes
   de borrar el código, para que un instalador que ya usa la vía Python no
   pierda la ruta sin aviso.

Si falta un criterio, el componente se mantiene y se etiqueta como fallback
en la documentación; no se duplica la lógica en Rust «por si acaso».

### Estado actual (punto de partida)

| Componente Python | Retirable hoy | Bloqueo |
|---|---|---|
| `src/server/app.py` (proxy FastAPI) | No | `adapters.py` es la única interpretación de Ollama/Splash; falta paridad demostrada de `/runtime` en los cuatro motores |
| `scripts/console.py` | No | Menú de texto y selección multi-runtime; el supervisor Rust solo cubre llama.cpp |
| `scripts/status.py` | No | Único que reporta resolución de motor (ADR-001 D1) y salud por adaptador |
| `src/lab/` | No | Panel y hardware sin equivalente Rust |
| `scripts/assistant.py` | No | Onboarding ADR-001 D4 / ADR-004, fuera del alcance del CLI Rust |
| `scripts/smoke.py` | No | Único verificador E2E de degradación con restauración del backend |
| `src/server/engine.py` | No | Resolver D1 compartido por shell, consola, Lab y `status.py` |
| `workflows/coding/complete.py` | Sí, retirado | Ver D3 |

## D2 — Lectores canónicos de `.env` y archivos `KEY=value`

La lectura de `.env` estaba duplicada en 10 launchers shell (8 bucles
idénticos y 2 `source` crudos que ejecutaban el archivo como shell) y en 3
lectores Python con semánticas distintas (comentarios ignorados en uno, no en
otro; recorte de comillas en unos, no en otros). Desde esta decisión hay dos
únicos lectores, uno por lenguaje:

- **Shell:** `scripts/load-env.sh::load_env_file <archivo>`. Nunca ejecuta el
  archivo: salta líneas en blanco, comentarios, líneas sin `=` y claves no
  válidas; recorta espacios y una pareja de comillas envolventes; la variable
  ya definida y no vacía en el entorno del llamante gana sobre el archivo;
  un archivo ausente es un no-op.
- **Python:** `src/server/envfile.py::read_env_file <Path>`. Misma
  normalización (comentarios, recorte, comillas); la última entrada gana, que
  es la semántica de diccionario. Usado por `scripts/console.py`,
  `scripts/status.py` y `scripts/smoke.py` (para `logs/server.env`).

`listener-guard.sh` **no** se fusiona con estos lectores ni con
`port-guard.sh`: su responsabilidad es la propiedad y verificación de PID
del oyente, no la lectura de configuración ni la sonda de puerto genérica.

## D3 — `workflows/` retirado

`workflows/coding/complete.py` era un ejemplo de cliente huérfano: sin
referencias, sin pruebas y sin documentación, de la fundación inicial, y ni
siquiera enviaba la clave del proxy. La dirección del producto es evaluar y
medir mediante `llm-lan` y consumir el proxy, no un helper Python de
completado. Se elimina en lugar de integrarlo en `src/`. Quien necesite un
cliente, usa el proxy OpenAI-compatible directamente (ver
`docs/operations.md`).

## D4 — Regla permanente de poda

Toda nueva funcionalidad de consola, proxy, descubrimiento o gestión de
servicios se implementa primero en Rust (ver `MASTER_PROMPT.md`). Python se
conserva solo para integraciones y herramientas que cumplan D1 en su
retirada, y cada duplicación nueva requiere justificar por qué Rust no puede
cubrirla todavía.
