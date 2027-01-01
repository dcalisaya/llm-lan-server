# Hoja de ruta

Documento viviente. Las decisiones vigentes están en
[docs/adr/](adr/); la dirección, en [PRODUCT_VISION.md](PRODUCT_VISION.md).
Las casillas se cierran solo con evidencia, no por aprobar un diseño.
Los criterios permanentes son las
[cinco preguntas de ADR-004](adr/004-onboarding-fresh-install.md).

## Próximas prioridades

Orden de trabajo para retomar el laboratorio. Los números de pregunta
corresponden a los criterios de aceptación de ADR-004.

1. **Benchmark por roles y sesiones reales de agentes** (preguntas 2 y 4).
   Ampliar la batería breve de programación, asistencia, agente y automatización.
   Empezar por una tarea de mantenimiento de repositorio con herramientas.
   Medir tiempo hasta completar la tarea, pruebas superadas, regresiones e
   intervenciones humanas. Usar la refactorización y la revisión documental
   como casos iniciales de distinta dificultad.
2. **Registro automático de evidencias de Pi** (preguntas 2 y 4).
   Guardar localmente modelo, motor, cliente, tokens, reutilización de caché,
   ocupación de contexto y eventos de compactación. Evaluar si el agente
   conserva el objetivo y las restricciones después de compactar. Evitar
   almacenar conversaciones, credenciales o contenido del repositorio.
3. **Comparación de motores con el mismo modelo** (pregunta 2).
   Probar dos motores en el mismo equipo con el mismo GGUF, tarea, contexto
   y concurrencia. Registrar plantilla, política de razonamiento y caché.
   Comparar calidad, latencia, velocidad y estabilidad. Explicar por qué
   se descarta cada pareja incompatible y separar ensayos entre plataformas.
4. **Instalación limpia hasta `SERVICE_READY`** (preguntas 3 y 4).
   Validar en Apple Silicon y Linux x86_64 solo CPU. Empezar con el diagnóstico
   de solo lectura y terminar con inferencia verificada por el proxy desde
   un cliente real. Registrar tiempo e intervenciones necesarias.
5. **Laboratorio multinodo y futura interfaz web** (preguntas 1, 2 y 4).
   Consultar desde la CLI el inventario, la viabilidad y los resultados por
   nodo autorizado de la LAN. Validar la consulta con dos nodos y después
   ofrecer una vista web opcional que distinga estimaciones de mediciones.

## Estado actual

**Implementado**

- Preguntas 3 y 5. El workspace de Rust comparte dependencias fijadas entre
  la consola y el recomendador. En macOS se verificaron la compilación en
  una copia aislada y el Lab con el recomendador independiente. Quedan
  pendientes la comprobación en Linux y el ciclo completo hasta `SERVICE_READY`
  con esta estructura.

- Proxy OpenAI-compatible (Rust predeterminado, Python como respaldo), JSON y
  SSE, autenticación y alias público estable.
- Resolvedor compartido de llama.cpp (entorno → registro → `PATH` →
  build local → compilar como último recurso); Metal, CPU y CUDA opt-in.
- Contrato de adaptadores v1 (`docs/adapter-contract.md`) para
  llama.cpp, Splash y mirai. La API de Ollama se conserva por compatibilidad
  fuera del flujo de evaluación.
- Recomendador Rust (esquema v1, perfiles de 8, 12, 16 y 32+ GiB de
  memoria del sistema) y Lab local con distinción detectado/supuesto.
- Asistente de configuración y `scripts/install.sh` con preflight de
  solo lectura (`--check`, `--proxy-only`, `--yes` acotado a acciones de
  bajo riesgo).
- Consola Rust supervisada con identidad de nodo y control independiente
  del proxy y del motor; consola clásica de texto como alternativa.
- `bin/llm-lan benchmark --quick` mide cuatro roles por el proxy activo
  (pregunta 2). `--history` y `--compare` leen informes locales. En la prueba
  de programación con Muse-Glimmer, b13368 y b13865 completaron 3/3 con
  1024 tokens de salida en una ronda. Faltan más repeticiones, otros motores
  y tareas de programación con pruebas aisladas.
- `benchmark --profile` (preguntas 1 y 2) estima memoria antes de inferir.
  Se contrastaron los metadatos de MiniCPM-o 5.5 con dos equipos y se leyeron
  cinco informes locales previos de otro modelo. Quedan pendientes la integración
  del motor multimodal y la validación real de memoria y contexto.

**Validado en hardware real**

- Línea base Linux/CUDA: Ubuntu 24.04, RTX 5070 Ti 16 GiB, llama.cpp
  1.2.0-dev (commit `fd36a77`): instalación limpia, smoke JSON+SSE por
  el proxy y parada limpia. No generaliza a otros motores o equipos.
- Apple Silicon (M4 Max): onboarding, smoke, mediciones RSS de Gemma 3
  1B y Qwen3-4B, y Ollama E2E. Un cliente OpenAI-compatible consumió el
  endpoint LAN autenticado; se registraron un fallo 401 por rotación de
  clave (resuelto alineando al cliente) y una tarea JSON de 6/6.

**Próximo paso para las preguntas 1 y 2 de ADR-004**

- [x] Inventario local de solo lectura con `engines --json` v2. Pruebas
      de consola con sesión simulada, servicio externo compatible y listener
      desconocido en loopback. Detección de ejecutables comprobada en macOS.
      Quedan pendientes validar motores externos reales en Linux y macOS,
      confirmar versiones y consultar catálogos externos.
