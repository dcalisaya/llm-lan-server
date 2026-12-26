# Visión de producto (propuesta)

Convertir equipos compatibles en infraestructura privada de IA que conozca su hardware y ayude a elegir, validar y operar modelos y motores de inferencia adecuados.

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
