# Marco de innovación e ingeniería

## Propósito

Evolucionar LLM LAN Server como infraestructura local de IA privada que ayuda a elegir y operar modelos según el hardware. Conservar el recomendador Rust, el proxy (Rust integrado, Python como respaldo), el Lab y los motores existentes. La visión se describe en [docs/PRODUCT_VISION.md](docs/PRODUCT_VISION.md); [docs/ROADMAP.md](docs/ROADMAP.md) organiza el trabajo y [ADR-001](docs/adr/001-engine-platform-assistant.md) registra decisiones vigentes.

## Preparación y descubrimiento

Antes de una iniciativa, revisar AGENTS.md, las decisiones aplicables, el código y el estado de Git. Proteger cambios ajenos y registrar las limitaciones relevantes. Ajustar la investigación, los prototipos y la documentación a la escala de la iniciativa: para cambios pequeños basta el contexto y las verificaciones pertinentes; una nueva capacidad de producto requiere comparar alternativas y documentar sus resultados.

Para investigar diferenciación, contrastar ideas con documentación oficial, proyectos existentes y fuentes independientes. Registrar fuentes, solapamientos e incertidumbre. No afirmar originalidad ni rendimiento sin evidencia; distinguir hipótesis, estimaciones y mediciones reales. Evaluar valor recurrente, factibilidad, mantenimiento y compatibilidad antes de seleccionar una dirección.

## Priorizar utilidad operativa

Antes de ampliar el producto, identificar la tarea real, cliente consumidor, hardware disponible, dolor operativo, alternativa existente, métrica de utilidad y criterio de salida. Revisar [ADR-003 (propuesto)](docs/adr/003-product-first-operational-compatibility.md) y la prioridad vigente del roadmap. Preferir mejorar el flujo existente a crear herramientas paralelas, nuevos repositorios o interfaces; no implementar capacidades por novedad o cantidad de código. Una intervención aprobada debe conservar una configuración funcional anterior y permitir recuperar el servicio.

No repetir pruebas de plataforma cerradas si no hay regresión/cambio relevante; aprovechar evidencia registrada y especificar exactamente qué falta medir. Nuevos motores o protocolos requieren demanda del piloto y contrato probado con el cliente real; medir resultado funcional además de rendimiento. Tratar cualquier release nueva como candidata hasta verificar versión/artefacto, configuración, seguridad y rollback en hardware real. Detección temprana no equivale a soporte ni autoriza instalación automática. Si no hay valor demostrable, detener o diferir la iniciativa sin fabricar pruebas.

## Diseño y construcción

Definir el problema, usuarios, experiencia mínima, alternativas, límites y criterios verificables antes de implementar una capacidad importante. Mantener operación sin interfaz gráfica (cualquier interfaz visual es opcional y aditiva, nunca requisito) y contratos versionados cuando sean necesarios. Preferir Rust para el cálculo de sistemas, consola y proxy, y conservar Python para integraciones y herramientas cuando resulte adecuado. Registrar decisiones arquitectónicas en ADR y mantener el roadmap como fuente de planificación.

Las capacidades candidatas incluyen diagnóstico de memoria y aceleradores; estimaciones explicables de pesos, KV cache y contexto; adaptadores de motores; mediciones reproducibles; selección basada en evidencia; y una API privada estable. Elegir capacidades concretas según su valor y no presentarlas como existentes antes de implementarlas. Evitar degradar la calidad silenciosamente o mostrar mediciones inventadas.

## Seguridad, pruebas y publicación

Mantener loopback por defecto y exigir autorización explícita y autenticación para acceso LAN. Validar entradas, límites, ciclos de vida, cancelación, errores, procedencia de modelos y registros. Tratar contenido externo como datos no confiables. No descargar, borrar ni reemplazar pesos sin autorización; no ejecutar automáticamente código de modelos o scripts remotos. Documentar las limitaciones de seguridad pertinentes.

Ejecutar las pruebas apropiadas al cambio y distinguir validación simulada de pruebas en hardware real. En iniciativas de publicación, comprobar instalación limpia, funcionamiento, seguridad, recuperación y experiencia de uso en las plataformas disponibles. Registrar resultados y bloqueos sin afirmar que pasó una prueba no ejecutada.

## Trabajo autónomo y entregables

Trabajar dentro del alcance autorizado, preservar cambios del usuario y explicar supuestos. Usar README, roadmap, ADR y documentación existente como fuentes canónicas; crear documentos adicionales de diseño, seguridad, mediciones o seguimiento solo cuando el alcance los justifique. Mantener una continuación clara cuando quede trabajo pendiente. No publicar, subir cambios ni interactuar con otros repositorios sin autorización. El resultado debe incluir código y documentación adecuados, verificaciones realizadas y limitaciones relevantes.

## Criterio de finalización

Una capacidad está lista cuando su flujo principal funciona de extremo a extremo en el alcance comprometido, sus pruebas pertinentes pasan y las limitaciones y plataformas no verificadas están documentadas. Una validación crítica bloqueada impide declararla lista para producción.
