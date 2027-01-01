# Operaciones

## Preparar

El punto de entrada recomendado tras clonar y revisar el código es `bash scripts/install.sh` ([ADR-004](adr/004-onboarding-fresh-install.md)): su preflight es de solo lectura y corre antes de cualquier cambio. `--check` solo diagnostica; `--proxy-only` prepara solo la base. Los comandos siguientes son las alternativas manuales. No confundir preparación del entorno o salud del backend con servicio completo verificado.

Ejecuta `make setup-local` para crear el entorno Python y una copia local de `config/models.yaml.example`. Instala Rust/Cargo para el recomendador. Descarga un archivo concreto del repositorio del modelo con:

```sh
bash scripts/download-model.sh <hugging-face-repo> <filename> [destination-name]
```

El script requiere la CLI `hf` (`python3 -m pip install -U huggingface_hub`). Revisa la procedencia y declara la ruta exacta en el registro ignorado. La primera ejecución de un motor puede ocupar memoria y almacenamiento importantes.

Para la instalación completa con motor de inferencia usa `make setup` (`scripts/setup.sh`). El asistente guiado de onboarding (`python scripts/assistant.py`) conecta detección de hardware, motor, descarga y primer arranque; ver la sección «Asistente de configuración».

## Motores: resolución del binario

`scripts/setup.sh`, `scripts/start-server.sh`, `scripts/status.py` y el Lab comparten un único resolvedor (`src/server/engine.py`, ADR-001 D1). El orden de prioridad es:

1. `LLAMA_CPP_PATH` del entorno (o de `.env`).
2. `llama_cpp_path` del modelo activo en el registro local (`config/models.yaml`).
3. `llama-server` encontrado en `PATH` (incluye Homebrew).
4. Binario local `llama.cpp/build/bin/llama-server` del repositorio.
5. Compilar desde el código fuente, solo como último recurso.

`setup.sh` no compila si ya existe un binario utilizable; imprime la fuente y la ruta elegidas. Para forzar una compilación local a pesar de ello, ejecuta `bash scripts/setup.sh --build`. El resolvedor verifica que la ruta sea ejecutable y reporta la fuente (`env`, `registry`, `path`, `local-build`) y el motivo; si ninguna fuente funciona, indica el siguiente paso concreto en lugar de fallar con «binario faltante». `status.py` y el Lab muestran la misma información.

`make setup-local` prepara el proxy y el registro sin compilar nada.

Los launchers shell leen `.env` con un único lector (`scripts/load-env.sh::load_env_file`, que nunca ejecuta el archivo y no sobrescribe variables ya definidas y no vacías); los scripts Python usan `src/server/envfile.py::read_env_file`. La frontera Rust/Python y los criterios para retirar componentes Python están en [ADR-005](adr/005-python-retirement-and-canonical-readers.md).

## Plataformas admitidas

| Plataforma | Ruta soportada en v1 | Política |
| --- | --- | --- |
| macOS (Apple Silicon) | Homebrew | `brew install llama.cpp` como primera opción; el resolvedor encuentra `llama-server` en `PATH`. Compilar localmente solo como último recurso (`scripts/setup.sh --build`). |
| Linux CPU | Build local | `scripts/setup.sh` compila `llama-server` con CMake y configuración CPU por defecto, sin dependencias CUDA. |
| Linux NVIDIA | CUDA opt-in | CUDA solo por configuración explícita: `GGML_CUDA=ON` y, si hace falta, `CMAKE_CUDA_ARCHITECTURES`, `CUDA_COMPILER` y `CUDA_TOOLKIT_ROOT` en `.env`. Requiere toolkit de CUDA instalado; no es requisito para CPU. |
| Windows | WSL2 | Ver «Windows con WSL2» abajo. Windows nativo queda fuera de v1. |

### Windows con WSL2

En v1, Windows se soporta dentro de WSL2: el backend, los scripts de servicio y el proxy se ejecutan dentro de Linux. Pasos:

1. Instala WSL2 con Ubuntu: `wsl --install -d Ubuntu` (PowerShell como administrador).
2. Dentro de Ubuntu, instala las dependencias: `sudo apt update && sudo apt install -y build-essential cmake git python3 python3-venv python3-pip curl`.
3. Clona el repositorio dentro del sistema de archivos Linux (no en `/mnt/c/`) y ejecuta `make setup-local`.
4. Para el motor: `brew install llama.cpp` si instalas Homebrew para Linux, o `bash scripts/setup.sh` para compilar.

Los comandos `make` del repositorio funcionan dentro de WSL2. Fuera de WSL2 (PowerShell nativo) no hay soporte en v1: no hay `make`, ni `lsof`/`sysctl`, y la detección de RAM/GPU del recomendador depende de `/proc/meminfo` o `sysctl`.

### Trabajo nativo de Windows (diferido)

Antes de incorporar Windows nativo hará falta (ADR-001 D2):

- Añadir una rama de detección Windows en `src/lab/hardware.py`.
- Sustituir la gestión de PID basada en herramientas Unix por consultas con `Get-NetTCPConnection` y validación del proceso dueño.
- Leer RAM desde APIs de Windows en el recomendador Rust, sin depender de `/proc/meminfo` ni `sysctl`.
- Ofrecer una alternativa a `make`, o documentar e implementar una capa de comandos equivalente para PowerShell.
- Revisar los scripts de setup, inicio, apagado y descarga en una instalación Windows limpia.

## Motores opcionales

llama.cpp es el motor base en v1. Splash y mirai/uzu pueden seguir usándose cuando estén instalados en Apple Silicon, pero su soporte no cambia el contrato público del proxy.

