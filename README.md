# LLM LAN Server

Servicio local de inferencia de modelos de lenguaje, con endpoint
compatible con OpenAI, para macOS (Apple Silicon e Intel) y Linux
x86_64. El proyecto es de la comunidad, independiente y con licencia
Apache-2.0. Creado por Daniel Calisaya.

El repositorio no incluye pesos de modelos ni hace promesas de
compatibilidad más allá de lo validado (ver [estado](#estado)).

## Problema que resuelve

La [visión del producto](docs/PRODUCT_VISION.md#independencia-del-motor)
organiza la elección de un modelo y un motor en tres etapas de descubrimiento,
viabilidad y medición por tarea.

- Ejecutar un modelo ya descargado en el equipo, sin enviar prompts a un
  servicio externo.
- Exponerlo a aplicaciones mediante un único endpoint OpenAI-compatible
  (`/v1/chat/completions`, `/v1/completions`, JSON y SSE), sin acoplar
  los clientes al motor de inferencia.
- Estimar si un modelo cabe en la memoria disponible (pesos, runtime y
  caché KV, más reserva para el sistema) antes de descargarlo o arrancarlo.
- Operar el servicio por consola, con diagnóstico de hardware y motor,
  sin depender de una interfaz gráfica.

## Estado

| Capacidad | Estado |
| --- | --- |
| Proxy OpenAI-compatible (Rust predeterminado; Python como respaldo) | Implementado y probado |
| Motor base llama.cpp (Metal / CPU / CUDA opt-in) | Implementado; línea base CUDA validada en Ubuntu 24.04 con RTX 5070 Ti de 16 GiB y llama.cpp 1.2.0-dev (`fd36a77`), sin generalizar a otros equipos |
| Splash y mirai | Adaptadores de lectura y arranque por scripts; el supervisor Rust solo gestiona llama.cpp |
| Recomendador Rust y Lab local | Implementados; las cifras son estimaciones |
| Instalador `scripts/install.sh` (preflight de solo lectura, `--check`, `--proxy-only`) | Implementado; validado en Apple Silicon. Instalaciones limpias de Linux CPU y Apple Silicon dedicadas pendientes |
| Asistente guiado `scripts/assistant.py` | Implementado |
| Catálogo externo (CanIRun.ai / `runai`) | Propuesto, sin implementación ([ADR-002](docs/adr/002-external-catalog-interoperability.md)); referencia externa independiente, sin afiliación |
| Nuevos motores (TensorFold, Basalt, Hyperflare, …) | Candidatos, sin integración |
| Acceso LAN | Implementado, solo con host y clave explícitos |

Ollama se conserva solo como compatibilidad externa de API, fuera del
flujo de descubrimiento, viabilidad y medición.

Los criterios de aceptación permanentes son las
[cinco preguntas de ADR-004](docs/adr/004-onboarding-fresh-install.md).
El producto no se declara completo hasta superarlas con evidencia.

## Instalación

Requisitos: Git, Make, Python 3.10 o posterior. Rust/Cargo se necesita
para compilar `bin/llm-lan` y el recomendador; ese binario no se incluye
en el repositorio y debe construirse con `make console-build`.

```sh
git clone https://github.com/dcalisaya/llm-lan-server.git
cd llm-lan-server
bash scripts/install.sh --check   # diagnóstico de solo lectura: no cambia nada
bash scripts/install.sh           # base + motor + asistente guiado
```

`--check` no crea entornos, descarga ni compila. `install.sh --proxy-only`
prepara solo la base (entorno Python, `.env` y registro local), sin motor
ni asistente. Alternativa manual: `make setup-local` (solo proxy y
registro) o `make setup` (además resuelve el motor).

Descarga los pesos por separado y regístralos en `config/models.yaml`
(local, ignorado por Git; plantilla en `config/models.yaml.example`):

```sh
bash scripts/download-model.sh <repositorio> <archivo> [nombre-destino]
```

El asistente guiado (`python scripts/assistant.py`) no acepta licencias,
no guarda tokens y no descarga nada por su cuenta.

## Uso

El flujo recomendado es: descubrir hardware y modelos, estimar viabilidad,
medir solo cuando el servicio está verificado y operar por el proxy. Para
decidir qué modelo probar y cómo medirlo, sigue la
[guía para trabajar con un agente local o externo](docs/uso-con-agentes.md).

```sh
make console-build   # compilar bin/llm-lan (Rust) antes de usar la consola
make start     # arrancar un modelo configurado
make smoke     # verificar salud, catálogo y chat JSON+SSE por el proxy
make status    # estado de servicios, modelo y puertos
```

- Backend: `127.0.0.1:8080` (los clientes no se conectan a él).
- Proxy: `http://127.0.0.1:8082/v1` — usa `GET /v1/models` para obtener
  el identificador público (`llm-lan-local` en loopback, salvo que fijes
  `API_MODEL_ID`).
- Lab (diagnóstico local): `make lab` → `http://127.0.0.1:8090`.
- Recomendaciones: `make recommend` (o `bin/llm-lan recommend --json`).

Consola Rust: `bin/llm-lan start <modelo>`, `status`, `restart`, `stop`,
`doctor`, `models`, `engines` y `benchmark`. Para compilarla, ejecuta
`make console-build` (ver arriba). La consola clásica de texto y el Lab
son alternativas sin interfaz gráfica obligatoria.

El [workspace de Rust](rust/Cargo.toml) agrupa la consola y el proxy en
`rust/console/` y el recomendador en `rust/recommender/`. Python y Shell
mantienen el respaldo del proxy, el Lab, el asistente y los launchers de
motores opcionales. Ambos paquetes comparten `rust/Cargo.lock` y
`rust/target/`.

```sh
cargo build --locked --workspace --manifest-path rust/Cargo.toml
cargo test --locked --workspace --manifest-path rust/Cargo.toml
```

## Administración

- Los servicios escuchan en loopback por defecto. Para acceso LAN fija
  `API_HOST` con la IP de la interfaz y una clave en `LLM_LAN_API_KEY`
  (`.env` local). El nombre anterior `LIVETOKENS_API_KEY` se acepta como
  alias por compatibilidad. Nunca expongas un puerto sin autenticación.
- Identidad del nodo y control independiente del proxy y el motor:
  `LLM_LAN_NODE` y comandos `bin/llm-lan proxy …` / `model …`
  ([guía de operaciones](docs/operations.md#identidad-del-nodo-y-control-independiente)).
- Detener: `make down` (o `bin/llm-lan stop` para la sesión supervisada).
  No detengas procesos por puerto sin verificar su propietario.

## Documentación

Por necesidad de uso:

- **Empezar:** esta guía y [operaciones](docs/operations.md#preparar).
- **Operar:** [guía de operaciones](docs/operations.md) — motores, plataformas, proxy, LAN, consola y recuperación.
- **Descubrir y decidir viabilidad:** [laboratorio](docs/laboratorio.md) y la sección de descubrimiento/viabilidad de [operaciones](docs/operations.md#descubrir-motores-sin-iniciarlos).
- **Medir:** [laboratorio](docs/laboratorio.md#5-mide-recuperación-y-reutilización-de-contexto) y [uso con agentes](docs/uso-con-agentes.md#4-autoriza-una-medición-acotada).
- **Trabajar con agentes:** [guía para agentes](docs/uso-con-agentes.md).
- **Arquitectura y contratos:** [contrato de adaptadores](docs/adapter-contract.md), [esquemas del recomendador](docs/recommender-schema.md) y [ADRs](docs/adr/).
- **Dirección y trabajo vigente:** [visión de producto](docs/PRODUCT_VISION.md) y [hoja de ruta](docs/ROADMAP.md).

## Contribuir

Lee [AGENTS.md](AGENTS.md) y [MASTER_PROMPT.md](MASTER_PROMPT.md).
Ejecuta la suite local antes de enviar cambios:

```sh
.venv/bin/python -m pytest tests/ -q
```

No descargues ni borres pesos sin petición explícita; no incluyas
registros locales, secretos, IPs privadas ni logs en los commits.

Licencia: Apache-2.0 (ver [LICENSE](LICENSE)).
