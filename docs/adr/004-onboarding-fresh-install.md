# ADR-004: Onboarding seguro, consciente de plataforma y viabilidad

- **Estado:** Aceptado por el propietario (2026-12-27). Implementación parcial: `scripts/install.sh` existe con preflight de solo lectura, `--check` y `--proxy-only` verificados en Apple Silicon; quedan pendientes la viabilidad por presupuesto/tarea, las instalaciones limpias de Linux CPU y Apple Silicon dedicadas y las brechas de consentimiento del asistente (ver ROADMAP).
- **Ámbito:** instalación nueva, diagnóstico, primer servicio y criterios permanentes de aceptación del producto.
- **Relación:** [ADR-001](001-engine-platform-assistant.md), [ADR-003 (propuesto)](003-product-first-operational-compatibility.md). No aprueba automáticamente ADR-003 ni amplía la matriz certificada.

## D1 — Preflight antes de invertir tiempo o modificar el equipo

Un único punto de entrada tras clonar y revisar el código: `bash scripts/install.sh` (implementado en su primera etapa). El diagnóstico inicial es de solo lectura, sin venv, descargas, compilación ni cambios de configuración. Reutilizar una sonda stdlib compartida con setup/asistente/Lab; no duplicar reglas. Detectar OS y versión, arquitectura real (incluida traducción Rosetta), WSL2, CPU, RAM total y disponible, presión de memoria cuando observable, GPU y aceleración, VRAM total/libre por GPU, drivers/toolkit, espacio libre en destino, herramientas y versiones, motores instalados y modelos locales conocidos. No sumar RAM y VRAM ni memorias de distintas GPU. Unknown es explícito; una GPU detectada no demuestra aceleración funcional.

Evaluar la tarea solicitada (texto por defecto; visión opcional), contexto, pesos, KV cache, overhead, reserva OS, disco para artefactos y temporales, y compatibilidad de versión/arquitectura. No exigir GPU ni un mínimo universal de RAM sin evidencia; no convertir perfiles de 8/12/16/32 GiB en certificación. Resultado por configuración:

- VIABLE_ESTIMATED: presupuesto conservador y ruta compatible; falta prueba real.
- VIABLE_VERIFIED: evidencia reproducible para la combinación y tarea, y comprobación actual de recursos; no garantiza toda carga futura.
- CONDITIONAL: falta requisito, margen insuficiente para la opción preferida o dato crítico desconocido; mostrar alternativa y condición concreta. No continuar automáticamente.
- NOT_VIABLE: incompatibilidad conocida o ningún candidato cabe en presupuesto seguro; detener instalación completa antes de mutar, explicar límite y opciones. No vender expectativas falsas.

Un requisito remediable no equivale a hardware inviable. Ofrecer diagnóstico sin instalar; si no se puede determinar viabilidad, decirlo. La prueba de inferencia real es la última puerta, no la detección de un binario.

## D2 — Ruta específica por plataforma

| Plataforma | Ruta inicial | Condición |
| --- | --- | --- |
| macOS Apple Silicon | Reusar llama-server compatible; Homebrew primero si falta; build Metal explícito como último recurso | Verificar arquitectura, versión, soporte Metal y presupuesto unificado; no instalar Homebrew automáticamente |
| macOS Intel | Ruta x86_64 según ADR-001; CPU o aceleración realmente comprobada | No asumir equivalencia con Apple Silicon; evidencia pendiente por combinación |
| Linux x86_64 CPU | Reusar binario compatible o build CPU fijado y autorizado | Verificar compilador, CMake, RAM, disco y capacidades CPU |
| Linux NVIDIA | CUDA opt-in, o CPU si viable y elegido | Verificar GPU, driver, toolkit, arquitectura CUDA y build; no instalar drivers ni elegir CPU silenciosamente |
| WSL2 | Ruta Linux dentro de WSL2 | Verificar entorno y acceso real a GPU si se solicita; Windows nativo fuera de v1 |
| Otros / RX 580 / Hackintosh | Diagnóstico y ruta experimental solo si existe evidencia y autorización | No prometer soporte ni compilar automáticamente |

El setup directo también debe validar plataforma y requisitos antes de efectos laterales; flags inválidos fallan antes de pip, copia o build. No usar sudo ni modificar sistema. Mostrar comandos específicos del OS y distribución; si no se conoce, no inventar. Reusar motor existente solo tras comprobar versión/capacidades; resolver ruta no equivale a elegir el mejor motor. Ollama conserva su operación existente; onboarding de segundo motor sigue sujeto a D-P0.3.

