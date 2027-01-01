# Visión de producto

LLM LAN Server ayuda a decidir qué combinación de modelo y motor funciona
mejor para una tarea en un equipo concreto. Una vez elegida, permite servir
la inferencia mediante un endpoint privado compatible con OpenAI, local o
en la LAN si se autoriza.

## Independencia del motor

El producto se organiza en torno a tres preguntas que una persona o su
[agente](uso-con-agentes.md) puede investigar por etapas.

1. **Descubrimiento. ¿Qué opciones tengo?** Identificar el hardware, los
   motores y modelos disponibles. Distinguir lo instalado, lo que está
   activo y lo publicado por terceros. Indicar qué se pudo inspeccionar.
2. **Viabilidad. ¿Qué merece una prueba?** Contrastar la tarea, el formato,
   las capacidades del motor y la memoria necesaria según contexto y
   concurrencia. Explicar los supuestos, los impedimentos y las incógnitas.
3. **Medición. ¿Qué funciona mejor aquí?** Reutilizar resultados locales y
   ejecutar pruebas comparables por rol. Registrar calidad, latencia,
   velocidad, memoria y estabilidad junto con la configuración y los
   límites observados. Mantener separadas las referencias externas.

Cada etapa debe aportar valor aunque la siguiente quede pendiente. Un
motor nuevo puede tener una ficha de viabilidad antes de disponer de un
adaptador de arranque. Para atribuirle mediciones hay que verificar su
identidad, versión y modelo activo. Administrar su ciclo de vida es una
capacidad independiente. El [estado actual](ROADMAP.md) delimita qué
partes de este flujo están verificadas hoy.

Es un proyecto comunitario independiente, creado por Daniel Calisaya
(licencia Apache-2.0). No es un producto de ninguna empresa ni está
avalado por terceros. CanIRun.ai y su CLI `runai` (de Miguel Ángel
Durán, midudev) son proyectos externos independientes; su posible uso
como fuente opcional de metadatos está sin implementar y se rige por
[ADR-002 (propuesto)](adr/002-external-catalog-interoperability.md).

## Usuarios y alcance

La evaluación prioriza motores con artefactos identificables y parámetros
de ejecución reproducibles. Los servicios que administran su propia
biblioteca, como Ollama, pueden conservar una integración de API independiente
del descubrimiento predeterminado, la viabilidad y la medición.

Personas y pequeños equipos con equipos modestos: GPU discreta de
8–32 GiB de VRAM nominal, Apple Silicon con memoria unificada y equipos
CPU-only. Son tramos de priorización de validación, no requisitos ni
certificación de hardware. DGX, H100/A100, multi-GPU y clusters quedan
fuera de la edición comunidad.

## Arquitectura actual

- Proxy OpenAI-compatible, agnóstico al modelo y al motor (ejecutable
  Rust predeterminado; implementación Python como respaldo), loopback por
  defecto y autenticación obligatoria fuera de loopback.
- Motor base llama.cpp (Metal, CPU, CUDA opt-in) y motores opcionales
  detrás de un contrato de adaptadores versionado.
- Recomendador Rust con esquemas de entrada/salida versionados y
  distinción entre datos detectados, supuestos y mediciones.
- Lab local de diagnóstico y consola de texto/Ratatui; la operación sin
  interfaz gráfica es un requisito, no un extra.

## Estado

Implementado y probado: proxy, arranque y parada supervisados,
recomendador, Lab, asistente de configuración e instalador con preflight
de solo lectura (ver [ROADMAP](ROADMAP.md)).

Experimental o pendiente: catálogo externo, nuevos motores,
comparación de motores por tarea, actualización Candidate/rollback y
onboarding de motores opcionales. Ninguna de estas capacidades debe
presentarse como disponible antes de su validación.

## Dirección

1. Cerrar el ciclo de instalación limpia en las plataformas objetivo
   hasta un servicio verificado por el proxy (`SERVICE_READY`).
2. Medir antes de recomendar: estimaciones separadas de mediciones
   reproducibles, con incertidumbre explícita.
3. Añadir motores solo con demanda real y contrato probado.
4. Mantener la operación sencilla, recuperable y sin actualizaciones
   automáticas de producción.

## Aceptación

Las cinco preguntas de [ADR-004](adr/004-onboarding-fresh-install.md)
son permanentes: qué modelos se pueden ejecutar realmente, qué motor
funciona mejor en el equipo, cómo iniciar un servicio sin decenas de
parámetros, cómo conectar aplicaciones y cómo actualizar sin romper lo
existente. Un hito registra qué preguntas aborda, la evidencia obtenida
y las brechas restantes. No se afirma rendimiento, compatibilidad ni
originalidad sin evidencia.
