# ADR-001: Resolución del motor, plataformas y asistente de configuración

- **Estado:** Aceptado e implementado (criterios de aceptación marcados abajo); las adendas registran la evidencia posterior
- **Fecha:** 2026-12-24
- **Ámbito:** instalación local, selección de motor y onboarding

## Contexto

El proxy de LLM LAN Server ya ofrece un contrato OpenAI compatible y puede reenviar
solicitudes al modelo activo sin acoplar al cliente con un backend particular.
La instalación todavía no aprovecha esa separación: `scripts/setup.sh` compila
llama.cpp desde el código fuente aunque haya una instalación utilizable de
Homebrew, `PATH` o un binario local configurado. La detección de hardware tiene
ramas para macOS y Linux, pero no hay una política publicada para Windows.

Tampoco existe un asistente de onboarding que conecte la detección, el perfil
recomendado, el registro de modelos, la disponibilidad de archivos y el primer
arranque. La edición actual ya incluye `scripts/download-model.sh`; su contrato
específico debe formar parte del onboarding y mantenerse explícito. El
recomendador usa el esquema `hardware.json` v1, que no debe ampliarse con
campos de aplicación como roles de modelos.

El asistente `setup-guide` necesita un modelo pequeño. Gemma 3 1B es adecuado
como candidato de texto y el perfil de 8 GiB debe reservar memoria al sistema.
Hay una incompatibilidad funcional que debe quedar explícita: **Gemma 3 1B no
admite visión**. La documentación de llama.cpp lo señala para la familia Gemma
3; la entrada 1B no debe declarar `vision: true` ni `mmproj`. Si el onboarding
necesita interpretar capturas de pantalla, debe ofrecer un modelo Gemma 3 4B o
superior como opción visual separada, con su proyector emparejado.

Este ADR fija el orden de resolución, el soporte de plataformas y la interfaz
del asistente para que la implementación pueda avanzar sin cambiar el proxy.

## D1 — Resolver el motor instalado antes de compilar

Se implementará un resolvedor compartido para `setup.sh` y
`start-server.sh`. La prioridad será:

1. `LLAMA_CPP_PATH` del entorno.
2. `llama_cpp_path` del modelo activo en el registro local.
3. `llama-server` encontrado en `PATH` (incluye Homebrew).
4. Binario local `llama.cpp/build/bin/llama-server`.
5. Compilar como último recurso, solo cuando la instalación lo solicite o no
   encuentre una opción utilizable.

El resolvedor verificará que la ruta sea ejecutable y devolverá la ruta, la
fuente de resolución (`env`, `registry`, `path`, `local-build` o `build`) y una
explicación legible. `setup.sh` no compilará si ya hay un binario válido.
`start-server.sh` consumirá el mismo resultado, sin repetir reglas Bash.

`status.py` y el Lab mostrarán el motor encontrado, la ruta y el motivo de
selección. Si no hay un motor disponible, mostrarán el siguiente paso concreto
(instalar con el gestor de plataforma, indicar una ruta o habilitar compilación)
en lugar de informar solamente que el binario falta.

## D2 — Matriz de plataformas

| Plataforma | Ruta soportada en v1 | Política |
| --- | --- | --- |
| macOS | Homebrew | Usar la botella de `llama.cpp` como primera opción; el objetivo de instalación es aproximadamente 1–2 minutos cuando la botella está disponible. Resolver `llama-server` desde `PATH`. Compilar localmente solo como último recurso. |
| Linux CPU | Build local | Compilar `llama-server` con CMake y configuración CPU por defecto. Mantener el build pequeño y sin dependencias CUDA. |
| Linux NVIDIA | CUDA opt-in | Activar CUDA solo por configuración explícita, con requisitos de toolkit y arquitectura documentados. Como alternativa de instalación se puede documentar `server-cuda` en Docker; no será requisito para CPU. |
| Windows | WSL2 | Documentar WSL2 como ruta soportada. El backend y los scripts de servicio se ejecutan dentro de Linux. Windows nativo queda fuera de v1. |

