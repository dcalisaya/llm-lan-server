# LLM LAN Server — Private AI Inference Infrastructure

LLM LAN Server es una plataforma local de inferencia para macOS y Linux.
Incluye un proxy compatible con OpenAI, un Lab de hardware y un recomendador
Rust. Su dirección de producto es convertir equipos personales en
infraestructura privada de IA, para personas, desarrolladores, creadores y
pequeños equipos. Los servicios usan loopback por defecto. El repositorio
no incluye pesos de modelos.

La prioridad de validación propuesta son GPU discretas de consumo y gama
profesional personal (8–32 GiB de VRAM nominal), manteniendo Apple Silicon
con memoria unificada y el camino CPU. No es una certificación de hardware
ni una plataforma de datacenter. La operación privada es el foco, no
replicar catálogos públicos de modelos.

El siguiente objetivo propuesto es un flujo operativo de extremo a extremo
con una aplicación real: conectar, probar, operar y recuperar un servicio
privado. Evolucionar motores por evidencia y separar versiones estables de
candidatos y experimentos, sin actualizaciones automáticas de producción.
Consulta [ADR-003 (propuesto)](docs/adr/003-product-first-operational-compatibility.md)
y el [roadmap](docs/ROADMAP.md). La ruta Linux/CUDA tiene una línea base
validada en RTX 5070 Ti 16 GiB ([`09e49c3`](https://github.com/dcalisaya/llm-lan-server/commit/09e49c348cfe93dc48581b06a3a1054b3c9449b5));
no generaliza a otros motores ni configuraciones.

CanIRun.ai y su CLI `runai` (midudev) son referencias externas independientes,
sin afiliación, patrocinio ni aval. Su uso como fuente opcional de metadatos
y métodos está en evaluación; no son dependencias del producto. Consulta la
[propuesta de interoperabilidad](docs/adr/002-external-catalog-interoperability.md).

## Consola por SSH

Una vez preparado el entorno local, ejecuta `make console`. Si ya hay un binario
Ratatui y la terminal es interactiva, se abre el panel Rust. Para compilarlo
desde las fuentes junto con el recomendador, usa `make console-build` con Cargo
y Rust recientes (probado con Rust 1.95 en Linux). Esta compilación puede
descargar dependencias. Desde la raíz del proyecto, `bin/llm-lan` abre la consola y
`bin/llm-lan recommend --json` calcula recomendaciones sin Python ni Cargo.
Consulta el equipo y el registro sin iniciar servicios con `bin/llm-lan doctor` y
`bin/llm-lan models`. Ambos aceptan `--json`. Rust supervisa el motor llama.cpp y el proxy local mediante
`bin/llm-lan start <modelo>`, `status`, `restart` y `stop`. El proxy OpenAI está integrado en
el ejecutable. Con un motor ya activo, `bin/llm-lan proxy` funciona sin Python.
El lanzador de llama.cpp aún requiere Bash y Python. Para usar siempre el menú de texto, ejecuta
`make console-classic`. Consulta la [guía de operación](docs/operations.md#consola-por-ssh).

Para uso en LAN, configura una IP explícita en `API_HOST` y una clave en
`LLM_LAN_API_KEY` en el archivo local `.env`. El alias anterior
`LIVETOKENS_API_KEY` sigue funcionando. Consulta la [guía del proxy](docs/operations.md#proxy-openai-en-rust)
antes de cambiar el identificador público de un cliente existente.

## Operación por nodo

Asigna un nombre único en el archivo local `.env`, por ejemplo
`LLM_LAN_NODE=llm-lan-gpu`. Consulta el destino con `bin/llm-lan node`.
Para conservar el proxy al liberar memoria, usa estos comandos desde ese equipo.

```sh
bin/llm-lan proxy start --node llm-lan-gpu
bin/llm-lan model load NOMBRE_DEL_MODELO --node llm-lan-gpu
bin/llm-lan model unload --node llm-lan-gpu
bin/llm-lan proxy stop --node llm-lan-gpu
```

Sustituye `NOMBRE_DEL_MODELO` por una entrada disponible de `bin/llm-lan models`.
La opción `--node` verifica el destino local. Para entrar en otro equipo usa SSH.
Consulta la [operación independiente del proxy y el motor](docs/operations.md#identidad-del-nodo-y-control-independiente).

## Inicio rápido

Requisitos: Git, Make, Python 3.10 o posterior y Rust/Cargo 1.70 o posterior
para las recomendaciones.

```sh
make setup-local
make recommend
make lab
```

El Lab abre en `http://127.0.0.1:8090`. Detecta el equipo y muestra una
recomendación cuando se compila el motor Rust. `make recommend` imprime
estimaciones y comandos; `make recommend ARGS="--json"` devuelve JSON. Descarga
los pesos por separado y configura sus rutas en `config/models.yaml`, que es
local e ignorado por Git.

Para un onboarding guiado (motor, presupuesto, descarga y primer arranque
loopback), ejecuta `python scripts/assistant.py`. El asistente no acepta
licencias, no guarda tokens y no descarga nada por su cuenta.

Para arrancar un backend configurado y el proxy:

```sh
make start
make smoke
```

El backend escucha en `127.0.0.1:8080`; los clientes usan el proxy estable en
`http://127.0.0.1:8082/v1`. Para operar, usa `make status`, `make logs` y
`make down`. Lee la [guía de operaciones](docs/operations.md) antes de habilitar
acceso LAN.

## Perfiles de memoria

El recomendador incluye perfiles iniciales conservadores de memoria del sistema
para 8, 12, 16 y 32+ GiB (no son tramos de VRAM discreta). Estima pesos, memoria del runtime y KV cache, y reserva memoria para el
sistema operativo. El consumo real depende de la arquitectura, el contexto, el
motor y las demás aplicaciones. En Linux con NVIDIA, compara pesos y KV cache
con la VRAM libre y reserva espacio para el runtime en RAM. Todavía no modela la
descarga parcial de capas ni configuraciones con varias GPU.

## Arquitectura

- `recommender/`: CLI Rust y salida JSON versionada ([esquemas](docs/recommender-schema.md)).
- `profiles/`: presupuestos de hardware y estimaciones de modelos.
- `src/lab/`: panel local de diagnóstico de hardware y motores.
- `src/server/`: proxy compatible con OpenAI.
- `scripts/`: operación de motores y modelos.
- `config/`: defaults seguros y plantilla del registro local de modelos.

Consulta [AGENTS.md](AGENTS.md) para contribuir, [PRODUCT_VISION.md](docs/PRODUCT_VISION.md)
para la dirección del producto, [MASTER_PROMPT.md](MASTER_PROMPT.md) para el marco de
ingeniería y [ROADMAP.md](docs/ROADMAP.md) para la validación de plataformas y el
trabajo de adaptadores. Licencia Apache-2.0.
