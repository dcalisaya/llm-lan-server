# Operaciones

## Preparar

La ruta de instalación nueva consciente de OS y viabilidad está definida en [ADR-004](adr/004-onboarding-fresh-install.md) y su [diseño de implementación](onboarding-fresh-install.md). El instalador dedicado aún no existe; los comandos siguientes son los actuales. No confundir preparación del entorno o salud del backend con servicio completo verificado.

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

Política de esta etapa: todos los motores se operan por consola (CLI y su daemon), sin dependencia de aplicaciones de escritorio. En macOS la ruta soportada es Homebrew + comandos (`ollama serve` para Ollama); la App de macOS no es requisito ni ruta de operación —si alguien ya la tiene instalada, la CLI sigue siendo la superficie que usa el repositorio—.

El contrato de adaptador está definido y `OllamaAdapter` está implementado y validado contra un daemon real (Ollama 0.40.26, macOS; detalles en [adapter-contract.md](adapter-contract.md)). La operación es por consola (`brew install ollama` + `ollama serve`), sin dependencia de la App de macOS. Las tres fricciones que ADR-001 D3 exigía resolver están resueltas a nivel de adaptador. La exposición operativa (aprobada como D-P0.3) está implementada y validada: etiqueta correcta de `/runtime` vía el estado `BACKEND`, y `start-ollama-bg.sh` / `make ollama-bg` con ownership del daemon; la opción de onboarding queda aplazada hasta que el piloto demande un segundo motor.

Uso: `make ollama-bg` (o `LLAMA_PORT=8083 MODEL_NAME=qwen3:0.6b bash scripts/start-ollama-bg.sh`). El daemon se enlaza donde el resto de la pila espera el backend (`LLAMA_HOST:LLAMA_PORT` vía `OLLAMA_HOST`), por lo que proxy, smoke y status funcionan sin configuración extra. El modelo debe existir en la biblioteca local (`ollama list`); el repositorio nunca descarga pesos — si falta, reporta `ollama pull <modelo>`. Ollama carga el modelo en la primera petición (`/runtime` responde 503 hasta entonces, honestamente). Parada con `stop-server.sh` (ownership del daemon):

- Puede tener varios modelos instalados; el contrato identifica cuál está cargado vía `/api/ps` (con cero o varios cargados, el enrutamiento se niega a adivinar).
- No implementa el endpoint `/props` de llama.cpp; el contexto efectivo sale de `/api/ps` (respaldo `/api/show`) o se declara no disponible.
- Tiene su propio registro y ciclo de vida de modelos (`ollama pull`/`rm`); el repositorio no finge usar `config/models.yaml` ni descarga pesos.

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

El proxy y Lab escuchan en loopback de forma predeterminada. Para abrir el proxy en la red local, configura `API_HOST=0.0.0.0` y una clave larga en `LIVETOKENS_API_KEY` dentro de `.env`, y luego ejecuta `make api-bg`. El script rechaza un host no loopback sin clave. Comparte con clientes autorizados la URL `http://<ip-local>:8082/v1` y usa un perfil compatible con OpenAI, por ejemplo:

```json
{
  "baseURL": "http://<ip-local>:8082/v1",
  "apiKey": "<LIVETOKENS_API_KEY>",
  "models": [{ "id": "local-model", "name": "LLM LAN Server local" }]
}
```

El ID público del modelo se elige automáticamente: con `API_MODEL_ID` vacío y `API_HOST` una IPv4 privada no loopback, el proxy anuncia `liveapi_<último-octeto>` (p. ej. `liveapi_18` para `192.168.1.18`), estable aunque cambies de modelo; en loopback o en `0.0.0.0` es `liveapi_local`. Fija `API_MODEL_ID` para forzar otro ID. Fijar `API_HOST` a la IP concreta (en vez de `0.0.0.0`) da el ID `liveapi_<octeto>` pero ata el bind a esa IP (cambia con DHCP; renueva `.env` si eso ocurre).

No publiques la clave ni la guardes en archivos versionados (`.env` está ignorado por Git; los backups del asistente y el diario del piloto tampoco deben contenderte). El Lab permanece en `127.0.0.1:8090`.

## Detener y revisar

Usa `make logs` para los registros locales y `make down` para detener los servicios. Modelos, logs y secretos permanecen fuera del control de versiones. El registro local `config/models.yaml` está ignorado por Git; el asistente crea backups `config/models.yaml.bak-*` antes de modificarlo (también ignorados).
