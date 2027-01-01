# ADR-002: Interoperabilidad de catálogo para infraestructura privada de inferencia

- **Estado:** Propuesto; sujeto a revisión del propietario. Sin implementación.
- **Fecha:** 2026-12-27
- **Ámbito:** posicionamiento, procedencia de datos externos y validación local.
- **Relación:** complementa [ADR-001](001-engine-platform-assistant.md); no modifica
  sus decisiones sobre motores, plataformas ni onboarding.

## Contexto

**LLM LAN Server — Private AI Inference Infrastructure** propone transformar
hardware personal disponible en un servicio de inferencia privado, operable
sin GUI, con un endpoint estable y acceso LAN opcional/autenticado. Su valor
no depende de tener el catálogo más grande: importa elegir una configuración
viable, comprobarla y mantenerla operativa con recursos limitados.

La base del proyecto incluye el recomendador Rust, perfiles de memoria,
Lab, asistente, proxy OpenAI-compatible y adaptadores. Las recomendaciones de
`profiles/hardware.json` v1 son una selección pequeña y conservadora (ocho
entradas de candidatos en cuatro perfiles, con un modelo repetido); no son
una base exhaustiva de modelos ni una matriz de VRAM nominal. El cierre
de la validación v0.3 sigue pendiente según el [roadmap](../ROADMAP.md).

CanIRun.ai y su CLI `runai` son proyectos externos independientes, atribuidos
a Miguel Ángel Durán (midudev) en su repositorio. LLM LAN Server no está
afiliado, patrocinado, avalado ni desarrollado en colaboración con CanIRun.ai
o su autor. La referencia a `runai` aquí significa exclusivamente la CLI
del repositorio `midudev/canirun.ai`, no otros productos homónimos. La
mención es técnica: no implica integración oficial, asociación comercial
ni permiso para usar su identidad visual.

## D1 — Complementar, no replicar

CanIRun.ai ofrece un catálogo curado, estimaciones de compatibilidad,
cuantización, hardware, velocidad y recomendaciones por tarea mediante web,
API y paquetes. `runai` añade gestión y descarga de modelos verificados,
chat, inferencia local, mediciones, API compatible con OpenAI en loopback,
carga bajo demanda y cola. Por tanto, existe solapamiento real y no se
debe afirmar exclusividad en recomendaciones, benchmarks o serving local.

| Pregunta del usuario | Papel de CanIRun.ai / runai | Papel propuesto de LLM LAN Server |
| --- | --- | --- |
| ¿Qué modelo podría utilizar? | Descubrimiento, catálogo y estimación por hardware/tarea. | Consumir referencias opcionales y aplicar un presupuesto local verificable. |
| ¿Cómo valido una configuración? | Información de artefactos y benchmarks de su CLI. | Medir el motor realmente instalado, contexto, memoria y comportamiento bajo las cargas del servicio. |
| ¿Cómo lo uso como servicio privado? | CLI y API local propias. | Operación headless, endpoint estable agnóstico al motor, acceso LAN autenticado explícitamente y ciclo de vida verificable. |
| ¿Cómo sostengo el servicio con el tiempo? | Herramientas y evolución de su propio producto. | Evidencia local, diagnóstico, recuperación y, como hipótesis futura, políticas de recursos, cola y selección de configuración orientadas a pequeños equipos. |

La prioridad comercial es una infraestructura ligera para personas,
desarrolladores, creadores y pequeños equipos, no una copia del explorador
público de modelos, su interfaz, logos, ranking S–F, marca o CLI. Se mantiene
la arquitectura Rust/Python, el proxy y los perfiles propios. No construir
otro motor de inferencia, fork general de CanIRun.ai ni dependencia de su
disponibilidad. La diferenciación se comprobará en el flujo operativo
completo; ninguna de estas hipótesis acredita novedad absoluta.

## D2 — Referencias de hardware y alcance

Tramos de **VRAM nominal de una GPU discreta** para priorizar la validación
(tamaños de referencia, no filtros rígidos):

| Tramo | Usuario / escenario a validar | Prioridad |
| --- | --- | --- |
| 8–12 GiB | Persona con PC o portátil de consumo; inferencia ligera, primer endpoint y bajo consumo. | Alta: proteger la memoria y explicar límites. |
| 16 GiB | Desarrollador o creador; tareas de código, texto y visión si el artefacto y motor son compatibles. | Alta: comparar contexto, calidad y coste. |
| 24–32 GiB | Profesional o pequeño equipo con GPU de mayor capacidad; configuraciones más exigentes, servicio compartido. | Alta: validar estabilidad, presión de memoria y carga; no prometer concurrencia. |