El flujo de evaluación prioriza motores que permiten identificar la variante
y controlar la configuración de ejecución. Ollama queda como
[API externa de compatibilidad](adapter-contract.md#compatibilidad-con-la-api-de-ollama).
Los informes anteriores siguen disponibles en `benchmark --history`. Se
excluyen del perfil y de ambas comparaciones.

Se descartan para v1: **vLLM** (su ruta óptima es CUDA/Linux y eleva los requisitos de instalación para los perfiles de 8–16 GiB), **SGLang** (pila de serving orientada a GPUs que no aporta al onboarding local de bajo consumo), **LM Studio** (aplicación de escritorio con ciclo de vida propio; incumple la política de consola) y **candle** (biblioteca, no motor HTTP intercambiable).

## Versiones de drivers y motores

La orientación de versiones es documentación, no automatización: el recomendador no consulta APIs de versiones y el Lab distingue datos detectados de supuestos (`provenance`).

- **llama.cpp (motor base):** en macOS, preferir la botella de Homebrew (`brew install llama.cpp`); el resolvedor la encuentra en `PATH`. Para modelos de visión (Gemma 3 4B o superior) se necesita un build con soporte multimodal (MTMD): verifica `tools/mtmd/README.md` de tu build. La variante Gemma 3 1B no admite visión con ningún build.
- **Linux NVIDIA (CUDA opt-in):** la línea base CUDA 12 requiere controlador NVIDIA 525.60.13 o posterior en Linux; para cada versión del toolkit, la tabla oficial de controladores de NVIDIA es la referencia vigente. Actívalo con `GGML_CUDA=ON` y `CMAKE_CUDA_ARCHITECTURES` para tu GPU (ver «Plataformas admitidas»).
- **Splash / mirai-uzu:** su versión depende de la instalación; `make status` informa la versión del backend activo.

Si un modelo no anuncia soporte de imagen, debe fallar de forma clara: `python scripts/smoke.py --vision` sobre un modelo de solo texto debe devolver error, nunca pasar en silencio.

## Asistente de configuración

`python scripts/assistant.py` ejecuta un flujo guiado e idempotente de onboarding (ADR-001 D4): detecta plataforma, RAM, GPU y herramientas; resuelve el motor; presenta el perfil y el presupuesto con la reserva del sistema; guía la descarga; actualiza el registro local ignorado con backup; arranca el backend en loopback y verifica `/health` y `/v1/models` antes de anunciar éxito.

```sh
python scripts/assistant.py            # flujo guiado
python scripts/assistant.py --check    # diagnóstico de solo lectura
python scripts/assistant.py --vision   # opción visual (Gemma 3 4B+) en lugar del texto
```

El asistente no acepta licencias, no guarda tokens, no expone LAN y no descarga nada por su cuenta: la descarga queda bajo tu control con `scripts/download-model.sh` y tu propia sesión de Hugging Face.

### Modelos de onboarding (role: setup)

El registro compartido incluye dos entradas `role: setup` (fuera de `profiles/hardware.json` y su esquema v1):

- `gemma-3-1b-it-setup`: asistente de texto ligero. **Gemma 3 1B no admite visión**; nunca declares `vision: true` ni `mmproj` en esta entrada. Presupuesto estimado: 1.7–2.5 GiB de uso; el perfil de 8 GiB reserva 2.5 GiB para el sistema.

  ```sh
  bash scripts/download-model.sh ggml-org/gemma-3-1b-it-GGUF gemma-3-1b-it-Q4_K_M.gguf
  ```

- `gemma-3-4b-it-setup-vision`: guía visual opcional, con modelo y proyector emparejados (estimación 4.0–6.0 GiB). Verifica el nombre y tamaño reales en Hugging Face antes de descargar; el nombre destino explícito evita colisiones entre proyectores `mmproj-model-f16.gguf`:

  ```sh
  bash scripts/download-model.sh ggml-org/gemma-3-4b-it-GGUF gemma-3-4b-it-Q4_K_M.gguf
  bash scripts/download-model.sh ggml-org/gemma-3-4b-it-GGUF mmproj-model-f16.gguf gemma-3-4b-mmproj-f16.gguf
  ```

Gemma usa las condiciones de uso de Google (<https://ai.google.dev/gemma/terms>), no una licencia Apache/MIT. El acceso en Hugging Face puede requerir aceptar la licencia con tu propia cuenta; el asistente no automatiza esa aceptación. Un modelo `vision: true` sin proyector utilizable no se anuncia como disponible (`list_available_models` lo excluye). Para verificar imágenes de un modelo visual: `python scripts/smoke.py --vision` (un modelo de solo texto debe fallar, nunca pasar en silencio).

## Recomendar y arrancar

```sh
make recommend
make lab
make start
make status
make smoke
```

Las recomendaciones estiman memoria para pesos, runtime y KV cache y reservan memoria para el sistema. Ajusta contexto y cuantización al modelo real. El comando sugerido solo arrancará si ese modelo ya está registrado y sus archivos están presentes. Los esquemas de entrada y salida están versionados: [recommender-schema.md](recommender-schema.md); la salida JSON distingue datos detectados (`provenance.detected`) de supuestos (`provenance.assumed`), y el Lab muestra los cuatro tramos de memoria con sus requisitos y comandos.

### Medir memoria de un modelo

Las cifras del catálogo son estimaciones. Para medir un caso real, descarga y
acepta los términos del modelo por tu cuenta, arráncalo con el contexto que
quieras evaluar y toma el PID del proceso `llama-server`. La herramienta mide
RSS del proceso en el intervalo indicado y registra el tamaño exacto del GGUF;
el tamaño del archivo no equivale al uso de memoria. Copia el tamaño de KV
cache que informa el log de arranque de llama.cpp al argumento
`--kv-cache-gib` para guardarlo junto con la medición. Para incluir el pico de
carga, inicia la captura apenas exista el proceso y antes de que termine de
cargar el modelo; en corridas solo de inferencia, registra que el pico de
carga no fue observado.

```sh
python3 scripts/measure-memory.py <PID> \
  --model models/<archivo.gguf> --context 4096 \
  --duration 120 --interval 0.5 --kv-cache-gib 0.45 \
  --output measurement.json
```

Ejecuta cada contexto desde un arranque limpio, con las mismas opciones de
cuantización de KV y descarga de capas. Registra por separado modelo y
proyector para casos visuales. Repite las corridas en macOS Apple Silicon y
Linux x86_64 (CPU y CUDA opt-in), con aplicaciones de fondo anotadas; no
compares RSS entre máquinas como si representara memoria disponible del
sistema. El JSON usa bytes y GiB (GiB = 2^30 bytes), e incluye sistema,
arquitectura, contexto, RSS inicial/pico, tamaño exacto del archivo y KV
informado por el runtime. No contiene rutas locales.

## Clientes

Usa `http://127.0.0.1:8082/v1` en clientes locales. El proxy expone un ID estable y redirige las solicitudes al modelo activo. Comprueba `/health` antes de enviar completions. Los clientes se conectan al proxy, nunca directamente al backend.

## Acceso LAN

El proxy y Lab escuchan en loopback de forma predeterminada. Para abrir el proxy en la red local, configura `API_HOST` con la IP de la interfaz LAN y una clave larga en `LLM_LAN_API_KEY` dentro de `.env`, y luego ejecuta `make api-bg`. El script rechaza un host no loopback sin clave. Comparte con clientes autorizados la URL `http://<ip-local>:8082/v1` y usa un perfil compatible con OpenAI, por ejemplo:

```json
{
  "baseURL": "http://<ip-local>:8082/v1",
  "apiKey": "<LLM_LAN_API_KEY>",
  "models": [{ "id": "llm-lan-gpu", "name": "LLM LAN Server local" }]
}
```

Para usar el ejemplo, fija `API_MODEL_ID=llm-lan-gpu` en el servidor.
Elige un ID distinto por equipo. Sin valor explícito, el proxy anuncia
`llm-lan-<último-octeto>` en una IPv4 privada y `llm-lan-local` en loopback.
Si tu cliente depende de un ID anterior distinto del predeterminado,
consérvalo en `API_MODEL_ID` antes de reiniciar.

Para migrar la clave, cambia solo el nombre de la variable en `.env` y conserva
el valor. `LLM_LAN_API_KEY` tiene prioridad. Si está vacía o ausente, se usa
`LIVETOKENS_API_KEY` como alias de compatibilidad. El cliente sigue enviando el mismo token Bearer.

Antes de detener un servicio por SSH, comprueba el equipo con `hostname` y
la sesión con `bin/llm-lan status`. Usa `bin/llm-lan stop` para la sesión
supervisada. Evita órdenes de parada por puerto. Los scripts clásicos
requieren que el PID registrado coincida con el único proceso que escucha
en ese puerto. Si falta el registro o el motor delegó el puerto a otro
proceso, la parada se rechaza.

No publiques la clave ni la guardes en archivos versionados (`.env` está ignorado por Git; tampoco los backups del asistente). El Lab permanece en `127.0.0.1:8090`.

## Detener y revisar

Usa `make logs` para los registros locales y `make down` para detener los servicios. Modelos, logs y secretos permanecen fuera del control de versiones. El registro local `config/models.yaml` está ignorado por Git; el asistente crea backups `config/models.yaml.bak-*` antes de modificarlo (también ignorados).

### Probar otra versión CUDA sin cambiar el registro

En Ubuntu x86_64 con NVIDIA, consulta las versiones con `make engine-check MODEL_NAME=mi-modelo`. Sustituye `mi-modelo` por la clave local. Para preparar la compilación de v1.3.0 junto a la anterior:

```bash
bash scripts/prepare-cuda.sh b13865
```

El comando admite b13368 y b13865. Comprueba los SHA-256 al descargar y verifica la versión y la presencia de CUDA incluso al reutilizar un directorio. Elige puertos libres y comprueba que hay VRAM suficiente. Para probar en primer plano, usa una terminal por proceso:

```bash
LLAMA_CPP_PATH="$PWD/.engines/b13865-cuda12.8/llama-server" LLAMA_HOST=127.0.0.1 LLAMA_PORT=18080 API_PORT=18082 bash scripts/start-server.sh mi-modelo
```

```bash
LLAMA_HOST=127.0.0.1 LLAMA_PORT=18080 API_HOST=127.0.0.1 API_PORT=18082 bash scripts/run-api.sh
```

Consulta el ID público en `http://127.0.0.1:18082/v1/models` y prueba desde el proxy una tarea con respuesta conocida en JSON y SSE. Usa la autenticación configurada. Compara el primer pedido y las repeticiones por separado. Detén ambos procesos con Ctrl+C. Para volver al motor configurado, repite los comandos sin la asignación temporal de LLAMA_CPP_PATH y verifica la ruta de inicio y las respuestas. Este procedimiento requiere reiniciar los procesos de prueba.

### Consola por SSH

Abre `make console`. La opción 1 muestra modelos disponibles y elige un contexto compatible. La 8 permite elegir motor y perfil manualmente. En la 7 puedes consultar GitHub y, en Linux x86_64 con NVIDIA, preparar o probar una compilación CUDA. La prueba arranca servicios en segundo plano y dura hasta detenerlos con la opción 2, incluso si sales del menú. Vuelve a la 1 para iniciar con el motor configurado. La opción 9 comparte el recomendador Rust del Lab y muestra un diagnóstico limitado cuando falta el ejecutable.

#### Panel Ratatui

En una terminal interactiva de al menos 38 columnas y 15 filas, usa las flechas, j/k o los números para seleccionar y Enter para abrir. A partir de 73 columnas se muestra también el inventario. Pulsa r para actualizar y q para salir sin apagar los servicios. Detener requiere confirmar con s. El panel se actualiza al volver de cada acción. No consulta versiones externas al abrir.

En Ratatui, la opción 5 lee los archivos del registro y la 9 muestra el diagnóstico y las recomendaciones desde Rust. Las opciones 1 a 3 y la 6 usan el supervisor Rust. La 6 permite operar el proxy y el motor por separado. Las acciones avanzadas siguen usando el controlador Python.

Desde la raíz del proyecto puedes ejecutar lo siguiente.

```bash
bin/llm-lan models
bin/llm-lan engines --json
bin/llm-lan start NOMBRE_DEL_MODELO
bin/llm-lan status --json
bin/llm-lan restart
bin/llm-lan stop
```

Sustituye `NOMBRE_DEL_MODELO` por un nombre disponible de llama.cpp. Puedes omitirlo si solo hay uno. El supervisor controla los procesos mediante un socket Unix local, usa loopback por defecto y controla únicamente sus propios procesos en este directorio. Si un puerto está ocupado, el inicio falla sin detener el servicio existente. Puedes elegir otros puertos con `LLAMA_PORT=18080 API_PORT=18082 bin/llm-lan start NOMBRE_DEL_MODELO`. Conecta el cliente al proxy indicado por `status`. El reinicio vuelve a cargar el modelo y conserva el proxy. Puede interrumpir solicitudes activas.

En `status --json` (versión 2), `node` es el nombre configurado o `null`. `managed` vale `null` sin sesión administrada. Si existe, contiene `node`, `host`, puertos `backend` y `api`, el modelo o `null` en `model`, y dos booleanos, `proxy` para el proceso del proxy y `ready` para el arranque del motor. `services` resume el estado de la sesión o la consulta de salud local. La conexión del motor por sí sola no acredita `SERVICE_READY`. Verifica también una inferencia por el proxy.

### Descubrir motores sin iniciarlos

```sh
bin/llm-lan engines --json
bin/llm-lan engines --candidate otro-servidor --json
bin/llm-lan engines --probe 8080 --json
```

El esquema v2 mantiene `cuda` de v1 como referencia de compilaciones conocidas
por directorio. Añade `node`, `binaries` y `services`. Actualiza los lectores
que exijan la versión 1.

- `binaries` busca nombres conocidos y los que añadas con `--candidate` en
  `PATH`. También revisa `.engines/*/llama-server` y `LLAMA_CPP_PATH`.
  `detected` indica un archivo con bits de ejecución. `not_found` se limita
  al origen consultado. La versión queda en `null` porque no se ejecutan
  los binarios. Un nombre puede corresponder a otro producto.
- `services` consulta por defecto solo al supervisor de esta instalación.
  `managed` identifica su motor y modelo. `ready` describe el arranque del
  motor. Para acreditar el servicio aún hace falta inferencia por el proxy.
- Usa `--probe` solo con un puerto HTTP local conocido. Para un puerto ajeno
  al supervisor comprueba TCP y solicita `GET /props` en `127.0.0.1`, sin
  credenciales ni redirecciones. `external` significa fuera de esta sesión.
  `listening` solo confirma que acepta conexiones. `unreachable` deja el
  estado sin verificar. `protocol_hint` y `reported_build` son indicios
  declarados por el servicio. Si `engine` es `null`, evita atribuir resultados
  o intervenir en el proceso.


Durante la acción recuperas el terminal de texto y al finalizar pulsas Enter para volver. El proceso de compilación y el de operación son independientes. `make console-build` genera un único ejecutable para el sistema actual en `bin/llm-lan` y descarta los archivos intermedios. Para desarrollo incremental puedes usar Cargo directamente. Vuelve a ejecutar `make console-build` para actualizar el ejecutable instalado después de cambiar las fuentes Rust. `make console` no instala herramientas. Conserva el entorno Python y los scripts del proyecto.

Ratatui lee el estado desde Rust. Puedes consultarlo en el campo `services` de `bin/llm-lan doctor --json` (v1). Los campos `endpoint`, `proxy`, `backend`, `model` (opcionalmente nulo), `models` y `engines` describen la dirección configurada, la salud local y el inventario. Solo se consulta la salud en loopback. Una respuesta de salud no certifica inferencia. La lista CUDA indica archivos presentes y se verifica al probar la versión.

#### Diagnóstico nativo sin iniciar servicios

Desde la raíz del proyecto, ejecuta `bin/llm-lan doctor`. El comando lee la RAM disponible de Linux o estima la de macOS a partir de páginas libres e inactivas. En Linux consulta NVIDIA si está disponible. Solo consulta la salud del proxy en loopback. Si aparece «proxy responde» y «motor sin conexión», el proxy está disponible y su backend no responde.

Usa `bin/llm-lan models` para revisar el registro local. El tamaño corresponde al archivo de pesos principal. La comprobación de archivos auxiliares no comprueba compatibilidad ni carga el modelo. Para revisar una carpeta de pesos sin registrar, usa el inventario de `scripts/install.sh --check`.

Con `--json`, ambos comandos devuelven `schema_version` 1. El diagnóstico incluye `hardware`, `os_version`, `cpu`, `available_gib`, `nvidia` (salida de la herramienta del fabricante o nulo) y `services`. Las mediciones desconocidas son nulas. El inventario devuelve `models`, una lista con `name`, `runtime`, `bytes` y `missing` (campos cuyos archivos faltan, están vacíos o no se pueden leer).

## Proxy OpenAI en Rust

Desde la raíz del proyecto, `bin/llm-lan start NOMBRE_DEL_MODELO` inicia el
motor y el proxy juntos en loopback. Usa `bin/llm-lan stop` para detenerlos.
Si el motor ya está activo, ejecuta solo `bin/llm-lan proxy` en primer plano
y termina con Ctrl+C. No arranques dos proxies en el mismo puerto.

El proxy lee `config/server.yaml`, el registro local si existe y `.env` al
inicio. Las variables de entorno tienen prioridad. Reinicia después de editar
la configuración. El destino predeterminado es `127.0.0.1:8080`. Usa
`LLAMA_HOST` y `LLAMA_PORT` para cambiarlo. Para el proxy usa `API_HOST` y
`API_PORT` (por defecto `127.0.0.1:8082`). Indica una IP o `localhost`.
Para LAN elige explícitamente la IP de la interfaz y configura
`LLM_LAN_API_KEY`. Con clave, todas las rutas salvo `/health` requieren
`Authorization: Bearer <clave>`.

Conecta el cliente a `http://127.0.0.1:8082/v1` y consulta `GET /v1/models`
para obtener el identificador público (`llm-lan-local` en loopback, salvo
que definas `API_MODEL_ID`). `GET /runtime` informa del motor cargado.
`POST /v1/chat/completions` y `POST /v1/completions` aceptan solicitudes JSON
de hasta 64 MiB y transmiten SSE con `stream: true`.

`make api` y `make api-bg` usan el ejecutable instalado. Si falta, usan
Python. Para forzar la versión anterior usa `LLM_LAN_PROXY=python make api`.
El proxy Python se retira solo cuando el Rust demuestre paridad en los cuatro motores ([ADR-005](adr/005-python-retirement-and-canonical-readers.md)).
Para desarrollo con recarga automática usa `bash scripts/run-api.sh --reload`.
Detén el proxy de `make api-bg` con `make stop-api`.

Para repetir las pruebas HTTP sin cargar modelos, ejecuta `make console-build`
y luego `LLM_LAN_BIN=bin/llm-lan .venv/bin/pytest -q tests/test_native_proxy.py`.

## Identidad del nodo y control independiente

Configura `LLM_LAN_NODE` en el archivo local `.env` antes de abrir la sesión.
El nombre debe empezar por `llm-lan-`, tener como máximo 63 caracteres,
usar minúsculas ASCII, números o guiones y terminar en letra o número.
Elige un nombre distinto en cada equipo. La aplicación no comprueba si
otra máquina ya usa el mismo nombre. `API_MODEL_ID` sigue identificando
el modelo público que solicita el cliente.

En scripts y agentes, añade `--node` al final de cada orden administrativa.
El nombre se lee del archivo local. Una discrepancia o un nodo sin configurar
rechazan la orden. Sin esa opción, el comando actúa en el directorio local.
La verificación no impide ejecutar comandos del sistema fuera de la herramienta.
Cierra la sesión con `stop` antes de cambiar el nombre, los puertos o las claves.
Si ya cambiaste el nombre durante una sesión, restaura el anterior para detenerla.

| Orden de `bin/llm-lan` | Efecto en la sesión Rust |
|---|---|
| `node` | Muestra la identidad local. |
| `start MODELO` | Inicia motor y proxy, reutilizando el proxy administrado si existe. |
| `proxy start` | Inicia el proxy en loopback. Puede esperar sin motor. |
| `proxy start --lan` | Requiere una IP concreta en `API_HOST` y clave. Detén antes el proxy local con `proxy stop`. |
| `model load MODELO` | Carga un modelo llama.cpp y conserva el estado del proxy. |
| `model switch MODELO` | Verifica que el modelo figure como disponible antes de liberar el anterior. Si el nuevo motor falla, vuelve a cargar el anterior manualmente. |
| `model unload` | Libera la memoria del motor sin cerrar el proxy. |
| `restart` | Reinicia solo el motor con el mismo modelo. |
| `proxy stop` | Detiene solo el proxy. |
| `status` o `proxy status` | Informa sobre la sesión local. |
| `stop` | Cierra ambos procesos administrados. |

El proxy administrado acepta únicamente el motor que inicia el supervisor.
Con el motor detenido o cargando, `/health` indica `degraded`,
`/v1/models` muestra una lista vacía y las peticiones de inferencia reciben
HTTP 503 con `Retry-After: 2`. Las peticiones en curso pueden interrumpirse
durante un cambio. Para conectar con un motor externo ya activo, usa el
proxy en primer plano con `bin/llm-lan proxy` o el flujo clásico de Make.
No mezcles ambos supervisores en los mismos puertos.

El proxy Rust ofrece `GET /v1/server` con la misma autenticación que
`/v1/models`. El esquema 1 devuelve `schema_version`, `node` (cadena o
`null`), `public_model` y `backend` (`up` o `down`). En modo administrado,
`up` indica que el motor pasó la comprobación inicial y sigue en ejecución.
Verifica la salud actual con `/health` y la respuesta final con una inferencia.
La API HTTP no permite detener procesos.

## Descubrir modelos locales y componentes

```sh
bin/llm-lan models discover
bin/llm-lan models discover --hf-cache --json
bin/llm-lan models inspect qwen4 --path /ruta/modelos --path /ruta/archivo --hf-cache --json
```

`models` conserva la consulta del registro de ejecución. `discover` examina
`models/` si no indicas orígenes. Cada `--path` añade un directorio y
`--hf-cache` añade los snapshots locales de Hugging Face. El orden de búsqueda
de la caché es `HF_HUB_CACHE`, `HF_HOME/hub` y `~/.cache/huggingface/hub`.
Para repetir una consulta con `inspect`, incluye los mismos orígenes.
El filtro ignora mayúsculas, espacios y signos al buscar en los nombres y
rutas relativas. Una consulta puede devolver varias variantes.

Ambos comandos son locales y de solo lectura. No modifican el registro ni
cargan pesos en un motor. Se omiten carpetas ocultas, entornos comunes y
directorios enlazados. Se aceptan enlaces de archivos dentro del origen,
incluidos los que apuntan a blobs de la caché. La profundidad máxima es 16.
Los metadatos JSON se limitan a 32 MiB por archivo o cabecera.

### Esquema de inventario v1

`roots` enumera los tipos de origen por orden de entrada sin repetir raíces
idénticas. `skipped` cuenta incidencias del recorrido, incluidos enlaces
rotos o externos. Cada elemento de `artifacts` contiene el índice `root`
desde cero, `directory` relativo, `name`, repositorio y revisión cuando
procedan, arquitectura y cuantización cuando estén declaradas.

| Estado | Interpretación |
| --- | --- |
| `unverified` | Hay pesos aparentes. Falta confirmar integridad y compatibilidad. |
| `auxiliary_only` | Solo se encontraron componentes auxiliares. |
| `metadata_only` | Snapshot sin pesos reconocidos. |
| `needs_review` | Consulta `issues` para localizar fragmentos faltantes, cabeceras inválidas o asociaciones ambiguas. |

En `components`, revisa `file`, `format`, `role`, `bytes` y `header`.
La inspección básica de cabeceras cubre GGUF, Safetensors, FITQ y Strata.
EXL3 se reconoce mediante la configuración de cuantización. Un índice
Safetensors agrupa los fragmentos de su mapa de pesos sin contar dos veces
el mismo nombre. El nombre del archivo o directorio permite sugerir funciones
como proyector, borrador, PLE, visión y MTP. Las asociaciones por ubicación
son heurísticas. Si varias variantes comparten carpeta, se separan los
auxiliares ambiguos.

`weight_bytes` y `auxiliary_bytes` expresan tamaños lógicos de archivos.
Un blob compartido puede aparecer en varias revisiones. No sumes estas
cifras para calcular ocupación física o VRAM. Para evaluar los archivos, pasa
los mismos orígenes al [perfil local](#perfil-de-archivos-descubiertos).

## Perfilar antes de medir

```sh
bin/llm-lan benchmark --list --json
bin/llm-lan benchmark --profile openbmb/MiniCPM-o-5_5 --json
bin/llm-lan benchmark --profile openbmb/MiniCPM-o-5_5 --online --concurrency 2
bin/llm-lan benchmark --profile ID_LOCAL --lessons RUTA_DE_NOTAS --json
```

El perfil v1 es de solo lectura. Acepta ID local, repositorio o URL de ficha.
Busca coincidencias por ID, alias y origen registrado. Devuelve hasta 20 informes
y hasta 50 números de línea relacionados en las notas que indiques. Comprueba
la variante antes de reutilizar una conclusión. El nombre no verifica el peso.

El modo local usa las referencias incluidas en `profiles/evidence.json`.
Con `--online`, curl consulta metadatos públicos de Hugging Face, configuración
y resultados estructurados disponibles (hasta ocho archivos de evaluación).
No descarga pesos ni ejecuta código remoto. Las métricas del autor y del Hub
tienen su propia metodología. Comprueba las fuentes antes de compararlas.

En `scenarios`, cada fila estima el proceso residente en GiB para un contexto
por sesión. Suma pesos, auxiliares conocidos, 2–5 GiB de margen de ejecución
como hipótesis y KV de atención completa (FP16 por defecto). Separa reserva del sistema y
VRAM. Los estados recurrentes y buffers de audio y vídeo requieren validación.
`candidate` indica margen estimado, `tight` un intervalo que cruza el presupuesto,
`exceeds_budget` que incluso el escenario bajo lo supera y `unknown` datos
insuficientes. Solo `local_reports` recoge mediciones. Los valores ausentes
se conservan como `null`.

### Perfil de archivos descubiertos

`benchmark --profile FILTRO --path DIR` o `--hf-cache` reutiliza la inspección
local. Puedes repetir `--path`. Este modo excluye `--online` y no vincula
informes por similitud de nombres. Sin orígenes explícitos se mantiene la
consulta por registro o ficha. El [laboratorio](laboratorio.md) incluye una
práctica con tres escenarios de residencia.

El perfil admite una sola coincidencia con pesos y sin incidencias conocidas.
Para desambiguar usa `--variant` con el nombre exacto del inventario. Si el
nombre se repite entre revisiones, precisa el filtro con la revisión.
Con `--engine` y `--task` obtienes también una decisión de viabilidad.

- `--aux all` incluye todos los auxiliares detectados por defecto. `none`
  los excluye. Una lista separada por comas, como `ple,mtp`, incluye solo
  esos roles. Los pesos principales siempre se cuentan.
- `--ram-aux ple` requiere `--device cuda`. Los roles indicados deben estar
  seleccionados. La consola los presupuesta por separado en RAM.
- El objeto opcional `inventory` v1 conserva los tamaños en disco. Cada
  componente añade `placement` con valor `ram`, `ram_ssd`, `cuda` o `excluded`.
  `scenarios[].auxiliary_gib` solo cuenta auxiliares en el dispositivo principal.
  `host_auxiliary_gib`, `host_budget_gib` y `host_status` describen la RAM
  adicional. `device_budget_gib` es el presupuesto disponible para el dispositivo
  elegido. En un reparto mixto usa `gpu_resident` y `host_status` por separado.
- `metadata.local_source` identifica `config.json` o `gguf_header`. El lector
  acotado de GGUF v2/v3 extrae arquitectura y contexto cuando están presentes.
  Estima KV en disposiciones uniformes reconocidas y en NemoChonk cuando
  se declaran las cabezas KV de cada capa. Los
  campos desconocidos quedan en `null`.
- `placement_unverified` recuerda que el inventario describe archivos y la
  colocación es una hipótesis. `host_budget_exceeded` impide aprobar una
  distribución cuyos auxiliares exceden la RAM disponible.

### Residencia parcial y caché KV

Estas opciones de `benchmark --profile` requieren inventario local, motor y
tarea. Consulta la [práctica de SSD](laboratorio.md#4-compara-residencia-completa-y-lectura-desde-ssd)
para reproducir un caso completo.

- `--kv-type fp16|int8|int4` ajusta los bits de datos por elemento KV.
  `assumptions.kv_bits` determina la proporción respecto de la referencia
  FP16. Si falta la geometría de atención, `kv_gib` sigue en `null`.
- `--expert-memory-mib` y `--embedding-cache-mib` acotan cada componente
  residente en MiB enteros positivos con `--device ram`. Si omites uno,
  su componente se mantiene residente. El lector exige una tabla GGUF
  interpretable y calcula intervalos entre offsets incluyendo alineación.
  Los expertos compartidos y el resto de los pesos se conservan en memoria.
- `inventory.tensor_layout` informa los bytes de expertos, tabla de tokens y
  resto del archivo. `resident_expert_bytes` y `resident_embedding_bytes`
  informan la parte residente. `streamed_bytes` estima los bytes excluidos
  de la residencia permanente, sin predecir el tráfico real de disco.
  `scenarios[].weights_gib` conserva el tamaño original y
  `resident_weights_gib` identifica la parte usada para el cálculo.
- `--memory-limit-gib` propone un límite adicional en GiB para el proceso
  en RAM. `process_limit` clasifica el intervalo contra ese límite y
  `available_now` contra el presupuesto local. Se comprueban por separado.

### Viabilidad de una configuración

Usa primero `benchmark --profile MODELO --json` y elige el nombre exacto de
`scenarios[].artifact`. Para evaluar una combinación concreta, indica juntos
`--engine`, `--variant` y `--task`. La [guía de interacción](uso-con-agentes.md)
incluye un ejemplo de voz.

- `--engine` acepta un nombre de ejecutable o los identificadores
  `llama.cpp` y `llama.cpp-omni`. Se reutiliza el inventario local sin
  ejecutar binarios. Para motores sin regla conocida se pide verificar el
  formato y la integración. La extensión de archivo es solo un indicio.
- `--task` admite `coding`, `assistant`, `agent`, `automation`, `voice` y
  `vision`. Los cuatro roles de texto comparten la estimación de recursos.
  Las modalidades adicionales requieren verificación de protocolo. El perfil
  no predice calidad por rol.
- Para [el laboratorio de contexto largo](laboratorio.md), usa `--context long`
  junto con motor y tarea. El perfil v1 devuelve `viability_targets` en lugar
  de `viability`, con dos decisiones independientes para 65 536 y 131 072 tokens.
  `memory_scope` identifica la hipótesis de residencia mediante
  `resident_selected_weights` o `partial_ssd`. El motor podría
  usar otra distribución. No se realiza inferencia ni se cambia su ventana.
- `--context` admite también `64k`, `128k` o tokens por sesión. La consulta
  general conserva 4096 por defecto para compatibilidad. Incluye entrada
  y salida. `--concurrency` admite 1, 2 o 4 sesiones. Si el contexto supera
  el declarado, el perfil bloquea la combinación y deja `estimate` en `null`.
- `--device ram` (predeterminado) usa la menor cifra entre memoria disponible
  y memoria total menos reserva. Incluye la memoria unificada en Apple Silicon.
  En Linux NVIDIA usa `--device cuda` para evaluar residencia completa en la
  primera GPU informada por `nvidia-smi`, con 1,5 GiB de margen. Este cálculo
  no simula descarga parcial a CPU ni verifica la compilación CUDA.

El perfil v1 añade el objeto opcional `viability` v1. Identifica la solicitud,
el binario consultado y el presupuesto seleccionado en `memory` y `estimate`.
`blockers` enumera impedimentos y `checks` comprobaciones pendientes.
`decision` y `next_step` orientan la siguiente acción.

| Decisión | Interpretación |
| --- | --- |
| `blocked` | Cambia la configuración o vuelve a consultar si varió la memoria libre. Los impedimentos tienen prioridad sobre las incógnitas. |
| `needs_evidence` | Investiga los datos faltantes o el margen ajustado antes de medir. |
| `candidate` | Hay margen estimado y pasaron las reglas conocidas. Verifica artefacto, arquitectura y motor antes de probar. |

La compatibilidad sigue en `unverified` en los tres casos. Si el artefacto no
figura en los escenarios, el comando devuelve un error sin sustituirlo por
otra variante.

### Memoria unificada en Apple Silicon

El perfil v1 añade `hardware.unified` con `pressure` y `swap_used_mib`.
Los campos desconocidos quedan en `null`. En otras plataformas el objeto
es `null`. El swap refleja el uso del sistema al consultar y nunca se suma al
presupuesto. Para `--device ram` se aplican estas reglas.

- Con presión `normal`, si `estimate.available_now` dice `exceeds_budget`
  pero `estimate.ram` es `candidate` o `tight`, se conserva la estimación
  y se añade `reclaimable_memory_unverified`. Sin otros bloqueos, la decisión
  es `needs_evidence` y el paso siguiente es `monitor_unified_memory`.
  Sigue siendo necesario comprobar los demás requisitos y el límite del motor.
- Con `warning` o `critical`, `memory_pressure_high` bloquea la recomendación
  actual. Reevalúa tras reducir la carga o la residencia de expertos.
- Con presión desconocida se conserva el cálculo conservador y se añade
  `memory_pressure_unknown`. La consulta es de solo lectura.

El informe de medición v1 añade en Apple Silicon `memory.unified`, incluso
con motores externos. Se toma una muestra antes de los lotes evaluados,
durante esperas de unos 500 ms y al final de cada lote. La calibración
previa y el arranque quedan fuera. `samples` y `unknown_pressure_samples`
indican la cobertura. `peak_pressure` recoge el peor nivel conocido.
`swap_start_mib`, `swap_peak_mib` y `swap_delta_mib` registran uso inicial,
máximo observado y diferencia final menos inicial. Un extremo desconocido
deja la diferencia en `null`. Las cifras incluyen otras aplicaciones.
El muestreo es informativo y no detiene el motor. Los informes antiguos
siguen disponibles sin estos campos.

### Medir motores externos

En Apple Silicon puedes medir Splash 1.9.3 ya iniciado con el proxy Rust
local. El lanzador debe identificar el motor con `BACKEND=splash` en
`logs/server.env` del directorio de trabajo del proxy. Comprueba que
`LLAMA_PORT` apunte al puerto del motor y `API_PORT` al del proxy.
Usa un directorio aislado para las pruebas y evita modificar una sesión
activa. La consola identifica la compilación mediante
[`splash_status_v9`](adapter-contract.md#identidad-de-medición-en-el-proxy-rust).
Si falla la identificación, revisa el catálogo, la versión del esquema de
estado y la ventana efectiva antes de enviar una carga larga.

Para interpretar la memoria del Mac registra la presión antes de cargar,
después del calentamiento y durante la inferencia. Observa la variación del
swap. Si Splash pausa el crecimiento por presión, reduce la residencia de
expertos y repite la comprobación. Conserva el límite solicitado y la
cantidad efectiva que el motor asignó a los expertos. El pico de
`memory_actual.peak_bytes` que declara Splash mide asignaciones del
dispositivo desde el arranque. Los contadores `streamed_experts` incluyen
lecturas que macOS puede atender desde caché. Para atribuir tráfico físico
al SSD se necesita instrumentación adicional.

Ejecuta la consola en el nodo del motor, con el proxy Rust actualizado.
Para un motor ya activo en loopback, la ruta independiente
`bin/llm-lan proxy` usa `LLAMA_HOST` y `LLAMA_PORT`. Selecciona un puerto
de proxy libre en `API_PORT`. Si ya hay un proxy adecuado, reutilízalo.
El benchmark nunca administra el proceso externo.

1. Consulta `bin/llm-lan benchmark --identify --json`. Lee metadatos sin
   enviar tareas ni guardar un informe. Comprueba la [fuente de identidad](adapter-contract.md#identidad-de-medición-en-el-proxy-rust).
   Un proxy antiguo o clásico sin estos campos requiere una ruta compatible.
2. Al autorizar la carga fija `--node`, `--engine`, `--build` y `--model` con
   los valores de la consulta. Usa el modelo interno, distinto del alias
   público si el proxy lo traduce. Cada opción es una condición de ejecución.
3. La consola contrasta la identidad antes de cada lote y al terminar.
   Una discrepancia descarta la corrida. Las respuestas JSON o SSE completas
   deben identificar el modelo al menos una vez. El muestreo de memoria por
   PID queda en `null` para procesos externos.
4. Para otro motor repite el flujo con el mismo rol, batería, transporte,
   rondas, concurrencia y límite de salida. Consulta
   `bin/llm-lan benchmark --compare-engines --json` para obtener el último
   informe y el anterior compatible de otro motor, en ese orden.

La comparación entre motores exige nodo, modelo interno, contexto, ranuras,
plataforma, arquitectura, memoria total y dispositivo detectado coincidentes.
Exige fuentes y versiones registradas, y que ambos digest coincidan si existen.
Los informes sin ranuras conocidas quedan
fuera de esta comparación. `--compare` conserva la comparación general por
carga. Revisa cuantización, plantilla, caché y actividad ajena antes de
atribuir diferencias a un motor. El mismo ID puede designar pesos distintos.

### Medición de contexto largo

`benchmark --long-context 64k|128k` requiere el proxy activo. El [laboratorio](laboratorio.md#5-mide-recuperación-y-reutilización-de-contexto)
describe la carga. Si el motor declara varias ranuras o falta contexto
suficiente, la consola rechaza la ejecución antes de generar texto. Usa
concurrencia 1, SSE y una ronda por defecto. Puedes cambiar `--repeat` y
`--max-tokens`. Es incompatible con `--quick` y `--role`.

El informe v1 añade `settings.long_context` en tokens y el rol `retrieval`.
El historial distingue ventanas y presupuestos de salida. El resumen agrega
las fases. Usa `samples` para contrastarlas por `round` y `task`. La consola
no guarda texto generado, instrucciones ni respuestas esperadas en el informe.

- `prompt_tokens` y `cached_prompt_tokens` proceden del uso informado por el
  motor. La calibración JSON usa un token de salida por petición y se excluye
  de las métricas. Las fases SSE solicitan `stream_options.include_usage`.
- `first_visible_ms` mide hasta el primer contenido visible, incluido el
  tiempo previo que el modelo dedique a razonar. `elapsed_ms` cubre la
  petición completa. El cliente permite hasta 900 segundos por petición larga.
  Un timeout del servidor o del proxy puede interrumpirla antes.
- `read_bytes` es la diferencia por petición del contador del proceso en
  Linux (`/proc/PID/io`) o macOS (`proc_pid_rusage`). La carga inicial queda
  fuera. Cero es compatible con datos servidos desde la caché del sistema.
  El contador no identifica el dispositivo físico ni mide ancho de banda.
- `memory.peak_rss_mib` y `peak_gpu_mib` son máximos observados durante la
  batería. Se muestrea aproximadamente cada medio segundo y al finalizar
  cada petición. GPU corresponde a NVIDIA en Linux. Sin PID supervisado no
  hay atribución de memoria ni lecturas. Los valores ausentes son desconocidos.
- `missing_usage`, `context_out_of_range` e `invalid_cache_count` invalidan
  la muestra y detienen la prueba con un informe parcial. También se detiene
  ante errores de transporte o truncamiento. Si cambia la identidad, se
  descarta el informe. Una respuesta JSON incorrecta cuenta como fallo de
  exactitud y permite continuar con la siguiente fase.
