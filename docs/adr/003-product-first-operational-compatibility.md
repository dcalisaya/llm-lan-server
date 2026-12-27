# ADR-003: Producto operativo primero y compatibilidad continua

- **Estado:** Propuesto para revisión del propietario; no implementa capacidades.
- **Fecha:** 2026-12-27
- **Ámbito:** edición comunidad, experiencia mínima usable, integración de
  motores, validación en hardware real y actualización segura.
- **Relación:** complementa [ADR-001](001-engine-platform-assistant.md) y
  [ADR-002 (propuesto)](002-external-catalog-interoperability.md). No altera
  contratos vigentes ni convierte hipótesis en prestaciones soportadas.

## Contexto y decisión propuesta

LLM LAN Server — Private AI Inference Infrastructure debe resolver una
necesidad recurrente del propietario y de pequeños equipos: convertir
equipos existentes en un servicio privado de inferencia que sea fácil de
operar y actualizar sin romper clientes. No se mide el éxito por cantidad de
motores, modelos, commits o archivos generados, sino por uso real,
reproducibilidad y recuperación.

La fundación Rust/Python, Lab, asistente, proxy FastAPI y adaptadores ya
existe. El commit [`09e49c3`](https://github.com/dcalisaya/llm-lan-server/commit/09e49c348cfe93dc48581b06a3a1054b3c9449b5)
cierra la instalación limpia Linux/CUDA en Ubuntu 24.04 (24.04.4 según
el propietario), RTX 5070 Ti 16 GiB, driver 595, CUDA 13.2, llama.cpp
1.2.0-dev fd36a77 sm_120: Gemma 3 1B Q4 @4K, HTTP 200, smoke E2E JSON/SSE
y parada limpia. No certifica otros modelos, drivers, motores o equipos.
El [roadmap v0.3](../ROADMAP.md#v03--validación-y-recomendador) conserva
la evidencia, la ruta CPU y la comparación Metal/CUDA pendientes.

## D1 — Un producto que se usa, no otra plataforma genérica

Ruta mínima: diagnosticar → conectar un motor/modelo utilizable (ya
instalado o descarga explícita) → configurar un presupuesto seguro →
arrancar → probar inferencia real → copiar el endpoint y conectar una
aplicación → consultar estado → detener/recuperar. Mantener un modo
guiado sencillo y un modo de control por CLI/headless; reutilizar
`scripts/assistant.py`, `scripts/console.py`, `src/lab/` y `make`
antes de añadir otro asistente, aplicación de escritorio o panel.
La interfaz de operación debe ayudar a resolver errores y no esconderlos
detrás de diagnósticos genéricos.

Primer piloto interno: elegir **una** aplicación real de Live Developer
(LiveCMS/LiveCore si el propietario lo decide, o un flujo de desarrollo
con cliente existente). Comenzar con una tarea reproducible en español,
datos sintéticos/no sensibles y resultado verificable: extracción JSON
con esquema, generación editorial controlada o una tarea de código con
prueba de aceptación. No modificar esos repositorios por este ADR.

El proxy hoy atiende un backend activo y Chat/Completions. Mantener
`/v1/models`, `/v1/chat/completions`, JSON/SSE, autenticación, alias y
contratos existentes; priorizar Responses API, Anthropic Messages,
tool calls, JSON estructurado, visión o Embeddings **sólo si el cliente
piloto los requiere** y el backend/modelo demuestra la capacidad.
No prometer compatibilidad por aceptar una ruta HTTP ni simular resultados
de otro protocolo. Probar errores, streaming, cancelación y autenticación
del cliente real; devolver unsupported/indisponible cuando corresponda.
No cambiar silenciosamente el modelo, cuantización, contexto o calidad.

Objetivo: que una persona no especializada complete el primer servicio
con la guía; que el propietario use el piloto al menos cinco jornadas de
trabajo en una semana, registre tiempo de configuración, intervenciones
manuales, fallos y utilidad frente a su flujo anterior, y pueda recuperar
la versión/configuración estable. Una semana es una puerta propuesta de
validación, no una fecha de lanzamiento. Si el piloto no reduce fricción
o no se usa, corregir el flujo antes de agregar alcance.

## D2 — Laboratorio propio y alcance

Los tramos de VRAM nominal de una GPU discreta (8/12/16/24/32 GiB),
Apple Silicon con memoria unificada y CPU permanecen distintos.
El laboratorio disponible, según inventario del propietario, permite
priorizar pruebas; no equivale a una matriz de compatibilidad certificada.

| Hardware | Rol candidato | Validación |
| --- | --- | --- |
| Dos Mac Studio M4 Max 36 GiB de memoria unificada | Producción estable y candidato/canary en equipos equivalentes | Usar línea base Metal documentada; comparar carga y recuperación antes de promover. |
| Mac Mini M1 16 GiB y MacBook Pro M5 16 GiB unificados | Perfiles accesibles y generaciones distintas | Onboarding con modelo pequeño, memoria, capacidades por motor; verificar requisitos de cada versión. |
| Linux RTX 5070 Ti 16 GiB VRAM + 32 GiB RAM | CUDA/Blackwell | Línea base llama.cpp validada en `09e49c3`; modelos, carga y otros motores pendientes. |
| Tres equipos experimentales RX 580 8 GiB VRAM (32/64 GiB RAM) | Límites de memoria y hardware legado | Hackintosh/AMD no certificado; comprobar OS, driver y build, sin promesa de soporte. |
| CPU-only Linux | Fallback de bajo consumo | Instalación limpia pendiente; no equivale a desactivar inferencia CUDA en una prueba GPU. |

No guardar identificadores de equipos, IP, rutas, claves ni registros
privados. No sumar VRAM y RAM ni memoria de varios equipos. No afirmar
que un preset, emulación o prueba en otra GPU garantiza la misma
experiencia. Los tramos de 24/32 GiB de VRAM discreta que no estén
disponibles quedan no validados.

Un nodo independiente operativo es la prioridad; tras el piloto,
evaluar registro explícito y autenticado de uno o dos servicios LAN
ya operativos, con estado por nodo y elección explícita de alias.
No confundir registro/enrutamiento con tensor parallel o pooling de
memoria. No usar descubrimiento indiscriminado, instalación remota,
SSH automática, ejecución de comandos remotos, ni failover después de
emitir tokens. Mantener loopback por defecto, host explícito y
`LIVETOKENS_API_KEY`; para una red no confiable exigir transporte
protegido y no exponer daemons directamente. La gestión multinodo requiere
decisión, modelo de amenazas y pruebas separadas; no entra al onboarding
v1 ni obliga a implementar un gateway distribuido.

## D3 — Integración según evidencia, no según número de motores

| Recurso externo | Decisión propuesta |
| --- | --- |
| [llama.cpp](https://github.com/ggml-org/llama.cpp) | Referencia base Metal/CPU/CUDA. Preservar resolución de binario y comprobar versión/capacidades reales. |
| [Splash](https://github.com/incoai/splash) / mirai | Conservar rutas existentes; verificar versión, OS/chip, modelo/drafter y opciones. No asumir soporte Splash del M1 por el soporte de otros Mac; comprobar CLI por versión y requisitos de escritorio por separado. |
| Ollama | Aprovechar el adaptador real ya validado en macOS; cerrar decisión de exposición, etiqueta de runtime, arranque y ownership conforme a ADR-001 D3. |
| [TensorFold](https://github.com/ashhart/TensorFold) | Siguiente motor candidato: probar instalación elegida por el usuario y endpoint local con cliente real. No replicar su CLI, kernels, MCP ni instalador. |
| [Basalt](https://github.com/jesdga95/basalt) | Experimento Blackwell en la 5070 Ti después de la base útil. Verificar release, CUDA, formato de pack, presupuesto VRAM/RAM y salud real; no extrapolar benchmarks ajenos. |
| [TensorFold-FITQ (Aktor Lab)](https://github.com/aktor-lab/Qwen4-TensorFold-FITQ) | Receta/fork experimental distinto del upstream TensorFold; fijar un `ENGINE_PIN.json` (propuesto), modelo, drafter, hashes y condiciones. Preset 16 GiB Blackwell + 32 GiB RAM es candidato, no resultado local. |
| [FITQ (Morrowmake)](https://github.com/Morrowmake/fitq) | Formato FITQ 2 y cuantizador, no daemon de inferencia. Evaluar metadatos/artefactos compatibles; no desarrollar un cuantizador ni ejecutar conversión/calibración por defecto. |

Referencias revisadas: [TensorFold v1.5.0](https://github.com/ashhart/TensorFold/releases/tag/v1.5.0),
[Basalt v0.11.0](https://github.com/jesdga95/basalt/releases/tag/v0.11.0),
[Splash 1.9.2](https://github.com/incoai/splash/releases/tag/1.9.2),
[FITQ v2.0.2](https://github.com/Morrowmake/fitq/releases/tag/v2.0.2),
[API de TensorFold](https://github.com/ashhart/TensorFold/blob/main/docs/api.md)
y [recetas/pin de Aktor Lab](https://github.com/aktor-lab/Qwen4-TensorFold-FITQ).
Las referencias a `main` no certifican un artefacto publicado; antes
de integrar fijar revisión y licencias aplicables, incluido peso/modelo
y drafter. No se copian código, modelos, marca o benchmarks externos como
propios; atribuir si se reutiliza, respetar ADR-002 y condiciones de los
recursos. No hay afiliación ni integración oficial afirmada.

Antes de registrar cualquier motor: verificar versión, plataforma,
modelo realmente cargado frente a instalado, capabilities (API, formato
de pesos, contexto, visión/tools si procede), ownership de proceso y
registro, salud, errores JSON/SSE, parada/reinicio y rutas de autenticación;
un parser puro no basta para declarar onboarding o soporte de producción.
Conservar el contrato v1 y parsers puros; proponer versión nueva sólo
si se justifica un cambio incompatible. El normalizador de metadatos
externos del ADR-002 es secundario al piloto, no dependencia obligatoria.

## D4 — Compatibilidad continua (Day-Zero como objetivo, no garantía)

Detectar novedades de releases oficiales y, si procede, commits
seleccionados de fuentes permitidas. Una consulta opt-in de metadatos
públicos puede informar versión/fecha, cambio declarado, plataforma y
riesgo; no envía inventarios, prompts ni datos privados, no ejecuta código
de releases ni instala automáticamente. Mantener operación offline.

- **Stable:** versión y receta conocidas, verificadas para una combinación
  concreta y elegidas explícitamente; conservar configuración y binario/
  instalación recuperables.
- **Candidate:** versión nueva identificada, aislada del nodo estable y
  pendiente de smoke, medición, integridad y pruebas del cliente piloto.
- **Experimental:** nightly, builds, forks, formatos o hardware sin matriz
  validada; sólo entorno elegido y etiqueta visible.

Estado de compatibilidad por combinación (plataforma/hardware, driver,
motor/build, artefacto, configuración y API), no por nombre de motor.
La detección temprana no garantiza integración el día de publicación:
si no se prueba, permanece Candidate/Experimental. Mantener un
inventario/registro mínimo de evidencia primero (sin servicio de
actualizaciones complejo); evaluar automatización de detección después
de demostrar valor. La promoción es explícita; regresión o fallo implica
mantener/restaurar la versión conocida sin borrar pesos ni configuración.
Repetir smoke y prueba del piloto tras rollback.

## D5 — Evidencia mínima y criterio de finalización

Reutilizar `scripts/measure-memory.py`, `scripts/smoke.py` y
`workflows/benchmark/`. El runner actual comprueba presencia de un
fragmento de texto de código, no su corrección; sus tokens/s incluyen
tiempo de respuesta total, no son decode puro. Diferenciar smoke,
evaluación funcional (esquema JSON o pruebas de código en un entorno
aislado, limitado y sin red ni secretos; nunca ejecutar respuestas
arbitrarias en el host) y rendimiento reproducible.

Capturar huella de la prueba, contexto efectivo/reserva de salida,
cuantización, tamaño/digest de artefacto, modelo/drafter, runtime y
parámetros, driver/OS, carga y presupuesto aplicado. Medir memoria del
host y VRAM cuando observable, RSS/pressure en unificada, TTFT,
prefill/decode cuando observable, latencia E2E, errores y recuperación.
Registrar frío/caliente por separado, cache, warm-up, muestras y
concurrencia efectiva; comparar cargas equivalentes y publicar
fallos/no medido. No convertir RSS en VRAM ni equiparar tokens/s de
motores con contextos, prompts, tokenizadores o calidad distintos.
Mantener logs/snapshots locales, compartir sólo resumen no sensible.
Mantener licencias, procedencia y separación referenciado/estimado/medido.

Puertas de aceptación (no realizadas por este ADR):

- [ ] Completar las brechas v0.3 todavía abiertas: CPU-only, instalación
      limpia Apple Silicon según disponibilidad, más modelos y comparación
      Metal/CUDA equivalente. No repetir la validación CUDA ya cerrada
      salvo cambio/regresión que la justifique.
- [ ] Primer servicio guiado más cliente real, límite y recuperación clara;
      medir un flujo previo y uno nuevo para evidenciar utilidad.
- [ ] Estado/alias/capacidades correctos con motor instalado, modelo no
      cargado, autenticación inválida, recursos insuficientes y parada.
- [ ] Una actualización Candidate pasa pruebas de contrato, inferencia y
      cliente, con restauración demostrada de Stable antes de ampliar
      automatización. Sin descarga, actualización o borrado silencioso.
- [ ] Registrar uso recurrente del piloto y decisión explícita de continuar,
      corregir o diferir la siguiente integración. No ampliar alcance si
      el flujo principal no se usa o no aporta valor verificable.

## Fuera del objetivo inmediato

Motor o formato propios, catálogo genérico completo, cuantización masiva,
GUI compleja, gateway cloud/proveedores genéricos, Windows nativo,
offload parcial en el recomendador v1, multi-GPU, memoria distribuida,
orquestación de clusters o datacenter (DGX Spark, H100/A100).
No impedir que un motor especializado gestione internamente sus recursos;
evaluarlo aparte, sin promesas que el proxy no puede verificar.
No hay necesidad de reescribir Rust/Python ni introducir una infraestructura
de microservicios para validar el producto.