El soporte nativo de Windows se difiere. Antes de incorporarlo habrá que:

- Añadir una rama de detección Windows en `src/lab/hardware.py`.
- Sustituir la gestión de PID basada en herramientas Unix por consultas
  comprobables con `Get-NetTCPConnection` y una validación del proceso dueño.
- Leer RAM desde APIs de Windows en el recomendador Rust, sin depender de
  `/proc/meminfo` ni `sysctl`.
- Ofrecer una alternativa a `make`, o documentar e implementar una capa de
  comandos equivalente para PowerShell.
- Revisar los scripts de setup, inicio, apagado y descarga en una instalación
  Windows limpia.

## D3 — Motores opcionales detrás del contrato de adaptador

llama.cpp será el motor base en v1. Splash y mirai/uzu podrán seguir usándose
cuando estén instalados, pero su soporte no cambia el contrato público del
proxy.

Política de operación en v1: todos los motores se operan por consola (CLI más
su daemon/servicio), sin dependencia de aplicaciones de escritorio. En macOS
esto excluye la App de Ollama (`Ollama.app`, con daemon y ciclo de vida
propios) como ruta soportada o requisito: la ruta es `brew install` + comandos
(`ollama serve`, `ollama pull`, `ollama ps`). El setup reproducible del
repositorio vive en scripts Bash/Python y no puede depender de una GUI. Si una
persona ya usa la App, la CLI sigue siendo la superficie que consume el
repositorio.

Ollama se considerará después de definir en `docs/ROADMAP.md` y en código el
contrato de adaptador: resolución de modelo activo, inicio y salud, catálogo,
contexto y formato de errores. La integración deberá resolver estas fricciones
antes de exponerse en el onboarding:

- Ollama puede tener varios modelos instalados; el contrato debe identificar
  cuál está cargado y cómo seleccionar uno sin alterar el ID estable del proxy.
- No implementa el endpoint `/props` de llama.cpp; el adaptador debe obtener
  contexto y metadatos de otra fuente o declarar explícitamente que no están
  disponibles.
- Tiene su propio registro y ciclo de vida de modelos; no se debe fingir que
  usa directamente `config/models.yaml` ni mezclar descargas sin una regla de
  ownership clara.

Se descartan para v1:

- **vLLM:** su ruta óptima es CUDA/Linux y eleva los requisitos de instalación
  y memoria del servicio para los perfiles de 8–16 GiB que prioriza esta
  fundación.
- **SGLang:** añade una pila de serving orientada a GPUs y concurrencia de
  servidor que no aporta al primer onboarding local de bajo consumo.
- **LM Studio:** es una aplicación de escritorio con su propio ciclo de vida y
  configuración; su API local podrá adaptarse después, pero no será dependencia
  del setup reproducible del repositorio.
- **candle:** es una biblioteca/framework, no un motor HTTP intercambiable ya
  integrado. Requeriría implementar y mantener un servidor y compatibilidad de
  modelos antes de poder cumplir el contrato.

## D4 — Asistente Gemma y onboarding

### Presupuesto de memoria

`Gemma 3 1B IT` se propone como asistente de onboarding de texto, cuantizado a
4 bits y con contexto de 4K. Es un presupuesto de trabajo inicial, no una
medición certificada; se debe registrar el tamaño real del archivo descargado
y medir RSS, KV cache y pico de carga en macOS y Linux.

| Componente, modelo 1B Q4 y contexto 4K | Estimación inicial |
| --- | ---: |
| Pesos cuantizados | 0.7–1.0 GiB |
| Runtime y buffers de carga | 0.6–0.9 GiB |
| KV cache y margen de ejecución | 0.4–0.6 GiB |
| **Uso estimado del asistente** | **1.7–2.5 GiB** |
| Reserva del sistema en el perfil de 8 GiB | 2.5 GiB |

