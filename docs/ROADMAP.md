# Hoja de ruta

Documento viviente. La [visión de producto](PRODUCT_VISION.md) presenta las hipótesis futuras; este documento mantiene el plan de trabajo vigente. Decisión arquitectónica vigente:
[ADR-001](adr/001-engine-platform-assistant.md). La priorización operativa propuesta está en [ADR-003](adr/003-product-first-operational-compatibility.md); [ADR-002](adr/002-external-catalog-interoperability.md) sigue siendo la propuesta de interoperabilidad externa. Las etiquetas de versión son
planes de trabajo, no compromisos de fecha: cada hito cierra cuando pasan sus
criterios de aceptación.

## ADR-004 — Onboarding y aceptación (implementación pendiente)

Decisión aceptada por el propietario: [ADR-004](adr/004-onboarding-fresh-install.md). Ver [diseño corregido](onboarding-fresh-install.md).

- [ ] P0: preflight compartido de solo lectura por OS, arquitectura, recursos y viabilidad antes de cambios; corregir flags y consentimiento de setup/asistente.
  Avance macOS (primera etapa): sonda compartida con versión de macOS, memoria disponible, Rosetta y Metal (`src/lab/hardware.py`); `setup.sh` valida flags antes de mutar; `install.sh` corrige la expansión de `--yes`, detiene sin motor y muestra el preflight enriquecido. Verificado en Apple M4 Max 36 GiB (Metal 4): `--check` solo lectura y smoke JSON+SSE con llama.cpp vía Homebrew. Pendiente: viabilidad por presupuesto/tarea, instalación limpia Apple Silicon dedicada y flags del asistente.
  Primera ejecución guiada: tras `Arranque y verificación` el asistente ahora arranca y verifica el proxy en loopback (catálogo vía proxy; host no-loopback en `.env` se reporta `skipped`, nunca se expone implícitamente) y, solo en TTY interactivo, ofrece el menú guiado de la consola para elegir el modelo de trabajo, cerrando con una tarjeta de cliente sin secretos. Verificado en vivo en loopback; sin GUI de chat (la visión manda probarla tras demostrar utilidad).
- [ ] P0: estados explícitos, registro seguro, instalador dedicado y verificación real de proxy JSON/SSE hasta SERVICE_READY.
- [ ] P0: instalación limpia Apple Silicon y Linux CPU, medir tiempo/intervenciones; conservar línea base CUDA y completar piloto de cinco jornadas.
- [ ] P1: recomendación local-first basada en evidencia y comparación de motores según tarea; actualización Candidate y rollback Stable verificado.

Cada hito referencia las cinco preguntas de ADR-004 D4; ninguna casilla se cierra por aprobar el diseño.

## Alcance de la edición comunidad

Dentro del alcance:

- macOS (Apple Silicon y x86_64) y Linux x86_64, con CUDA opt-in.
- Windows vía WSL2; el camino nativo queda fuera de v1 (trabajo diferido en
  ADR-001 D2).
- llama.cpp como motor base; Splash y mirai/uzu cuando ya estén instalados.
  Ollama tiene adaptador validado; exposición operativa pendiente. Nuevos
  motores se incorporarán por demanda y pruebas reales, no por cobertura.
- Proxy OpenAI-compatible agnóstico al modelo y al motor, loopback por defecto.
- Recomendador Rust con esquema `hardware.json` versionado (v1).
- Prioridad de producto: servicio local/headless fácil de operar, un cliente
  real y recuperación reproducible. Integraciones de APIs y motores sólo
  cuando aporten valor verificable; el Lab es herramienta de operación,
  no un catálogo generalista. Canales Stable/Candidate/Experimental y
  registro de evidencia son propuestas de evolución (ADR-003).
- Prioridad propuesta de validación: una GPU discreta con 8, 12, 16, 24 o
  32 GiB de VRAM nominal; rutas diferenciadas para memoria unificada Apple
  Silicon y CPU. Los perfiles de memoria del sistema existentes no cambian.
  La priorización no implica certificación ni soporte comprobado en esos
  equipos.

Fuera del alcance:

- Windows nativo, motores propios, cuantizador/formatos propios, descarga
  parcial de capas en el recomendador v1, multi-GPU, distribución de pesos,
  gateway cloud genérico y backends remotos en el onboarding. Registro LAN
  explícito de nodos independientes sólo como evaluación posterior al piloto;
  no implica memoria agregada ni administración remota de hosts.
