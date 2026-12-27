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

Detectar el hardware → elegir un motor/modelo instalado o descargarlo con autorización → configurar un presupuesto viable → arrancar y probar → conectar una aplicación al endpoint privado → operar, diagnosticar y recuperar. Mantener un flujo guiado para quien empieza y control explícito para usuarios avanzados. La adaptación automática es una hipótesis posterior; no es una capacidad actual.

La prueba de valor será un cliente real de Live Developer o un flujo de desarrollo del propietario antes de ampliar funcionalidades. Se propone comprobar uso recurrente durante cinco jornadas de una semana, fricción frente al flujo anterior y recuperación de la configuración estable. El producto no se considera mejor por disponer de más adaptadores o líneas de código. Véase [ADR-003 (propuesto)](adr/003-product-first-operational-compatibility.md).

## Dirección de arquitectura

Conservar el recomendador Rust, las integraciones Python, el proxy FastAPI y la operación sin interfaz gráfica. Evaluar adaptadores versionados, estimaciones de recursos, almacenamiento de mediciones y una aplicación macOS opcional y aditiva. No construir un motor de inferencia. Apple Silicon y Linux son objetivos principales; otros aceleradores requieren validación.

## Hipótesis de evolución

- Producto usable primero: estabilizar onboarding y ciclo de vida, cerrar brechas de plataforma y conectar un consumidor real. El hardware físico del propietario sirve de laboratorio, no convierte cada motor en soporte certificado.
- Compatibilidad continua: una referencia estable de llama.cpp, aprovechar adaptadores existentes y evaluar TensorFold, Basalt y TensorFold-FITQ según necesidad y pruebas de hardware. FITQ es formato y cuantizador, no un motor HTTP. Distinguir Stable, Candidate y Experimental; detectar novedades tempranamente sin instalación automática ni compromiso de soporte inmediato.
- Inteligencia de hardware y evidencia operativa: memoria disponible, incertidumbre explícita, mediciones reproducibles por configuración y recomendaciones según motor. El catálogo externo es un insumo opcional, no el producto.
- Inference Autopilot: selección de configuración basada en evidencia como hipótesis posterior, sin cambiar silenciosamente el modelo/calidad.
- Red privada de nodos independientes: explorar registro autenticado y operación compartida tras validar el uso individual. No agregación de memoria, cluster distribuido ni administración remota como objetivo inicial.

Inteligencia de hardware e Inference Autopilot son candidatos iniciales, no decisiones definitivas. [La hoja de ruta](ROADMAP.md) contiene el trabajo vigente; [el marco de ingeniería](../MASTER_PROMPT.md) orienta la investigación y validación.

## Aceptación

Una persona sin experiencia previa entiende el valor principal; el flujo elegido funciona de extremo a extremo en hardware validado con un cliente real; las recomendaciones distinguen estimaciones y mediciones; instalación, pruebas y recuperación de versión estable son reproducibles; y el acceso LAN es opcional y autenticado. La visión no afirma implementación, rendimiento ni originalidad que no se hayan demostrado.

## Cinco preguntas permanentes de aceptación

1. ¿Qué modelos puedo ejecutar realmente?
2. ¿Qué motor funciona mejor en mi equipo?
3. ¿Cómo inicio un servicio sin configurar decenas de parámetros?
4. ¿Cómo conecto mis aplicaciones a ese servicio?
5. ¿Cómo actualizo sin romper lo que ya funciona?

El [ADR-004](adr/004-onboarding-fresh-install.md) define evidencia y límites para cada pregunta. El diagnóstico debe identificar la ruta del OS y viabilidad antes de invertir tiempo o modificar el equipo. No declarar producto completo hasta superar las cinco puertas; cada hito incremental registra las que aborda.
