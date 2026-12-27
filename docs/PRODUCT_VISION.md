# Visión de producto (propuesta)

**LLM LAN Server — Private AI Inference Infrastructure**

Convertir equipos compatibles en infraestructura privada de IA que conozca su hardware y ayude a elegir, validar y operar modelos y motores de inferencia adecuados, con un endpoint estable que las aplicaciones puedan consumir localmente y, cuando se autorice, desde la LAN.

## Usuarios y alcance prioritario

- Personas con equipos modestos y GPU discreta de 8–12 GiB: primer servicio viable, bajo consumo y límites explicables.
- Desarrolladores y creadores con 16 GiB de VRAM: configuraciones ajustadas a sus tareas, contexto y recursos.
- Profesionales y pequeños equipos con GPU discreta de 24–32 GiB: operación estable y uso compartido sujeto a validación de seguridad y carga.
- Apple Silicon (memoria unificada, incluidos equipos con más de 32 GiB) y CPU: rutas diferenciadas, en la matriz de plataformas existente.

Estos son tramos de priorización, no requisitos excluyentes, capacidad validada ni equivalencias con RAM del host. DGX Spark, H100/A100, multi-GPU y clusters no son objetivos inmediatos de la edición comunidad. Se evaluarán separadamente si existe una necesidad y evidencia que lo justifique.

## Posicionamiento e independencia

El valor de producto está en el ciclo operativo completo: diagnóstico → configuración viable → medición reproducible → servicio privado → operación y recuperación. El catálogo es un insumo; no se busca competir por el número de modelos o reproducir otra aplicación. El endpoint, los perfiles, las políticas de recursos y la evidencia operativa se mantienen bajo control de LLM LAN Server.

CanIRun.ai y su CLI `runai`, del repositorio independiente de Miguel Ángel Durán (midudev), son referencias técnicas externas; no hay afiliación, patrocinio, aval ni colaboración. Se reconoce que `runai` también ofrece inferencia, API local y benchmarks. No se afirma una diferenciación exclusiva por esas funciones. Se propone evaluar metadatos y metodologías opcionales con atribución, procedencia, derechos verificados y procesamiento local; sin fork, dependencia obligatoria, copia de marca ni transmisión automática de datos. Véase [ADR-002 (propuesto)](adr/002-external-catalog-interoperability.md).

## Hipótesis de experiencia principal

Detectar el hardware → explicar configuraciones viables → medir modelos instalados con autorización → seleccionar una configuración según evidencia y prioridades de la persona → ofrecer un endpoint privado estable. La adaptación automática es una hipótesis posterior; no es una capacidad actual.

## Dirección de arquitectura

Conservar el recomendador Rust, las integraciones Python, el proxy FastAPI y la operación sin interfaz gráfica. Evaluar adaptadores versionados, estimaciones de recursos, almacenamiento de mediciones y una aplicación macOS opcional y aditiva. No construir un motor de inferencia. Apple Silicon y Linux son objetivos principales; otros aceleradores requieren validación.

## Hipótesis de evolución

- Fundación: establecer una línea base y corregir problemas verificados del recomendador y del ciclo de vida.
- Inteligencia de hardware: memoria disponible, incertidumbre explícita y recomendaciones según el motor.
- Inference Autopilot: mediciones reproducibles y selección de configuración basada en evidencia.
- IA adaptativa y red privada multinodo: exploración posterior a la validación del valor principal y la seguridad.

Inteligencia de hardware e Inference Autopilot son candidatos iniciales, no decisiones definitivas. [La hoja de ruta](ROADMAP.md) contiene el trabajo vigente; [el marco de ingeniería](../MASTER_PROMPT.md) orienta la investigación y validación.

## Aceptación

Una persona sin experiencia previa entiende el valor principal; el flujo elegido funciona de extremo a extremo en hardware validado; las recomendaciones distinguen estimaciones y mediciones; la instalación y las pruebas son reproducibles; y el acceso LAN es opcional y autenticado. La visión no afirma implementación, rendimiento ni originalidad que no se hayan demostrado.