- Exponer motores opcionales sin validar toda su ruta operativa conforme a
  ADR-001 D3; un parser implementado no equivale a onboarding soportado.
- Replicar un explorador de modelos, diseñar una GUI nueva antes de probar
  utilidad, ni perseguir una actualización automática de producción.
- DGX Spark, H100/A100, clusters y escenarios de datacenter como objetivos
  de validación de la edición comunidad: evaluación separada, sin promesa
  de soporte ni exclusión artificial por capacidad.

## Entregado (fundación, v0.1)

- Fundación del repositorio: proxy, Lab, recomendador, scripts de operación,
  perfiles de hardware y documentación (`a1774cd`).
- Producto renombrado a LLM LAN Server; `LIVETOKENS_API_KEY` conservado por
  compatibilidad (`01e6c16`).
- ADR-001 aceptado: resolución de motor, matriz de plataformas, motores
  opcionales y asistente de configuración (`8eb0474`).
- Suite de pruebas: 19 tests Python (autenticación, helpers, enrutamiento) y
  3 tests Rust; `pytest` declarado en `requirements.txt`.
- Guard de bind LAN (`scripts/api-host-guard.sh`, `scripts/run-api.sh`) para
  `make api`: host no loopback exige `LIVETOKENS_API_KEY`.
- `status.py` informa HTTP 401 en vez de caer al modelo configurado.
- `scripts/download-model.sh` con contrato `<repo> <filename> [destination-name]` sobre la CLI
  `hf`, sin aceptar licencias ni guardar credenciales.
- `src/server/files.py` con `usable_file` compartido; `list_available_models()`
  ya lo usa para `path` y `ple_file`.

## v0.2 — Cierre de la fundación (implementación del ADR-001)

Implementado. Suite ampliada a 47 tests Python (resolvedor, integridad de
visión, asistente simulado sin descargar pesos ni arrancar un motor real) y
3 tests Rust (selección de perfiles pequeños).

### Resolución de motor (ADR-001 D1)

- [x] Resolvedor compartido para `setup.sh` y `start-server.sh`: env →
      registro → PATH → build local → compilar como último recurso
      (`src/server/engine.py`; `status.py` y el Lab lo consumen también).
- [x] `setup.sh` deja de compilar llama.cpp cuando existe un binario válido
      (`--build` fuerza la compilación local).
- [x] `status.py` y el Lab reportan ruta, fuente y motivo del motor; si no hay
      motor, muestran el siguiente paso concreto en vez de solo el binario
      faltante.

### Integridad de visión (brechas del QA)

- [x] `list_available_models()` valida `mmproj` con `usable_file`; un modelo
      `vision: true` sin proyector no se anuncia como disponible.
- [x] `get_model_config()` absolutiza `mmproj` con la misma regla que `path`,
      `draft_model` y `ple_file`.
- [x] Prueba de regresión: `status.py` ante 401 nunca presenta el fallback como
      runtime ni como modelo activo (`test_status_reports_401_without_fallback`).

### Onboarding con asistente (ADR-001 D4)

- [x] Entrada `role: setup` en `config/models.yaml.example`: Gemma 3 1B de
      texto (`vision: false`, sin `mmproj`) y, como opción visual separada,
      Gemma 3 4B+ con `mmproj` emparejado del mismo repositorio GGUF.
- [x] Nombres de archivo GGUF/mmproj confirmados en el repositorio de origen
      antes de fijarlos en el registro; los del ADR son objetivos de
      configuración.
- [x] `scripts/assistant.py`: flujo guiado e idempotente — detectar entorno →
      resolver motor → presentar presupuesto y reserva del sistema → descarga
      explícita → actualizar el registro local ignorado con backup → arranque
      loopback → verificación de `/health` y `/v1/models`.
- [x] El asistente no acepta licencias, no guarda tokens, no expone LAN y no
      anuncia como cargado un modelo que solo está en YAML.
- [x] Smoke opcional `--vision`: PNG 1×1 → HTTP 200 con contenido no vacío
      cuando el modelo activo anuncie visión; `make smoke` sigue pasando.

### Documentación de plataformas (ADR-001 D2)

- [x] `docs/operations.md`: WSL2 como ruta Windows soportada; matriz macOS
      (Homebrew primero), Linux CPU (build por defecto) y CUDA opt-in; lista
      del trabajo nativo diferido; fricciones de Ollama (D3) y uso del
      asistente (D4).