El objetivo nominal de onboarding será alrededor de **2.0–2.5 GiB** para el
asistente en el perfil de 8 GiB. El perfil debe mantener además la reserva de
2.5 GiB para el sistema; no debe sumar la reserva como si fuera memoria del
modelo. Si los pesos o el consumo real exceden el presupuesto, el asistente
debe advertirlo y permitir continuar solo tras presentar la estimación.

### Registro YAML

La entrada de texto propuesta agrega `role: setup` para que el futuro asistente
pueda encontrar su modelo sin alterar `profiles/hardware.json` ni su esquema
v1. Los nombres de artefacto son objetivos de configuración: antes de descargar
se toman de las variantes GGUF verificadas: Gemma 3 1B Q4_K_M (`806 MB`),
Gemma 3 4B Q4_K_M (`2.49 GB`) y su proyector F16 (`851 MB`). Al descargar se
confirmarán de nuevo el nombre y tamaño exactos en Hugging Face.

```yaml
models:
  gemma-3-1b-it-setup:
    role: setup
    runtime: llama.cpp
    path: models/gemma-3-1b-it-Q4_K_M.gguf
    alias: gemma-3-1b-it-setup
    source: ggml-org/gemma-3-1b-it-GGUF
    quantization: Q4_K_M
    description: "Asistente de onboarding de texto; perfil ligero"
    vision: false
    ctx_size: 4096
    context_profile: context-4k
    output_tokens: 512
    reasoning: false
    tags: [setup, onboarding, text, low-memory]
```

Si se ofrece una guía basada en capturas, será un registro separado y opcional.
Gemma 3 4B o superior sí puede procesar imágenes y necesita un `mmproj` que
corresponda a la misma arquitectura. La entrada no forma parte del perfil
predeterminado de 8 GiB ni de `hardware.json` v1:

```yaml
  gemma-3-4b-it-setup-vision:
    role: setup
    runtime: llama.cpp
    path: models/gemma-3-4b-it-Q4_K_M.gguf
    mmproj: models/gemma-3-4b-mmproj-f16.gguf
    alias: gemma-3-4b-it-setup-vision
    source: ggml-org/gemma-3-4b-it-GGUF
    quantization: Q4_K_M
    description: "Guía visual opcional; modelo y proyector emparejados"
    vision: true
    ctx_size: 8192
    context_profile: context-8k
    output_tokens: 512
    reasoning: false
    tags: [setup, onboarding, vision]
```

No se debe copiar `vision: true` ni `mmproj` a la entrada 1B. En Gemma 3, el
presupuesto visual de referencia es 256 tokens por imagen; el procesamiento de
alta resolución puede usar crops adicionales y elevar el costo. La versión
1B tiene contexto de 32K y no admite imágenes; los tamaños 4B y superiores
ofrecen contexto más largo y capacidades visuales. `llama.cpp` debe incluir
soporte multimodal reciente (MTMD) para cargar el proyector y servir imágenes.
El asistente debe validar el build antes de ofrecer la opción visual y hacer
fallar de forma clara si el modelo no anuncia soporte de imagen.

Gemma usa las condiciones de uso de Google, no una licencia Apache o MIT. El
onboarding debe enlazar los términos, avisar que el acceso en Hugging Face puede
requerir aceptar la licencia y no automatizar esa aceptación. La persona
descarga los artefactos con su propia sesión y credenciales.

La detección de visión debe validarse por variante, usando `architectures`,
`model_type`, tags específicos del modelo y soporte MTMD del build. No se debe
inferir la capacidad a partir del README de la familia o del repositorio GGUF:
el README común puede llamar “multimodales” a todos los Gemma 3 aunque 1B sea
solo texto.

`context_profile` es una ayuda de selección interactiva de `console.py`; no es
una ruta de aplicación del backend. El arranque efectivo usa `ctx_size` y el
override explícito `CONTEXT_PROFILE`. El asistente escribirá ambos valores de
forma coherente, pero no asumirá que `context_profile` configura el servidor.

