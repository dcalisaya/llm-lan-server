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

1. **Paridad funcional verificada en Rust** para el núcleo (llama.cpp y
   los motores OpenAI-compatibles de catálogo splash/mirai), no solo el
   caso base. **Ollama queda fuera de este criterio** (ver D1.1).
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
| `src/server/app.py` (proxy FastAPI) | No | Falta paridad demostrada de `/runtime` en los motores del núcleo (llama.cpp, splash, mirai); la paridad de Ollama condiciona solo `adapters.py`, ver D1.1 |
| `scripts/console.py` | No | Menú de texto y selección multi-runtime; el supervisor Rust solo cubre llama.cpp |
| `scripts/status.py` | No | Único que reporta resolución de motor (ADR-001 D1) y salud por adaptador |
| `src/lab/` | No | Panel y hardware sin equivalente Rust |
| `scripts/assistant.py` | No | Onboarding ADR-001 D4 / ADR-004, fuera del alcance del CLI Rust |
| `scripts/smoke.py` | No | Único verificador E2E de degradación con restauración del backend |
| `src/server/engine.py` | No | Resolver D1 compartido por shell, consola, Lab y `status.py` |
| `workflows/coding/complete.py` | Sí, retirado | Ver D3 |

### D1.1 — Ollama es compatibilidad externa, no núcleo

Ollama gestiona su propia biblioteca de modelos y ciclo de vida (descargas,
`ollama serve`, retención); llm-lan solo lo **consulta** a través de la
API externa (`/api/ps`, `/api/show`) y lo expone en el catálogo. Por tanto:

- Ningún componente del núcleo (supervisor, proxy, descubrimiento,
  benchmark, recomendador) se bloquea, ni se retrasa su retirada de Python,
  por la paridad de Ollama.
- La paridad de Ollama se registra por separado y solo condiciona la
  retirada de `src/server/adapters.py` y de la ruta `LLM_LAN_PROXY=python`.
- El supervisor Rust no debe adquirir el ciclo de vida de Ollama; su
  integración se mantiene como lectura externa, con su estado degradado
  explícito, y su arranque sigue siendo responsabilidad de `ollama`.

## D2 — Contrato común de lectura de `.env` y archivos `KEY=value`

La lectura de `.env` estaba duplicada en 10 launchers shell (8 bucles
idénticos y 2 `source` crudos que ejecutaban el archivo como shell) y en 3
lectores Python con semánticas distintas (comentarios ignorados en uno, no en
otro; recorte de comillas en unos, no en otros). Los tres lenguajes
implementan ahora **el mismo contrato**, verificado contra el fixture
compartido `tests/fixtures/env_conformance.json`:

| Aspecto | Regla |
|---|---|
| Blancos, comentarios y sin `=` | Se ignoran (comentario: primer carácter no blanco `#`) |
| Clave | Se recorta; debe ser identificador `[A-Za-z_][A-Za-z0-9_]*`, si no se ignora |
| Valor | Se recorta; se quita **exactamente una** pareja coincidente de comillas; pares desiguales o anidados conservan el resto |
| Duplicados | Gana la **última** ocurrencia |
| Vacío | `KEY=` produce `""` |
| Precedencia | Un valor externo **no vacío** gana al archivo; un valor externo vacío cuenta como no definido |
| Ejecución | El archivo solo se parsea, nunca se ejecuta |

Implementaciones: `scripts/load-env.sh::load_env_file` (Shell),
`src/server/envfile.py::parse_env_text`/`read_env_file` (Python, usado
también por `console.py`, `status.py` y `smoke.py`) y
`rust/console/src/local.rs::parse_env` (Rust). El parseo es puro en los
tres; la precedencia del entorno se aplica en la capa que carga
(`inject_env_file`, `load_env_file` y el filtro `!s.is_empty()` en cada
`env::var` Rust). `python-dotenv` se eliminó: `config.py`, `engine.py` y
`assistant.py` usan el lector canónico.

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