## v0.3 — Validación y recomendador

- [ ] Validar estimaciones por arquitectura de modelo y contexto, incluyendo
      margen de seguridad y memoria disponible bajo carga: medir RSS, KV cache
      y pico de carga en macOS y Linux, y registrar el tamaño real de los
      archivos descargados.
      Herramienta de captura: `scripts/measure-memory.py`. Medido en macOS
      (Apple M4 Max, llama.cpp b13368 Metal, q8_0+FA): Gemma 3 1B Q4 @4K pico
      RSS 0.93 GiB (archivo 0.75 GiB); Qwen3-4B Q4 @4K 2.79 GiB, @8K 3.09 GiB y
      @16K 3.69 GiB (archivo 2.33 GiB); ΔKV ≈ 0.30 GiB/4K tokens, lineal hasta
      16K y consistente con el cálculo teórico q8_0. `profiles/hardware.json` ajustó pesos y KV de qwen3-4b-q4km
      a los valores medidos (~33% de margen); el overhead se conserva
      conservador (RSS de Metal no aísla asignaciones de GPU). Brecha
      Linux/CUDA cerrada ([`09e49c3`](https://github.com/dcalisaya/llm-lan-server/commit/09e49c348cfe93dc48581b06a3a1054b3c9449b5)): instalación limpia Ubuntu 24.04 (24.04.4 según propietario) + RTX 5070 Ti
      (16 GiB, driver 595, CUDA 13.2, build sm_120 de llama.cpp
      1.2.0-dev fd36a77) — Gemma 3 1B Q4 @4K: RSS pico 1.07 GiB y VRAM pico
      1311 MiB sobre baseline 240 (huella de GPU observable, a diferencia de
      Metal); chat 200, smoke E2E completo y parada limpia. Registros en
      `logs/measure-*.json` de cada máquina (locales). Faltan: más modelos y
      la comparativa directa CUDA vs Metal bajo la misma carga.
- [x] Lab presenta recomendaciones, requisitos y comandos para los perfiles de
      8, 12, 16 y 32+ GiB: el recomendador expone los cuatro tramos con
      `--all-profiles` (requisitos de memoria, reserva del sistema, estimaciones
      y comandos), el Lab los renderiza con el perfil de la máquina destacado y
      muestra los supuestos de `provenance`.
- [x] Validar instalación limpia Linux x86_64 **con CUDA** en Ubuntu 24.04
      + RTX 5070 Ti (16 GiB): opt-in documentado `GGML_CUDA=ON` +
      `CMAKE_CUDA_ARCHITECTURES=120` + `CUDA_TOOLKIT_ROOT`, build completo,
      resolvedor en fuente `local-build`, smoke E2E JSON/SSE y parada limpia
      (`09e49c3`). No repetir esta línea base salvo cambios/regresión.
- [ ] Validar instalación limpia dedicada Apple Silicon. La Mac Studio de
      desarrollo ya pasó onboarding, smoke y mediciones.
- [ ] Validar instalación limpia Linux x86_64 **sin CUDA** (build CPU).
- [x] Recomendaciones de versiones de drivers y motores; distinguir datos
      detectados de supuestos en el Lab y en la salida JSON del recomendador:
      `provenance` (detectado/supuesto) en el esquema v1 y visible en el Lab;
      guía de versiones de drivers y motores documentada en `operations.md`
      (la detección automática de versiones queda fuera del alcance).
- [x] Contrato de adaptador de backend documentado y versionado
      ([adapter-contract.md](adapter-contract.md), `src/server/adapters.py`,
      16 tests) para llama.cpp, Splash y mirai/uzu; habilita los motores
      opcionales de ADR-001 D3.
- [x] Migrar el proxy, `status.py` y el Lab a `get_adapter` sin cambiar las
      respuestas JSON ni SSE: `/runtime` y el catálogo del proxy usan los
      adaptadores, `status.py` la regla de salud del contrato; el Lab no
      consume cargas de backend (solo el resolvedor de motor). La
      normalización de errores del proxy conserva su envoltorio propio.

## Nuevo enfoque propuesto — del laboratorio al producto usable

Sujeto a revisión de [ADR-003](adr/003-product-first-operational-compatibility.md).
El cierre de CUDA permite pasar a un piloto sin duplicar esa validación.
Las líneas siguientes son prioridades, no fechas ni capacidades entregadas.
Mantener el trabajo v0.3 restante visible; avanzar en paralelo sólo con
pruebas acotadas que aporten al piloto.

### P0 — Primer servicio usable y uso real

- [x] Seleccionar una aplicación propia o flujo de desarrollo real (p. ej.
      LiveCMS/LiveCore o un cliente existente) y una tarea verificable
      no sensible, con medición de fricción actual y objetivo de aceptación.
      No modificar otros repositorios sin autorización específica.
      Cerrado (2026-12-27): cliente = flujo de desarrollo existente con
      cliente OpenAI-compatible (D-P0.1 opción a, pi); tarea verificable no
      sensible = extracción JSON con esquema en español sobre datos
      sintéticos (D-P0.2, validada 6/6 en qwen3-4b y qwen3:0.6b); objetivo
      de aceptación = puertas ADR-003 D1; línea base de fricción y primer
      evento real (401 por rotación de clave, resuelto) en
      `logs/pilot-journal.md` entrada 3.
- [x] Reutilizar asistente, consola y Lab para verificar el ciclo completo:
      detectar → elegir motor/modelo → presupuesto → iniciar → smoke →
      copiar endpoint → conectar cliente → estado/parada/recuperación.
      Reusar modelos ya instalados; no forzar descargas ni GUI. Mostrar
      siguiente acción concreta cuando falle.
      Ciclo verificado paso a paso en el nodo estable (2026-12-27):
      detectar/elegir/presupuesto (`assistant.py --check`), iniciar
      (`start-server-bg.sh`), smoke (`smoke.py` JSON+SSE), copiar endpoint
      y conectar cliente (consumo real LAN `liveapi_18`), estado/parada
      (`console.py status`, `stop-server.sh`); siguiente acción concreta en
      fallos (campo `next_action`; incidente 401 con recuperación
      documentada). Modelos ya instalados, sin descargas forzosas ni GUI.
      La recuperación de versión estable (rollback) es el ensayo Candidate
      de P1; el flujo guiado integrado lo valida el piloto (ítem siguiente).
- [x] Completar decisión operativa de Ollama: piezas (i) etiqueta de
      `/runtime` vía estado `BACKEND` + (ii) `start-ollama-bg.sh` /
      `make ollama-bg` con ownership del daemon, implementadas y validadas en
      el nodo estable (2026-12-27, diario del piloto entrada 1); (iii)
      onboarding aplazado por decisión D-P0.3. Estado/modelo realmente activo
      y errores confirmados sin romper JSON/SSE. La validación expuso y
      corrigió una regresión de `get_adapter()` (prueba de regresión añadida).
      Seguimiento pendiente: smoke con varios modelos instalados en Ollama.
- [ ] Cerrar brechas de instalación v0.3 (CPU-only y Apple limpia según
      disponibilidad). Ampliar ensayos al M1/M5 16 GiB y perfiles con
      recursos estrechos en cuanto existan motores compatibles. No marcar
      RX 580/Hackintosh como soporte certificado.
- [ ] Pilotar el flujo elegido durante al menos cinco jornadas de una semana:
      éxito funcional, tiempo a primer servicio, intervenciones y fallos;
      verificar que mejora una necesidad real. Si no aporta utilidad,
      corregirlo antes de agregar motores o interfaces.
      En curso: consumo real LAN autenticado operativo (entrada 3 del
      diario, jornada 1 registrada con plantilla); las jornadas se acumulan
      en `logs/pilot-journal.md` hasta la puerta ADR-003 D5.

### Plan de ejecución de P0 (propuesto; pendiente de aprobación del propietario)

Secuencia con dependencias:

1. **Decisiones del propietario** (bloquean el piloto; opciones y
   recomendación abajo). Estado: D-P0.1 **decidida (opción a)**; D-P0.2 y
   D-P0.3 **aprobadas según recomendación** (extracción JSON como primera
   tarea; Ollama (i)+(ii) ahora), con la condición de validar el flujo
   primero en el nodo estable de desarrollo.
2. **Brechas v0.3 ejecutables ya**: build CPU-only en la RTX 5070 Ti (cierra
   el ítem «sin CUDA» de instalaciones limpias); instalación limpia Apple
   dedicada cuando exista equipo libre (no bloquea el piloto).
3. **Flujo piloto en el nodo estable** (Mac Studio M4 Max #1): ciclo
   completo asistente → consola → smoke → cliente real, midiendo la fricción
   frente al flujo anterior.
4. **Cinco jornadas de piloto** (M1/M5 16 GiB como ensayos de perfiles
   estrechos en paralelo): diario local en `logs/pilot-journal.md` (ignorada
   por Git) con tiempo a primer servicio, intervenciones, fallos y utilidad;
   resumen no sensible al cerrar la puerta.
5. **Puerta ADR-003 D5**: continuar, corregir o diferir con decisión
   explícita; P1 sólo tras la puerta.

Asignación de máquinas (detalle en ADR-003 D2): M4 Max #1 desarrollo/estable
y piloto; M4 Max #2 canario Candidate (P1); M1/M5 perfiles estrechos;
5070 Ti línea base CUDA (cerrada en `09e49c3`) + build CPU + Basalt (P2);
RX 580 experimentos futuros no programados (conversión a Linux/Vulkan:
decisión del propietario).

Decisiones que desbloquean el piloto:

- **D-P0.1 Aplicación/flujo piloto — DECIDIDO (propietario, 2026-12-27):
  opción (a).** Flujo de desarrollo existente con un cliente
  OpenAI-compatible: apuntar la configuración del cliente al endpoint local
  sin modificar repos. LiveCMS/LiveCore como cliente (opción b) sólo si (a)
  aporta. La primera tarea verificable queda sujeta a D-P0.2.
- **D-P0.2 Primera tarea verificable — APROBADA (propietario,
  2026-12-27): extracción JSON** con esquema en español sobre datos
  sintéticos (la tarea de código queda segunda).
- **D-P0.3 Exposición operativa de Ollama — APROBADA (propietario,
  2026-12-27): piezas (i)+(ii) ahora** (etiqueta correcta de `/runtime`
  para backends de solo catálogo y `start-ollama-bg.sh` con ownership de su
  daemon); la opción de onboarding (iii) sólo si el piloto demanda un
  segundo motor (evita ampliar alcance antes de la puerta D5). Piezas
  (i)+(ii) **implementadas y validadas** en el nodo estable (2026-12-27).

Nada de este plan se ejecuta sin aprobación; los ítems P0/P1/P2 siguen
siendo prioridades, no compromisos.

### P1 — Compatibilidad verificable y actualización segura

- [ ] Evaluar TensorFold como siguiente motor candidato bajo ADR-001 D3;
      usar una instalación elegida y modelo compatible; probar contrato,
      salud, ownership, auth, JSON/SSE, recuperación y cliente. Conservar
      llama.cpp como base y verificar Splash/mirai por versión real.
- [ ] Trackear y evaluar NVIDIA Hyperflare (Flare) como motor candidato
      Blackwell para la RTX 5070 Ti (SM120), junto a TensorFold/Basalt bajo
      ADR-001 D3. Servidor de inferencia local first-party de NVIDIA
      (Apache-2.0; serve desde Rust/Helios sin Python, con build vía
      PyTorch/Ignition); expone API OpenAI-compatible y amplia:
      `/v1/chat/completions`, `/v1/completions`, `/v1/responses` (Responses
      API), `/v1/messages` (Anthropic), `/v1/embeddings`, `/v1/rerank` e
      imagen/vídeo/audio, con `tools`/`tool_choice`/`response_format`/
      `reasoning_effort` — cubre de origen las capacidades del piloto (ítem
      siguiente). Sirve *prepared cores* (pesos + kernels + CUDA graphs
      compilados, específicos de arquitectura GPU y firmados por publisher),
      no GGUF: la fricción de ownership/distribución es mayor que la de
      Ollama. Límites duros: solo Blackwell (SM103/SM120/SM121; no aplica a
      las Macs del propietario ni a AMD/CPU), cobertura de modelos curada
      (recetas) y proyecto muy joven de iteración rápida (26 releases en
      ~2 meses, v0.8.0). Postura del propietario (2026-12-27): trackear
      activamente y no descartar por joven — “hoy un software puede
      levantarse en 7 días con agentes frontier; este repositorio es joven
      pero está avanzado”. Acción: vigilar releases; al estabilizarse,
      evaluar un adaptador bajo ADR-001 D3 (verificar endpoints de
      catálogo/salud y resolver ownership de cores) y compararlo contra
      Basalt/llama.cpp-CUDA con cargas equivalentes en la 5070 Ti. No
      adoptar aún como dependencia central.
- [ ] Priorizar los endpoints o capacidades que el piloto necesita:
      Responses API, Anthropic Messages, tools/JSON estructurado,
      visión o Embeddings cuando el motor/modelo lo permita. No inferir
      compatibilidad de la API ni alterar silenciosamente el modelo.
- [ ] Reutilizar runner/medición existentes (hoy smoke de fragmentos de
      código y tiempo E2E, no evaluación de corrección ni decode puro);
      añadir pruebas funcionales de tarea, TTFT/prefill/decode cuando se
      observen, memoria, fallos y huellas reproducibles. Comparar CUDA
      vs Metal con cargas equivalentes y más modelos, no prometer cifras.
- [ ] Ensayar versión Candidate en nodo de laboratorio frente a Stable
      (dos Mac Studio equivalentes según inventario del propietario):
      versión/artefacto fijados, smoke y prueba real, promoción explícita,
      recuperación y verificación posterior. Mantener Experimental
      separado. Registrar estado por combinación, no sólo nombre de motor.
- [ ] Diseñar detección opt-in de releases/cambios oficiales, sin descargar
      modelos, instalar releases ni enviar inventario/prompt por defecto;
      mantener modo offline. Day-Zero es objetivo de detección temprana,
      no compromiso de soporte el día que se publica una versión.

### P2 — Experimentos acotados y extensión sólo si aportan valor

- [ ] Basalt en RTX 5070 Ti y receta TensorFold-FITQ fijada por un
      `ENGINE_PIN.json` (propuesto): comparar una carga real con la línea base,
      medir RAM/VRAM/contexto y calidad; distinguir fork/engine upstream.
      FITQ es formato/cuantizador, no otro servidor; no implementar
      conversión masiva. Requisitos documentados/prestaciones de terceros
      no son validación local. Decidir integrar o descartar con evidencia.
- [ ] Inventariar una muestra de modelos por tarea y tramo de GPU usando
      referencias CanIRun.ai/`runai` bajo [ADR-002 (propuesto)](adr/002-external-catalog-interoperability.md):
      verificar origen, variantes, unidades y licencias.
      Evaluar importación JSON manual/opt-in con fallback offline sólo si
      mejora el flujo frente a los perfiles ya incluidos. No clonar
      catálogos, añadir dependencias obligatorias ni redistribuir sin
      verificar derechos; un adaptador `runai` requiere decisión aparte.
- [ ] Tras probar uso compartido, estudiar límites de recursos, colas y
      registro explícito de uno o dos nodos LAN independientes, con
      autenticación, control de alias y recuperación. Sin agregación de
      memoria, administración remota ni enrutamiento automático en v1.
      No afirmar adaptación automática, concurrencia ni soporte multinodo
      hasta disponer de evidencia y decisión arquitectónica específica.

## Diferido (sin fecha)

- Windows nativo: rama de detección en `src/lab/hardware.py`, gestión de PIDs
  con `Get-NetTCPConnection` y validación del proceso dueño, RAM vía APIs de
  Windows en el recomendador Rust, alternativa a `make`, y revisión de scripts
  de setup, arranque, apagado y descarga en una instalación limpia
  (ADR-001 D2).
- Otros motores opcionales sin caso de uso ni pruebas que los justifiquen.
  Ollama deja de figurar como integración puramente diferida: su
  `OllamaAdapter` está registrado y validado contra daemon real (0.40.26);
  smoke admite backends sin `/health`. La decisión de exposición (CLI/daemon,
  no App; onboarding, arranque y etiqueta de `/runtime`) pasa a P0.
- Descarga parcial de capas y configuraciones multi-GPU en Linux: fuera del
  esquema v1 del recomendador; requeriría un `hardware.json` v2 documentado.

## Principios permanentes

- El proxy permanece agnóstico al modelo y al motor; las respuestas JSON y SSE
  se preservan intactas.
- Las recomendaciones son estimaciones; los esquemas de entrada y salida se
  documentan y versionan.
- Nunca descargar ni borrar pesos sin petición explícita; la aceptación de
  licencias y las credenciales quedan bajo control de la persona.
- Plataformas explícitas: reportar campos de hardware desconocidos en vez de
  adivinar.
- Loopback por defecto; acceso LAN solo con host explícito y
  `LLM_LAN_API_KEY` (alias anterior admitido).

### Piloto de recuperación en Linux NVIDIA — preguntas 1 y 3 de ADR-004

En Ubuntu 24.04 x86_64 sin Git ni entorno virtual, el diagnóstico identificó CPU, RAM disponible, VRAM y archivos GGUF anidados. Para inspeccionar un respaldo sin copiarlo ni activar modelos, ejecuta desde el proyecto:

```bash
LLM_MODELS_DIR="/ruta/al/respaldo/models" bash scripts/install.sh --check
```

La variable solo controla el inventario. La clasificación de proyectores depende del nombre del archivo. Dos ejecuciones de `bash scripts/install.sh --proxy-only` conservaron el contenido de la configuración y del registro. Quedan pendientes el presupuesto de memoria por contexto, el registro del modelo, la validación de CUDA y la inferencia JSON y SSE por el proxy antes de declarar SERVICE_READY.

### Motor CUDA y actualización de llama.cpp — preguntas 1 a 5 de ADR-004

En Ubuntu x86_64 con NVIDIA, ejecuta `bash scripts/prepare-cuda.sh` para preparar el candidato b13368 de CUDA 12.8 en un directorio aislado. Descarga unos 800 MiB, verifica ambos SHA-256 y comprueba que el motor enumera un dispositivo CUDA. Para probarlo, usa la ruta indicada en el campo `llama_cpp_path` del modelo local. Conserva la ruta anterior para volver a ella. Una variable LLAMA_CPP_PATH tiene prioridad sobre el registro.

Con el entorno preparado, ejecuta `make engine-check` o `make engine-check MODEL_NAME=nombre-del-modelo`. La consulta manual a GitHub compara el número de compilación local con la versión estable y con las compilaciones recientes. No instala actualizaciones ni certifica compatibilidad. Si trabajas sin conexión, omite esta consulta.

Piloto de texto con Muse-Glimmer 30B IQ3_XXS a 2048 tokens en RTX 5070 Ti. La petición inicial con 64 tokens devolvió contenido vacío. Con 512 y esfuerzo bajo se obtuvo el resultado correcto por JSON y SSE a través del proxy en dos arranques, el segundo desde el registro. Se detuvieron los procesos propios. Pendientes la comparación con otro motor, visión, estabilidad prolongada, promoción y reversión de una actualización. La compilación desde fuentes fijada a fd36a77 es una ruta independiente pendiente de revalidación.

### Comparación CUDA y retorno al motor configurado — preguntas 2, 4 y 5

Muse-Glimmer 30B IQ3_XXS, texto, 2048 tokens de contexto, temperatura cero, esfuerzo bajo, límite de 512. Cinco arranques alternos b13368 → b13865 → b13368 → b13865 → b13368. Las 20 respuestas del proxy (10 JSON y 10 SSE) dieron 42 para 17 + 25. El registro permaneció idéntico. La generación observada fue de 65,1–66,5 y 66,9–67,2 tokens/s respectivamente. La primera solicitud de b13865 tardó 4,24 s y al reiniciar, 1,23 s. Sin atribuir causalidad. Se conserva b13368 como selección local. Pendientes la promoción persistente y su reversión, la continuidad durante el cambio y cargas variadas. Véase [operación](operations.md#probar-otra-versión-cuda-sin-cambiar-el-registro).

### Consola por SSH — preguntas 1, 3, 4 y 5

Desde el menú se probó b13865 y se volvió al arranque normal b13368 con contexto de 2048 tokens. Ambas versiones resolvieron una suma por JSON y SSE desde el proxy y liberaron los puertos tras la parada. Recomendaciones Rust del catálogo verificadas en macOS. Faltan el binario Rust en el piloto Linux y la promoción persistente desde el menú.

### Panel Rust por SSH — preguntas 1, 3 y 4

Se eligió Ratatui con controlador de operaciones compartido para conservar la navegación por teclado, los comandos directos y el menú clásico para terminales sin TTY. El panel usa el contrato local snapshot v1. En Linux x86_64, una sesión con pseudoterminal por SSH abrió el recomendador Rust, inició el modelo local, verificó la suma por JSON y SSE en el proxy, canceló una parada y confirmó la siguiente. Ambos puertos quedaron libres. Pruebas de renderizado en cuatro tamaños en macOS y Linux. El recomendador ya está compilado en el piloto. Pendientes distribución de binarios verificados, interacción nativa para las acciones que aún abren texto y validación de usabilidad con operadores.

### Consola y recomendador en un ejecutable — preguntas 1, 3 y 5

En Linux x86_64 se sustituyeron dos directorios de compilación Rust (746 archivos, 173 MiB) por un único ejecutable de 856 KiB. La cifra excluye Python, perfiles, scripts, motores y pesos. La opción 9 utiliza la biblioteca Rust directamente. El Lab y la CLI consumen el mismo ejecutable. Se comparó el JSON v1 de todos los perfiles con la salida anterior en macOS y Linux. Pendientes empaquetado multiplataforma y reducción de las dependencias de operación.

### Diagnóstico e inventario nativos — preguntas 1, 3 y 4

El panel Ratatui, el diagnóstico, el inventario del registro y el cálculo de recomendaciones se ejecutan en Rust. En macOS Apple Silicon y Linux x86_64 se probaron 12 casos Rust por plataforma. En Linux la consola identificó el único modelo con pesos presentes, diferenció un proxy degradado y verificó el estado conectado al iniciar una instancia aislada. El cliente recibió la suma correcta en JSON y SSE. El binario Linux con lectura YAML ocupa aproximadamente 1,1 MiB. Quedan en Python y Bash la operación del servicio, el preflight de instalación y el descubrimiento de archivos sin registrar.

### Supervisor local en Rust · preguntas 3 y 4

En Linux con CUDA se verificaron el inicio de llama.cpp, el reinicio con los
mismos puertos y la parada desde la CLI. El proxy devolvió 42 para 17 + 25
en JSON y SSE. La parada liberó ambos puertos de prueba y conservó un proxy
ajeno al supervisor. Quedan pendientes la prueba del ciclo completo en macOS,
la validación con un cliente de desarrollo y la comprobación de SERVICE_READY
desde una instalación limpia.

### Proxy OpenAI en Rust · preguntas 3 y 4

Las pruebas HTTP en macOS y Linux cubren autenticación, catálogo, errores,
SSE incremental y arranque sin entorno Python. En Linux con llama.cpp y CUDA
el asistente verificó el catálogo y la inferencia respondió 42 para 17 + 25
por JSON y SSE con el identificador público. Falta validar otros motores con
cargas reales y el recorrido completo hasta SERVICE_READY en instalación limpia.

### Identidad pública y parada local · preguntas 3, 4 y 5

Las pruebas HTTP de macOS y Linux verifican la prioridad de LLM_LAN_API_KEY,
la compatibilidad con la clave anterior y el rechazo de paradas sin PID
registrado. La identidad pública admite API_MODEL_ID para conservar los
clientes existentes. Queda pendiente validar la selección del equipo desde
varios clientes LAN y las paradas de motores que delegan el puerto a un hijo.

### Identidad del nodo y control independiente · preguntas 3 y 4

Una prueba automatizada en macOS y Linux cambió entre dos modelos simulados,
rechazó un destino incorrecto y mantuvo el motor al detener el proxy. En Linux
con CUDA se verificaron dos cargas de Muse-Glimmer con el mismo proxy y una
respuesta final de 42 por JSON y SSE. Entre cargas, el proxy devolvió HTTP 503.
Falta validar varios clientes LAN simultáneos, el cambio entre pesos reales
distintos y el recorrido completo de instalación limpia hasta SERVICE_READY.

### Próxima medición por rol · preguntas 1 y 2

Comparar primero motores en el mismo equipo con los mismos pesos, cuantización,
contexto, plantilla, parámetros de generación y concurrencia cuando sea posible.
Si cambian los pesos o la plantilla, informar el resultado como combinación
de modelo y motor. Registrar versiones, límites de memoria y errores. Ejecutar
por el proxy una carga en frío y al menos cinco repeticiones en caliente por
tarea, alternando el orden. Separar la espera en cola, el tiempo hasta el primer
token visible, la duración total, los tokens por segundo y la memoria máxima.
Marcar los datos no medibles como desconocidos.

| Rol | Prueba propuesta | Criterio principal |
|---|---|---|
| Programación | Corregir fallos en proyectos de prueba aislados con tests ocultos | Tareas que pasan todas las pruebas sin regresiones |
| Asistente | Responder preguntas sobre material proporcionado y seguir restricciones | Exactitud, fidelidad a las fuentes y cumplimiento de instrucciones |
| Automatización HTTP | Extraer campos y elegir herramientas simuladas sin efectos externos | JSON válido, argumentos correctos y ausencia de acciones indebidas |

Comparar calidad y tasa de errores antes de velocidad y consumo. Repetir con
uno y varios clientes, registrar saturación y comprobar que las respuestas SSE
terminan. No recomendar un ganador para un rol sin resultados comparables.