### Brechas de código que el onboarding debe cerrar

1. `list_available_models()` valida el archivo principal y `ple_file`, pero no
   valida `mmproj`. Debe excluir el modelo visual cuando falte el proyector o
   esté vacío.
2. `get_model_config()` convierte rutas a absolutas para `path`, `draft_model`
   y `ple_file`, pero no para `mmproj`. Debe resolver esa ruta con la misma
   regla y raíz del repositorio.
3. El QA encontró `scripts/download-model.sh` ausente. El repo actual ya tiene
   el contrato explícito
   `bash scripts/download-model.sh <hugging-face-repo> <filename>` y ahora
   agrega un tercer argumento opcional de nombre destino:
   `[destination-name]`. El asistente usará ese nombre para evitar colisiones
   de archivos `mmproj-model-f16.gguf`, comprobará el archivo no vacío y
   actualizará la ruta local sin adivinar nombres.
4. El QA encontró que `status.py` podía ocultar un HTTP 401 y caer al modelo
   configurado. El estado actual ya informa el 401; se debe conservar esa
   conducta y cubrirla con una prueba de regresión para que nunca presente el
   fallback como modelo activo.

### Flujo paso a paso

1. `assistant.py` detecta plataforma, RAM, GPU y disponibilidad de Rust, Python,
   Make, Homebrew/CMake y los motores. Muestra qué datos detectó y cuáles no.
2. El resolvedor D1 encuentra el binario existente e informa ruta y origen.
   Si no hay motor, el asistente presenta la opción de instalación de D2 y no
   compila silenciosamente.
3. El asistente presenta el perfil calculado, la reserva del sistema y el
   presupuesto del modelo. Para 8 GiB recomienda Gemma 3 1B de texto; la opción
   visual 4B aparece separada con su costo mayor.
4. Explica los términos Gemma y el acceso HF. Espera a que la persona acepte y
   descargue con la CLI HF; no guarda tokens ni acepta condiciones por cuenta
   del usuario.
5. Comprueba que el GGUF sea un archivo no vacío. Para visión descarga el
   proyector del mismo repo usando nombre destino explícito, por ejemplo:
   `bash scripts/download-model.sh ggml-org/gemma-3-4b-it-GGUF mmproj-model-f16.gguf gemma-3-4b-mmproj-f16.gguf`.
   Luego valida que `mmproj` sea no vacío y que su arquitectura coincida con el
   GGUF.
6. Escribe o actualiza únicamente la entrada `setup-guide` en el registro local
   ignorado. Hace backup antes de modificar, conserva los demás modelos y no
   sobrescribe rutas o configuraciones existentes sin confirmación.
7. Arranca el backend en loopback, consulta `/health` y `/v1/models`, y muestra
   el endpoint para conectar un cliente. No activa LAN ni escribe credenciales.
8. Si falla un paso, conserva el estado anterior y muestra una acción concreta
   de recuperación; no anuncia como cargado un modelo que solo está en YAML.

### Diseño de `assistant.py`

`scripts/assistant.py` será una CLI guiada y reutilizará funciones existentes,
no tendrá su propio resolvedor ni parseará YAML de forma paralela. Se dividirá
en funciones pequeñas para `detect_environment`, `resolve_engine`,
`choose_setup_model`, `check_model_files`, `update_local_registry`,
`start_and_check_backend` y `render_summary`. Cada etapa devuelve un resultado
estructurado con `status`, `details` y `next_action` para permitir pruebas sin
un backend activo.

La interfaz inicial será texto en terminal. El flujo será idempotente: repetir
el asistente no duplicará entradas ni descargará archivos nuevamente si ya
están presentes. El asistente podrá ofrecer comandos `hf download`, pero la
persona conservará el control de la descarga, la aceptación de licencia y la
selección del archivo. Los errores HTTP del proxy, incluidos 401, se mostrarán
sin reemplazarlos por valores de configuración.

