# Visión de producto

LLM LAN Server convierte un equipo con hardware suficiente en un
servicio privado de inferencia: diagnóstico del hardware, recomendación
con supuestos explícitos, arranque de un motor de inferencia y un
endpoint estable y compatible con OpenAI para aplicaciones locales o, si
se autoriza, de la LAN.

Es un proyecto comunitario independiente, creado por Daniel Calisaya
(licencia Apache-2.0). No es un producto de ninguna empresa ni está
avalado por terceros. CanIRun.ai y su CLI `runai` (de Miguel Ángel
Durán, midudev) son proyectos externos independientes; su posible uso
como fuente opcional de metadatos está sin implementar y se rige por
[ADR-002 (propuesto)](adr/002-external-catalog-interoperability.md).

## Usuarios y alcance

Personas y pequeños equipos con equipos modestos: GPU discreta de
8–32 GiB de VRAM nominal, Apple Silicon con memoria unificada y equipos
CPU-only. Son tramos de priorización de validación, no requisitos ni
certificación de hardware. DGX, H100/A100, multi-GPU y clusters quedan
fuera de la edición comunidad.

## Arquitectura actual

- Proxy OpenAI-compatible, agnóstico al modelo y al motor (ejecutable
  Rust integrado; implementación Python como respaldo), loopback por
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