Estos valores no equivalen a tamaños de modelo ni a VRAM libre, y no
garantizan que un modelo o contexto funcione. Usar bytes/GiB consistentes;
normalizar unidades de fuentes externas y guardar la unidad original.
Medir RAM del host, VRAM total/disponible y reserva por separado; considerar
pesos, KV cache, contexto y sesiones, buffers, proyector visual, presión
de memoria, motor/controlador y espacio en disco. No sumar RAM a VRAM como
si fueran intercambiables ni asumir offload parcial o multi-GPU.

Apple Silicon conserva un carril propio de memoria unificada: el presupuesto
comparte RAM con el sistema y otras aplicaciones. Los perfiles existentes
de 8, 12, 16 y 32+ GiB de memoria del sistema y el camino CPU siguen
vigentes; no son equivalentes a GPU discreta. Macs con más de 32 GiB de
memoria unificada no se excluyen. Mantener la matriz de plataformas de
ADR-001; otros aceleradores requieren evidencia de ejecución.

DGX Spark, H100, A100, múltiples GPU y clusters de datacenter pertenecen a
una línea distinta de validación y operación (incluidas las diferencias
entre memoria compartida y VRAM discreta). No son prioridad de la edición
comunidad; no implican soporte certificado, exclusión artificial por
capacidad ni un compromiso de producto empresarial. Cualquier ampliación
requiere una decisión posterior basada en demanda, hardware y pruebas.

## D3 — Reusar de forma selectiva, trazable y reversible