- [x] [Viabilidad por equipo, motor, variante y tarea](operations.md#viabilidad-de-una-configuración).
      Pruebas con memoria suficiente para aislar formato incompatible y
      modalidad pendiente, y con RAM suficiente pero VRAM insuficiente.
      Perfil local de dos sesiones de voz sin inferencia. Falta contrastar
      los presupuestos con consumo real y validar más motores y modalidades.
- [x] [Medición externa](operations.md#medir-motores-externos) por el proxy
      Rust. En pruebas locales con motores simulados se validaron la ejecución
      JSON, el rechazo de catálogo ambiguo antes de enviar tareas, el descarte
      por cambio de compilación y la selección de contextos equivalentes.
      En la validación real de la pregunta 2 (revisión `a59b47f`), llama.cpp
      sirvió tareas de programación y asistencia en Apple Silicon y Linux CUDA.
      El ensayo histórico con una API externa reveló que compartir pesos
      no asegura que se conozcan las ranuras ni la plantilla efectiva.
- [x] [Inventario multiformato](operations.md#descubrir-modelos-locales-y-componentes)
      para la pregunta 1. En Linux, Qwen4 se identificó en FITQ, Strata
      (10,70 GiB principales y 21,45 GiB auxiliares) y EXL3 (13 fragmentos,
      52,11 GiB). En macOS se distinguieron dos variantes GGUF en snapshots
      y un borrador sin pesos principales. Las pruebas cubren índices
      incompletos, enlaces externos y asociaciones ambiguas.
- [x] Conectar inventario y [viabilidad local](laboratorio.md) para la
      pregunta 1. En macOS se leyó contexto GGUF y se estimó KV de Qwen3.
      En Linux se perfilaron FITQ, EXL3 y Strata. Proponer PLE en RAM redujo
      el mínimo estimado de VRAM, con KV y soporte aún sin verificar.
- [x] Perfil largo para las preguntas 1 y 2. En Linux CUDA se contrastaron
      64K y 128K para Qwen4 y Muse-Glimmer. Con PLE en RAM, el cálculo de
      Strata quedó indeterminado por KV desconocida. En Apple Silicon el
      presupuesto residente de NemoChonk no cubre la ruta de expertos en SSD.
- [x] [Recuperación a 64K y 128K](laboratorio.md#5-mide-recuperación-y-reutilización-de-contexto)
      para las preguntas 1 y 2. Muse-Glimmer en Linux CUDA obtuvo 5/5 por
      ventana en una ronda con entradas máximas de 63 288 y 127 520 tokens.
      La repetición reutilizó todos los tokens salvo uno en ambos casos.
- [ ] Verificar arranque en frío, estabilidad en sesiones con herramientas,
      otros motores y tráfico físico de SSD en Apple Silicon.
- [x] Preguntas 1 y 2. [Splash en Apple Silicon](laboratorio.md#ejemplo-con-expertos-en-archivos-en-apple-silicon)
      verificó su identidad mediante el proxy y obtuvo 5/5 en 64K y 128K
      con NemoChonk y 6G para expertos. Falta repetir con carga concurrente.
- [x] Primera estimación de [residencia parcial y KV](operations.md#residencia-parcial-y-caché-kv)
      para la pregunta 1. En NemoChonk la tabla de tensores reproduce los
      22 224 MiB de expertos observados. Se contrastaron escenarios de 64K
      y 128K sin ejecutar inferencia. Falta medir el pico total en la misma
      configuración y el coste de las lecturas desde SSD.
- [x] Preguntas 1 y 2. El perfil incorpora [presión y swap en Apple Silicon](operations.md#memoria-unificada-en-apple-silicon).
      Con presión normal y 11 686 MiB de expertos, NemoChonk pasó a requerir
      evidencia en 64K y 128K al exceder la disponibilidad instantánea.
      Se probó el muestreo con un servidor local simulado. Falta repetir
      con Splash para contrastar la telemetría integrada bajo carga.
- [ ] Contrastar con mediciones la residencia real, los buffers y la caché
      de arquitecturas híbridas antes de recomendar un límite de contexto.

**Otros pendientes**

- [ ] Piloto de cinco jornadas con cliente real y evaluación de fricción.
- [ ] Viabilidad por presupuesto/tarea en el preflight y flags de
      consentimiento del asistente (ver ADR-004).
- [ ] Ensayo Candidate → promoción explícita → rollback de Stable.
- [ ] Catálogo externo opt-in (ADR-002) y nuevos motores
      (TensorFold, Basalt, Hyperflare) solo con demanda y contrato
      probado.

## Alcance de la edición comunidad

Dentro: macOS (Apple Silicon e Intel), Linux x86_64 con CUDA opt-in,
Windows solo vía WSL2, llama.cpp como motor base, motores opcionales ya
instalados, proxy loopback por defecto, recomendador Rust.

Fuera: Windows nativo, motores o cuantizadores propios, multi-GPU,
distribución de pesos, gateway cloud, catálogo generalista, GUI
obligatoria, actualizaciones automáticas de producción y datacenter
(DGX, H100/A100, clusters).

## Fuera de este documento

El historial detallado de entregas y decisiones ya implementadas vive
en los ADRs y en el registro de Git; aquí solo se mantiene el trabajo
vigente y su evidencia.