## D3 — Flujo, consentimiento y estados

Aprobar instalador dedicado que delega en setup, asistente, consola y smoke. Clone-then-run; diferir curl|bash hasta releases fijados y verificables. Cargo opcional para preparar el entorno; recomendación completa requiere recomendador disponible (binario verificable futuro o build explícito). Sin él, mostrar diagnóstico limitado, no simular recomendaciones. Priorizar modelos locales compatibles, luego catálogo local curado, y descubrimiento externo opt-in conforme ADR-002; no crear catálogo independiente como dependencia. Gemma 3 1B texto es fallback de diagnóstico, no obligación; visión 4B+ separada con proyector y soporte real. No exigir un modelo nuevo si uno instalado satisface la tarea.

`--check` no escribe ni arranca; `--proxy-only` prepara base y termina sin asistente, motor ni descarga; `--yes` solo confirma acciones rutinarias de bajo riesgo, jamás compilación, instalación de sistema, licencias, descargas, cambios de modelo activo o LAN. Confirmación específica o acción manual para esas operaciones. Sin TTY y sin autorización, detener con acción siguiente. No guardar tokens HF; no exponer LAN implícitamente ni siquiera al reutilizar .env; preservar configuración existente y no detener procesos ajenos.

Estados: DIAGNOSED, CONFIGURED, ENGINE_READY, MODEL_READY, BACKEND_READY, SERVICE_READY; bloqueos/cancelaciones separados con motivo y next_action. El modo completo solo devuelve éxito si SERVICE_READY; check y proxy-only tienen éxito propio explícito, nunca se presentan como servicio operativo. Backend sano no basta: arrancar/verificar proxy loopback, autenticar si corresponde, comprobar alias público, ejecutar inferencia JSON y SSE desde el proxy y una tarea verificable. Si falla, preservar/restaurar estado previo, limpiar solo procesos propios y reportar error. No ocultar HTTP 401, 503 ni fallos de capacidad. No sustituir modelo/calidad sin autorización.

## D4 — Cinco preguntas permanentes de aceptación

| Pregunta | Evidencia exigida |
| --- | --- |
| 1. ¿Qué modelos puedo ejecutar realmente? | Inventario local y candidatos con presupuesto, contexto, formato, licencia/procedencia, estado estimado/medido y límites; inferencia real para afirmar verificado. |
| 2. ¿Qué motor funciona mejor en mi equipo? | Comparar candidatos compatibles con tarea, modelo/configuración equivalentes cuando sea posible, calidad funcional, TTFT, latencia, throughput, memoria y estabilidad; si no hay comparación, declarar mejor opción conocida o no evaluado, nunca mejor absoluto. |
| 3. ¿Cómo inicio un servicio sin configurar decenas de parámetros? | Instalación limpia por OS, preflight antes de cambios, defaults seguros, flujo idempotente, diagnóstico accionable y tiempo/intervenciones hasta SERVICE_READY. |
| 4. ¿Cómo conecto mis aplicaciones a ese servicio? | URL del proxy, ID público real, instrucciones de autenticación sin exponer secretos, JSON/SSE y cliente real con tarea verificable; LAN opt-in y autenticada. |
| 5. ¿Cómo actualizo sin romper lo que ya funciona? | Versiones y configuración fijadas, Stable/Candidate/Experimental, prueba aislada, promoción explícita, rollback demostrado y smoke/cliente posterior; sin borrar pesos ni actualizar automáticamente. |

Cada hito debe registrar qué preguntas responde, evidencia y pendientes; no exigir completar todas para un cambio incremental, pero no declarar producto completo hasta superar las cinco. Mantener cinco jornadas del piloto y puertas de ADR-003 como plan de validación, sin declarar su cierre.

## D5 — Pruebas y alcance

Pruebas unitarias/contrato con sondas simuladas y pruebas de instalación física separadas. Cubrir OS/arquitectura no soportados, RAM/VRAM/disco insuficientes, datos desconocidos, herramientas faltantes, CUDA incompatible, flags, no TTY, consentimiento denegado, registro ausente/corrupto, motor/proxy caído, 401, puerto ocupado, reinicio y rollback. Probar macOS Apple Silicon limpio y Linux CPU limpio pendientes; preservar evidencia CUDA existente y repetir solo si cambio/regresión. Medir tiempo a primer servicio, intervenciones, errores y utilidad. No afirmar soporte por simulación.

Esta decisión no implementa instalador ni actualizador, no autoriza descargas, builds, nuevos motores, GUI, multi-GPU ni cambios de producción. La guía enlazada especifica tareas de implementación y pruebas.
