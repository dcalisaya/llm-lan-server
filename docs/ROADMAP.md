# Hoja de ruta

Documento viviente. La [visión de producto](PRODUCT_VISION.md) presenta las hipótesis futuras; este documento mantiene el plan de trabajo vigente. Decisiones arquitectónicas vigentes:
[ADR-001](adr/001-engine-platform-assistant.md). Las etiquetas de versión son
planes de trabajo, no compromisos de fecha: cada hito cierra cuando pasan sus
criterios de aceptación.

## Alcance de la edición comunidad

Dentro del alcance:

- macOS (Apple Silicon y x86_64) y Linux x86_64, con CUDA opt-in.
- Windows vía WSL2; el camino nativo queda fuera de v1 (trabajo diferido en
  ADR-001 D2).
- llama.cpp como motor base; Splash y mirai/uzu cuando ya estén instalados.
- Proxy OpenAI-compatible agnóstico al modelo y al motor, loopback por defecto.
- Recomendador Rust con esquema `hardware.json` versionado (v1).
- Prioridad propuesta de validación: una GPU discreta con 8, 12, 16, 24 o
  32 GiB de VRAM nominal; rutas diferenciadas para memoria unificada Apple
  Silicon y CPU. Los perfiles de memoria del sistema existentes no cambian.
  La priorización no implica certificación ni soporte comprobado en esos
  equipos.

Fuera del alcance:

- Windows nativo, motores propios, descarga parcial de capas, multi-GPU,
  distribución de pesos y backends remotos en el onboarding.
- Motores opcionales (Ollama y similares) hasta que se validen conforme al
  contrato de adaptador y se resuelvan las fricciones de ADR-001 D3.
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
      Linux/CUDA cerrada: instalación limpia Ubuntu 24.04 + RTX 5070 Ti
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
- [ ] Validar instalaciones limpias en Apple Silicon y Linux x86_64 con y sin
      CUDA.
      Progreso: Linux x86_64 **con CUDA** validado en instalación limpia
      (Ubuntu 24.04 + RTX 5070 Ti: opt-in documentado `GGML_CUDA=ON` +
      `CMAKE_CUDA_ARCHITECTURES=120` + `CUDA_TOOLKIT_ROOT`, build completo,
      resolvedor en fuente `local-build`, smoke E2E, parada limpia). Apple
      Silicon validado en la Mac Studio de desarrollo (onboarding completo +
      smoke + mediciones), no en instalación limpia dedicada. Pendiente:
      camino **sin CUDA** (build CPU) en Linux.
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

## Siguiente investigación propuesta — catálogo externo y evidencia operativa

Sujeta a revisión de [ADR-002 (propuesto)](adr/002-external-catalog-interoperability.md).
No sustituye el cierre de v0.3 ni incorpora dependencias o compatibilidad
nueva. Priorizar los perfiles de consumo y profesionales personales.

- [ ] Cerrar la línea base v0.3 en el hardware disponible; dejar explícitos
      los equipos sin acceso para pruebas y las limitaciones de memoria.
- [ ] Inventariar una muestra de modelos útiles por tarea y tramo de GPU:
      referencia CanIRun.ai / `runai` y verificación en fuentes originales,
      procedencia, unidades, licencias y variantes; sin redistribución no
      aclarada. Mantener los datos locales conservadores como fallback.
- [ ] Evaluar una importación manual y opt-in de metadatos JSON; definir
      normalización, integridad, caducidad, manejo de errores y operación
      offline sin modificar el contrato v1 existente. Decidir si se
      justifica ampliar cobertura antes de implementar un importador.
- [ ] Extender la validación con las herramientas de medición existentes:
      contexto, memoria, latencia, generación, huella reproducible y errores;
      distinguir referencias/estimaciones de mediciones reales. Comparar
      utilidad contra los perfiles actuales antes de aceptar nuevas fuentes.
- [ ] Como hipótesis operativa posterior, estudiar límites, colas y políticas
      de selección según la evidencia de uso compartido por pequeños
      equipos; no afirmar concurrencia, adaptación automática ni soporte
      de otros motores sin pruebas. Un adaptador de `runai` requerirá su
      propia evaluación bajo ADR-001 D3, no el importador de metadatos.

## Diferido (sin fecha)

- Windows nativo: rama de detección en `src/lab/hardware.py`, gestión de PIDs
  con `Get-NetTCPConnection` y validación del proceso dueño, RAM vía APIs de
  Windows en el recomendador Rust, alternativa a `make`, y revisión de scripts
  de setup, arranque, apagado y descarga en una instalación limpia
  (ADR-001 D2).
- Integración de Ollama y otros motores opcionales: solo después del contrato
  de adaptador, resolviendo las tres fricciones de ADR-001 D3 (modelo activo
  único, ausencia de `/props`, registro y ciclo de vida propios). Operación
  por consola (CLI + daemon), sin dependencia de la App de macOS (ADR-001 D3).
  Estado: `OllamaAdapter` implementado, registrado y validado contra daemon
  real (0.40.26); smoke soporta backends sin `/health`. Pendiente: decisión de
  exposición (onboarding, scripts de arranque y etiqueta de `/runtime`).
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
  `LIVETOKENS_API_KEY`.