Revisión del upstream al commit
[`57a8372660d0`](https://github.com/midudev/canirun.ai/commit/57a8372660d04f6f900bcc90f6cd1d8a6eb827d7)
(2026-12-27; el código publicado y los paquetes instalados pueden diferir):

| Recurso observado | Uso candidato | Frontera |
| --- | --- | --- |
| [Catálogo y API documentada](https://github.com/midudev/canirun.ai/blob/57a8372660d04f6f900bcc90f6cd1d8a6eb827d7/README.md); [`@canirun/models`](https://github.com/midudev/canirun.ai/blob/57a8372660d04f6f900bcc90f6cd1d8a6eb827d7/packages/models/package.json) | Descubrir modelos, tareas, familia/arquitectura, contexto declarado, cuantizaciones y metadatos de fichero. | Consultar metadatos públicos con autorización; verificar cada artefacto en la fuente original. No copiar el catálogo completo como base propia. |
| [`@canirun/compatibility`](https://github.com/midudev/canirun.ai/blob/57a8372660d04f6f900bcc90f6cd1d8a6eb827d7/packages/compatibility/package.json) y API de compatibilidad | Comparar metodologías de memoria, cuantización, detección y velocidad estimada; detectar discrepancias. | No trasladar grades, fórmulas o bases de hardware sin evaluación. Calibración, reservas y decisiones de ejecución propias. No depender de POST remoto. |
| [API de listado](https://github.com/midudev/canirun.ai/blob/57a8372660d04f6f900bcc90f6cd1d8a6eb827d7/src/pages/api/models.ts) y [detalle](https://github.com/midudev/canirun.ai/blob/57a8372660d04f6f900bcc90f6cd1d8a6eb827d7/src/pages/api/models/%5Bid%5D.ts) | Explorar una entrada pública de metadatos JSON y sus variantes, en modo opt-in. | Esquema externo no es contrato interno. Tratar errores, ausencia de campos y cambios; sin fallo del producto si el servicio no está disponible. |
| [Assets JSON versionados por hash](https://github.com/midudev/canirun.ai/blob/57a8372660d04f6f900bcc90f6cd1d8a6eb827d7/src/lib/catalog-assets.ts) | Aprender de snapshots inmutables y actualización verificable. | Son assets del sitio, no un contrato de exportación estable. No consumir sprites ni asumir una API pública de snapshots. |
| [Documentación de `runai`](https://github.com/midudev/canirun.ai/blob/57a8372660d04f6f900bcc90f6cd1d8a6eb827d7/packages/runai/README.md) | Evaluar importación de JSON de solo lectura (`runai --json`, `runai browse … --json`, `runai show … --json`); estudiar verificación de descargas, invalidación de mediciones, smoke tests y procedencia de releases. | Solo una instalación elegida por la persona, versión comprobada y ejecución autorizada; ningún instalador, descarga, inicio, acceso a SQLite ni lectura de secretos por defecto. |

Flujo candidato: fuente opcional → normalizador y validación locales →
metadatos versionados/cache local → evaluación Rust con supuestos
explícitos → mediciones del motor elegido → decisión de configuración →
proxy privado. Mantener el catálogo de referencia y el estado operativo
separados: un modelo anunciado externamente no está instalado, verificado,
cargado ni necesariamente soportado por el motor.

Orden de preferencia:

1. Continuar con el catálogo conservador incluido y las fuentes primarias
   de los modelos; mantener el funcionamiento sin red.
2. Probar una importación manual de una pequeña selección de metadatos
   públicos o JSON aportado por el usuario, sin dependencia nueva.
3. Solo si aporta valor, evaluar un importador opt-in de los endpoints GET
   documentados o de la CLI instalada, con adaptador y versión explícitos.
   No integrar los paquetes JS/TS como dependencia obligatoria de Rust/Python;
   tampoco hacer scraping del sitio.
4. Una integración de `runai` como motor opcional sería una evaluación
   separada, posterior, con su daemon local elegido y operado por la persona.
   Debe resolver las fricciones de ADR-001 D3 y del
   [contrato de adaptador v1](../adapter-contract.md): identificación del
   modelo realmente activo, parámetros de runtime, ownership del registro,
   autenticación, errores y JSON/SSE. La validación de `OllamaAdapter`
   contra un daemon real (0.40.26) ya documentada en ADR-001 y el contrato
   ofrece un precedente propio de esa metodología, no evidencia de soporte
   de `runai`. No se presume compatibilidad por compartir formato OpenAI;
   no se instala ni inicia `runai` automáticamente.

### Procedencia y derechos

El README del upstream declara MIT. En la revisión fijada no se encontró
el archivo raíz `LICENSE` en esa ruta, ni declaración de licencia en los
manifiestos revisados de `@canirun/models` y `@canirun/compatibility`.
Esto no invalida la declaración MIT ni determina derechos de cada dato;
antes de copiar, adaptar o redistribuir código/datos, verificar el texto
aplicable, los avisos exigidos y los derechos de componentes y fuentes
terceras. Ante duda, limitarse a referencia y consulta autorizada; no
redistribuir hasta aclararla. LLM LAN Server conserva Apache-2.0; un recurso
externo no se relicencia por incorporarlo al proyecto.

- Atribuir fuente, autor/proveedor, URL, revisión o versión, fecha de
  consulta, licencia/condiciones aplicables y modificaciones. Si se
  incorporan materiales, crear los avisos de terceros pertinentes y
  preservar los del origen.
- Identificar versión de modelo, licencia de pesos y restricciones de uso
  independientes de la licencia del catálogo. Comprobar repo, revisión,
  fichero, bytes y digest verificable (incluido el proyector cuando proceda);
  nunca inventar un hash ni aceptar condiciones en nombre de otra persona.
- No incorporar por defecto índices, puntuaciones o datasets de terceros
  (por ejemplo Artificial Analysis). Requieren comprobación de derechos,
  versión/metodología y comparabilidad; una puntuación de calidad externa
  no demuestra rendimiento ni calidad de una cuantización local.
- Documentar origen y fecha de cada dato normalizado; un snapshot futuro
  debe registrar hash propio (integridad, no prueba de autoría ni seguridad),
  versión del esquema y procedencia. Sin actualizaciones silenciosas ni
  sustitución de perfiles propios por datos externos no validados.

### Privacidad y resiliencia

El importador candidato trabaja con datos no confiables: schema y límites
de tamaño, tipos, rangos, unidades, IDs, duplicados, timeouts y rechazo de
entradas mal formadas. Nunca ejecutar comandos/URLs suministrados por el
catálogo, ni descargar o borrar pesos sin petición explícita; una lista de
modelos no autoriza instalación. Fallos, ausencia de conexión o datos
caducados no deben bloquear el flujo offline ni dañar el registro local.
Conservar el último snapshot válido solo con origen y fecha visibles.

Por defecto la detección y evaluación son locales. No llamar a
`POST /api/compatibility` ni `POST /api/recommend` de CanIRun.ai, que
reciben hardware; cualquier comparación remota posterior requiere decisión
explícita, indicar destino/datos enviados y minimizar los campos. No
transmitir prompts, resultados, rutas, IPs privadas, credenciales,
identificadores de máquina ni telemetría desde la integración. Incluso GET
externo revela información de conexión y debe ser iniciado/autorizado.
El upstream documenta telemetría configurable en `runai`; antes de cualquier
ejecución integrada comprobar su versión, comportamiento offline y controles,
no asumir privacidad por el solo hecho de ser local.

Mantener loopback como default, acceso LAN únicamente por host explícito y
`LIVETOKENS_API_KEY`; clientes por el proxy. No exponer directamente un
daemon de terceros ni trasladar su token al cliente. No versionar
registros específicos de equipos, secretos, rutas privadas ni logs.

## D4 — Evidencia operativa propia

Separar en toda salida **referenciado** (fuente externa), **estimado**
(modelo de cálculo local con supuestos), **medido** (corrida real y
reproducible) y **desconocido** (no inferir ni inventar). Una variante de
modelo requiere identificación exacta; máximos de contexto publicados son
límites declarados, no contexto viable bajo carga.

El siguiente paso no es crear otro catálogo o benchmark runner: reutilizar
`scripts/measure-memory.py` y `workflows/benchmark/` del repositorio y
contrastar sus resultados con las referencias externas. Ya existe evidencia
RSS en Apple M4 Max del [roadmap v0.3](../ROADMAP.md#v03--validación-y-recomendador);
RSS no aísla las asignaciones de Metal. Las pruebas Linux y varias
configuraciones permanecen pendientes.

- Registrar modelo/artefacto y digest, cuantización, contexto/KV, versión de
  motor y driver, plataforma, capacidad y presupuesto libre, modo de carga,
  parámetros de inferencia, número de sesiones y protocolo de prueba.
- Medir carga y pico de memoria (RSS, VRAM separada cuando se pueda observar,
  presión de memoria en sistemas unificados), TTFT, tokens/s de generación,
  duración y resultados de éxito/fallo. Separar prefill de decode si se
  miden ambos; reportar p50/p95 solamente con muestras suficientes y
  describir su número, repetición y warm-up.
- Invalidar o marcar obsoleta una medición al cambiar huella de hardware,
  versión relevante, artefacto o configuración. No mezclar estimaciones
  externas con throughput real ni extrapolar a otras GPU como garantía.
- Probar modelo que cabe y uno que excede el presupuesto sin forzar OOM,
  advertencia y recuperación ante recursos insuficientes, salud, autenticación,
  endpoint y JSON/SSE. Para uso compartido, investigar carga, límites y
  comportamiento ante cancelación/colas antes de prometer concurrencia.
  Utilizar prompts sintéticos y datos de prueba, no información privada.

## Criterios de aceptación antes de implementar

- [ ] Cerrar las validaciones prioritarias v0.3 disponibles y registrar
      hardware real pendiente, sin confundir RSS con VRAM.
- [ ] Elegir una muestra representativa de candidatos para GPU nominal
      8/12/16/24/32 GiB, además de Apple Silicon/CPU según disponibilidad;
      marcar claramente qué equipos y motores no están validados.
- [ ] Verificar procedencia/licencias de los recursos seleccionados; decidir
      campo a campo qué se referencia y qué se puede reutilizar.
- [ ] Especificar un contrato de importación local opcional y acotado;
      preservar `hardware.json` v1 y contratos existentes o proponer
      explícitamente una revisión versionada si es indispensable.
- [ ] Diseñar pruebas del normalizador con fixtures no sensibles, cambios de
      esquema, datos inválidos, duplicados, ausencia de red y reversión.
- [ ] Demostrar valor frente a los perfiles actuales (cobertura útil,
      estimación mejor fundada o menor esfuerzo de validación) antes de
      añadir dependencia o integración de runtime.
- [ ] Someter cualquier nuevo backend, modificación de esquema o política
      de red a una decisión y pruebas separadas, respetando ADR-001.

## Consecuencias y límites

El catálogo externo puede ampliar cobertura sin duplicar su mantenimiento,
pero introduce caducidad y riesgo de dependencia, divergencia, licencias y
privacidad. La ruta opcional, verificable y offline conserva la fundación
propia; el valor recurrente se evaluará en el servicio, no en el tamaño del
catálogo. No se han importado datos externos, instalado dependencias, enviado
perfiles de hardware, medido nuevas máquinas ni modificado runtime con
este ADR. Todas las integraciones y resultados nuevos están pendientes.