## Criterios de aceptación

- [x] `setup.sh` y `start-server.sh` usan el mismo resolvedor y respetan el
  orden D1; `status.py` y Lab informan ruta, fuente y motivo.
- [x] En macOS, el setup encuentra primero la instalación Homebrew; en Linux
  CPU no activa CUDA y el build CUDA solo se realiza por opt-in.
- [x] La documentación de Windows prescribe WSL2 para v1 y lista el trabajo
  nativo diferido de D2.
- [x] Ningún motor opcional se presenta como soportado antes del contrato de
  adaptador; Ollama documenta sus tres fricciones de D3.
- [x] Gemma 3 1B se registra como `role: setup`, texto y sin `mmproj`; la opción
  visual usa 4B+ con `vision: true` y proyector emparejado, fuera de
  `hardware.json` v1.
- [x] `list_available_models()` y `get_model_config()` validan y absolutizan
  `mmproj`; el downloader admite nombre destino opcional, no sobrescribe un
  archivo existente y verifica el archivo descargado.
- [x] `assistant.py` implementa el flujo D4 de forma idempotente, no acepta
  licencias ni expone LAN, y verifica salud/catálogo antes de confirmar éxito.
- [x] Las pruebas cubren resolvedor y motivo, perfiles pequeños, archivos de
  modelo/proyector vacíos o ausentes, 401 sin fallback y un onboarding simulado
  sin descargar pesos ni arrancar un motor real.

## Consecuencias

### Positivas

- La instalación deja de recompilar llama.cpp cuando ya hay un binario usable.
- macOS y Linux tienen un primer camino de instalación claro; Windows cuenta
  con una ruta práctica mediante WSL2 sin fingir soporte nativo.
- Un modelo pequeño hace viable el onboarding en 8 GiB y no cambia el esquema
  v1 del recomendador.
- La frontera de adaptadores mantiene el proxy estable mientras se evalúan
  motores adicionales.

### Negativas

- Homebrew, CMake, CUDA, Docker y WSL2 tienen ciclos de instalación distintos;
  el resolvedor y la documentación deberán mantener esas ramas.
- Gemma 3 1B no puede guiar con imágenes. La opción visual Gemma 3 4B requiere
  más memoria, dos artefactos y un build multimodal compatible.
- El asistente agrega dependencias de mantenimiento en YAML, descargas y
  preflight, además del CLI.

### Riesgos y mitigaciones

- **Tamaño y nombres de artefactos:** verificar en Hugging Face los GGUF y
  `mmproj` reales durante la descarga, aun con referencias ya comprobadas de
  806 MB, 2.49 GB y 851 MB. Mantener el comando con repositorio, filename y
  nombre destino explícitos y reportar el tamaño resultante. No asumir que el
  tamaño nominal del archivo equivale al footprint cargado.
- **Licencia Gemma:** enlazar y mostrar los términos de Google, explicar que HF
  puede exigir aceptación y mantener esa decisión bajo control de la persona.
- **Memoria:** tratar 2.0–2.5 GiB como objetivo inicial, medir pico de carga y
  ajustar contexto, KV cache y buffers antes de presentarlo como margen validado.
- **Resolución ambigua:** registrar siempre la fuente del binario y usar el
  mismo resolvedor en setup, arranque y diagnóstico.
- **401 y estados stale:** mostrar autenticación fallida como tal, nunca como
  runtime/modelo configurado ni como modelo realmente cargado.

## Referencias técnicas

