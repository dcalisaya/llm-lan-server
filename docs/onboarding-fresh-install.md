# Onboarding — instalación nueva

- **Estado:** diseño de implementación de [ADR-004 aceptado](adr/004-onboarding-fresh-install.md); código pendiente.
- **Fecha:** 2026-12-27
- **Ámbito:** desde clone hasta servicio privado verificado por cliente.

## Flujo de implementación

| Paso | Acción | Reutilización / cambio |
| --- | --- | --- |
| 0 | Clonar y revisar código | Manual; sin curl pipe bash |
| 1 | Preflight sin cambios: OS, arquitectura, recursos, herramientas, motores, inventario y viabilidad | Sonda stdlib compartida; extender hardware.py sin depender del venv |
| 2 | Si viable o condición resuelta, preparar base | setup.sh --proxy-only; validar flags y plataforma antes de mutar |
| 3 | Resolver motor y verificar capacidades; ruta macOS/Linux/WSL2 | engine.py; instalación/build solo explícitos, revisión fijada |
| 4 | Elegir tarea y modelo local compatible; fallback catálogo | assistant.py + recomendador; distinguir estimación de medición |
| 5 | Descargar solo si usuario lo decide | download-model.sh; licencia, revisión, tamaño, integridad y espacio |
| 6 | Registrar con backup y escritura atómica | assistant.update_local_registry; sin sobrescritura implícita |
| 7 | Arrancar backend loopback y verificar alias | assistant.start_and_check_backend |
| 8 | Arrancar proxy loopback, verificar auth, alias público, JSON/SSE y tarea | consola + smoke; comprobar ownership y no alterar servicio previo |
| 9 | Entregar URL, modelo, estado, límites y acciones de recuperación | resumen estructurado; solo SERVICE_READY indica éxito completo |

## Contrato del instalador

`scripts/install.sh` será un orquestador delgado; no duplicar selección ni reglas de hardware. El preflight se ejecuta antes de pip, venv, clone de motor o escritura. Mostrar ruta específica por OS, requisitos faltantes y comandos exactos si conocidos. Ante NOT_VIABLE o CONDITIONAL no resuelto, detener antes de preparar el entorno; permitir diagnóstico sin instalar. Para --proxy-only evaluar solo requisitos de base, no prometer inferencia.

- `--check`: diagnóstico estrictamente de solo lectura, también sin registro local.
- `--proxy-only`: preparar base y terminar CONFIGURED; no invocar asistente de modelos.
- `--yes`: confirmaciones rutinarias solamente; consentimiento explícito separado para acciones sensibles. No pasar --yes al asistente actual hasta separar esas confirmaciones.
- Flags desconocidos o incompatibles: error antes de cambios.
- `--vision`: opción de tarea visual a validar; nunca degradar a texto sin informar y pedir decisión.

### Corrección del boceto anterior

La expansión Bash `${ASSUME_YES:+--yes}` activa el argumento tanto con true como con false. El patrón correcto, una vez corregido el contrato del asistente, es:

```bash
ASSISTANT_ARGS=()
if [ "$ASSUME_YES" = true ]; then
    ASSISTANT_ARGS+=(--yes)
fi
"$PY_BIN" scripts/assistant.py "${ASSISTANT_ARGS[@]}"
```

Este fragmento es ilustrativo, no un instalador listo. No ejecutar setup.sh automáticamente en Linux al faltar motor; presentar ruta CPU o CUDA opt-in y esperar autorización. En macOS reutilizar motor compatible o presentar Homebrew; compilación explícita como último recurso. Ver matriz y estados en ADR-004.

## Brechas concretas que deben corregirse

| Prioridad | Hallazgo | Criterio de corrección |
| --- | --- | --- |
| P0 | El boceto activa --yes involuntariamente | Pruebas true/false, no TTY y consentimiento denegado |
| P0 | El asistente devuelve 0 con motor ausente y arranque skipped | Modo completo no retorna éxito sin SERVICE_READY |
| P0 | Backend sano con proxy ausente o 401 puede dar ok | Separar salud backend y servicio; comprobar proxy, auth, alias público, inferencia JSON/SSE |
| P0 | Preflight incompleto y setup muta antes de validar flags | Sonda OS/recursos/requisitos antes de cualquier cambio |
| P0 | Build Linux implícito y proxy-only sigue al asistente | Consentimiento explícito y salida temprana |
| P0 | update_local_registry puede copiar ejemplo en apply=False si falta registro | Diagnóstico realmente sin escritura; prueba de registro ausente |
| P0 | Inserción force puede duplicar clave YAML; escritura no atómica | Reemplazo inequívoco, validar valores efectivos, backup único y atomicidad; conflictos bloquean arranque |
| P0 | --yes actual confirma también lectura de términos; host puede heredarse de .env | Separar consentimiento; loopback efectivo o detener, no sobrescribir configuración |
| P1 | Selección fija de Gemma y presupuesto basado en RAM total | Priorizar inventario local y recomendador, recursos disponibles y tarea; no anunciar compatibilidad sin evidencia |
| P1 | setup actual instala pip/dependencias y clona motor sin pin reproducible | Separar instalación de actualización, fijar artefactos/dependencias y preservar entorno estable |
| P1 | --build no recompila si binario existe | Definir contrato de build explícito, aislado, sin sustituir Stable |
| P1 | Archivo no vacío no prueba integridad ni capacidad | Verificar artefacto/revisión cuando disponible y probar inferencia real |

## Pruebas de aceptación

- Preflight simulado macOS arm64/x86_64, Linux CPU/NVIDIA, WSL2 y OS desconocido; recursos suficientes/insuficientes/desconocidos, disco y herramientas; verificar ausencia de efectos laterales.
- Pruebas de flags, consentimiento, registro ausente/corrupto/conflictivo, idempotencia, fallos de instalación y recuperación de estado.
- Backend saludable con proxy apagado, 401, alias incorrecto, JSON/SSE inválidos, puerto ocupado y procesos ajenos: no SERVICE_READY.
- Instalación física limpia Apple Silicon y Linux CPU; línea base CUDA existente se conserva, repetir si cambia la ruta. Registrar versión, configuración, tiempo a primer servicio, intervenciones y resultados; simulación no certifica hardware.
- Piloto real cinco jornadas; actualización Candidate y rollback Stable con prueba de cliente según ADR-003.
- Las cinco preguntas de ADR-004 D4 son criterios permanentes; registrar evidencia y pendientes en cada hito.

## Secuencia

1. Implementar sonda y contrato de estados/flags; corregir setup y asistente con regresiones.
2. Implementar orquestador y prueba E2E del proxy; documentar comandos solo cuando existan.
3. Validar instalaciones limpias y medir fricción; completar piloto.
4. Validar actualización/rollback y comparación de motores antes de ampliar alcance.

No se han implementado estas tareas por este documento. Los comandos actuales permanecen en [operaciones](operations.md). No introducir nuevos motores, catálogo independiente ni GUI como requisito de onboarding.