- [Gemma 3 1B en Hugging Face](https://huggingface.co/google/gemma-3-1b-it):
  condiciones de acceso y ficha del modelo.
- [Gemma 3: soporte visual y tamaños](https://ai.google.dev/gemma/docs/core/gemma_library):
  el soporte de imagen comienza en 4B.
- [Documentación multimodal de llama.cpp](https://github.com/ggml-org/llama.cpp/blob/master/tools/mtmd/README.md):
  emparejamiento de modelos y proyectores; indica que Gemma 3 1B no tiene visión.
- [Informe técnico de Gemma 3](https://storage.googleapis.com/deepmind-media/gemma/Gemma3Report.pdf):
  contexto 32K para 1B y representación visual de referencia.

## Adenda: mediciones v0.3 (macOS)

Mediciones con `scripts/measure-memory.py` en Apple M4 Max, llama.cpp 1.2.0
(b13368) con Metal y caché q8_0+flash-attn, en un puerto de prueba (el
backend por defecto no se tocó):

| Modelo | Archivo | Contexto | Pico RSS del proceso |
| --- | ---: | ---: | ---: |
| Gemma 3 1B IT Q4_K_M | 806 058 240 B (0.75 GiB) | 4096 | 0.93 GiB |
| Qwen3-4B Q4_K_M | 2 497 280 256 B (2.33 GiB) | 4096 | 2.79 GiB |
| Qwen3-4B Q4_K_M | 2 497 280 256 B (2.33 GiB) | 8192 | 3.09 GiB |
| Qwen3-4B Q4_K_M | 2 497 280 256 B (2.33 GiB) | 16384 | 3.69 GiB |

- La caché KV q8_0 es lineal hasta 16K tokens: cada bloque de 4K añade
  ≈0.30 GiB al RSS pico, y la corrida de 16K (3.69 GiB) coincide con la
  predicción 2.33 + 0.16 + 4×0.30. Esto valida el método de captura y los
  tamaños de archivo confirmados en Hugging Face, que coinciden con los
  objetivos de este ADR.
- El RSS del proceso no captura por completo las asignaciones de Metal en
  memoria unificada: el pico medido de Gemma 3 1B (0.93 GiB) es una cota del
  footprint del proceso, no del uso total del sistema. El presupuesto de la
  tabla (1.7–2.5 GiB) se conserva como estimación conservadora hasta medir el
  footprint total en macOS y Linux.
- `profiles/hardware.json` (esquema v1; solo se ajustaron valores, no el
  esquema) fijó `weights_gib` al tamaño real del archivo y `kv_cache_gib` a lo
  medido con ~33% de margen para qwen3-4b-q4km; `runtime_overhead_gib` se
  mantiene conservador porque RSS no aísla las asignaciones de GPU.
- Flujo de onboarding verificado de extremo a extremo en esta plataforma
  (asistente → descarga explícita → registro con backup → arranque loopback →
  `/health` y `/v1/models`), incluido el humo E2E con proxy y el fallo claro
  de `smoke --vision` sobre el modelo de solo texto. Las corridas en Linux y
  con más modelos quedan pendientes (ítem v0.3 del ROADMAP).

## Adenda: adaptador Ollama (v0.3)

Tras definir el contrato v1, `OllamaAdapter` se implementó y validó contra un
daemon real (Ollama 0.40.26, macOS). Las tres fricciones de D3 quedaron
resueltas a nivel de adaptador: el modelo activo sale de `/api/ps` (con
negativa a adivinar si hay cero o varios modelos cargados), el contexto
efectivo de `/api/ps`/`/api/show` (POST-only), y la ownership queda en la
biblioteca de Ollama (`ollama pull`/`rm`; el repositorio nunca descarga ni
borra). El E2E proxy→Ollama pasó (chat JSON + SSE; `smoke.py` ahora acepta
backends sin `/health` con la regla de salud por catálogo) y `--vision`
falló claro (HTTP 400) sobre el modelo de solo texto. La exposición operativa (`start-ollama-bg.sh`, `make ollama-bg`, etiqueta de
`/runtime`) se implementó y validó después; el onboarding sigue aplazado.
La operación es por consola (CLI + daemon), sin dependencia de la App de macOS.
