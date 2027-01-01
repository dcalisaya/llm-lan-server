# Cómo evaluar un modelo con un agente y llm-lan

Tú eliges la tarea y el equipo. El agente consulta la evidencia con `llm-lan`,
explica qué queda por comprobar y espera tu decisión antes de generar carga.
Puedes empezar con este mensaje.

> Quiero usar https://huggingface.co/openbmb/MiniCPM-o-5_5 como asistente
> de voz en este equipo, con dos conversaciones simultáneas. Usa
> `llm-lan benchmark` para revisar el historial y estimar los límites.
> Distingue lo medido aquí, lo publicado y lo estimado. ¿Qué impediría
> probarlo? Trabaja sin conexión, sin instalar, descargar, iniciar ni
> detener servicios. Detente después del diagnóstico.

Para [trabajo de contexto largo](laboratorio.md), adapta la petición.

> Evalúa por separado 64K y 128K con benchmark --profile y --context long.
> Revisa las notas locales autorizadas. Distingue capacidad declarada,
> contexto configurado, entradas reales y respuestas correctas. Identifica
> la precisión de KV, la lectura desde SSD y las diferencias entre pruebas
> frías y calientes. No ejecutes inferencia ni compartas registros privados.

Si el modelo usa [expertos desde SSD](laboratorio.md#4-compara-residencia-completa-y-lectura-desde-ssd),
añade esta indicación.

> Compara residencia completa y parcial con la misma precisión KV. Usa los
> MiB de expertos residentes observados en el motor. Si solo conoces el
> límite configurado, identifícalo como hipótesis. Separa memoria libre,
> límite del proceso y pico medido. Indica si falta alguno de esos datos.

## 1. Decide qué puede ver el agente

- **Agente con terminal en el nodo.** Pídele que ejecute los comandos desde
  la raíz del proyecto. Si el agente usa el mismo motor que vas a evaluar,
  sus consultas compiten por recursos. Para medir, usa un controlador aparte
  y deja el motor libre de otras solicitudes.
- **Agente externo con herramientas.** Confirma dónde ejecuta los comandos.
  La salida puede viajar al proveedor. Limita el acceso a los datos que
  quieras compartir. Si necesitas mantenerlos locales, usa la opción siguiente.
- **Chat sin acceso al equipo.** Ejecuta tú las consultas. Comparte solo
  plataforma, memoria, variante, versión del motor, escenarios y resultados
  relevantes. Omite direcciones, rutas, identificadores privados, claves,
  archivos de configuración y registros completos.

El historial pertenece al directorio de trabajo de cada instalación. Para
comparar dos equipos, consulta ambos por separado. `--node` comprueba la
identidad esperada durante la medición. La conexión al equipo se hace aparte.

## 2. Revisa lo que ya se sabe

Con la [consola compilada](../README.md#uso), el agente puede ejecutar
estas consultas sin cargar el modelo.

```sh
bin/llm-lan status --json
bin/llm-lan doctor --json
bin/llm-lan engines --json
bin/llm-lan models discover --json
bin/llm-lan benchmark --list --json
bin/llm-lan benchmark --history --json
bin/llm-lan benchmark --profile openbmb/MiniCPM-o-5_5 --concurrency 2 --json
```

Si tienes pesos fuera de `models/`, indica al agente los directorios que
puede consultar. Por ejemplo, para [inspeccionar variantes](operations.md#descubrir-modelos-locales-y-componentes)
sin abrir una sesión de inferencia puedes pedirle lo siguiente.

> Ejecuta `bin/llm-lan models inspect qwen4 --hf-cache --path /ruta/modelos --json`.
> Separa las variantes por origen y revisión. Distingue pesos principales,
> auxiliares y fragmentos faltantes. Indica qué queda por verificar antes
> de estimar memoria. No modifiques el registro.

Para [comparar alternativas de memoria](laboratorio.md), continúa así.

> Usa el mismo filtro y los mismos orígenes con benchmark --profile.
> Si hay varias variantes, enuméralas antes de elegir. Calcula el presupuesto
> con todos los componentes y luego solo con los necesarios para mi tarea.
> Señala qué ubicaciones admite realmente el motor y cuáles son hipótesis.
> Detente antes de iniciar servicios.

El [inventario de motores](operations.md#descubrir-motores-sin-iniciarlos)
distingue ejecutables y servicios. Para investigar una iniciativa nueva,
añade `--candidate NOMBRE_DEL_BINARIO` a `engines`. Un ejecutable detectado
puede estar inactivo. `--list` muestra las tareas
reutilizables. Antes de escribir pruebas nuevas, revisa qué evalúan y cómo
se califican. Para aprovechar notas locales autorizadas, añade
`--lessons RUTA_DE_NOTAS` al perfil y comprueba la variante en las líneas
indicadas. Una coincidencia por nombre es solo una pista.

Si aceptas consultar fuentes públicas, indica al agente qué ID puede enviar.

> Consulta Hugging Face para ese repositorio público. Cita la fuente, la
> tarea, la variante y el equipo de referencia. Si falta algún dato, márcalo
> como desconocido. ¿Qué evidencia cambia tu recomendación?

```sh
bin/llm-lan benchmark --profile openbmb/MiniCPM-o-5_5 --concurrency 2 --online --json
```

El [perfil](operations.md#perfilar-antes-de-medir) consulta metadatos y
evaluaciones disponibles con `--online`. No descarga pesos. Para cada
contexto, revisa la reserva del sistema, los pesos, la memoria adicional del
motor y la caché KV de las sesiones. En NVIDIA separa VRAM y RAM. En Apple
Silicon cuenta una sola vez la memoria unificada. Si faltan datos de la
arquitectura, deja el límite de contexto pendiente de medición.

### Comprueba la variante que te interesa

> Evalúa la variante Q4_K_M con el motor de la receta publicada. Usa dos
> sesiones de voz de 16 384 tokens cada una. Separa los límites del equipo
> de la memoria libre actual. Explica qué cambiaría si libero recursos.

```sh
bin/llm-lan benchmark --profile openbmb/MiniCPM-o-5_5 \
  --engine llama.cpp-omni --variant MiniCPM-o-5_5-Q4_K_M.gguf \
  --task voice --context 16384 --concurrency 2 --device ram --json
```

En [viabilidad](operations.md#viabilidad-de-una-configuración), compara
`estimate.ram` con `estimate.available_now`. Si el primero dice `candidate`
y el segundo `exceeds_budget`, el equipo podría tener capacidad suficiente
cuando cambie la carga. El agente debe informar del margen sin cerrar procesos.
En Apple Silicon pide al agente que indique la presión actual y el swap.
Si recibe `monitor_unified_memory`, debe explicar qué falta verificar y
proponer una prueba controlada. Después, pídele que revise `memory.unified`
en el historial y separe el uso del sistema del consumo del motor.
En NVIDIA puedes repetir con `--device cuda` y revisar `estimate.gpu_resident`.

**Ejemplo de respuesta para el caso de voz**

> Pendiente de verificación. La [receta de OpenBMB](https://github.com/OpenBMB/MiniCPM-o/blob/main/docs/minicpm_o5dot5/SKILL_en.md)
> que recoge el perfil usa `llama.cpp-omni` y `llama-omni-server` para una
> sesión. Esa ruta aún carece de integración en la consola. Antes de probar
> dos sesiones hay que verificar el servidor y el transporte de audio.
> La batería de texto por sí sola no demuestra que la voz funcione.

## 3. Elige qué motor merece una prueba

La consola gestiona llama.cpp y puede medir Splash como motor externo
si el proxy verifica su identidad. TensorFold, Strata y Basalt siguen en
investigación. Consulta los [niveles de integración](operations.md#motores-y-niveles-de-integración)
y confirma la compilación y el artefacto locales antes de medir.

| Candidato | Qué comprobar antes de medir |
| --- | --- |
| [llama.cpp v1.3.0](https://github.com/ggml-org/llama.cpp/releases/tag/v1.3.0) | Es la ruta gestionada por la consola. Identifica la compilación Metal o CUDA, la arquitectura admitida y el GGUF exacto. Úsala como referencia si admite la tarea. |
| [TensorFold v1.5.2](https://github.com/ashhart/TensorFold/releases/tag/v1.5.2) | [FITQ](https://github.com/Morrowmake/fitq/releases/tag/v2.0.7) identifica el formato de cuantización. Para Qwen4 en NVIDIA, la [receta de Aktor](https://github.com/aktor-lab/Qwen4-TensorFold-FITQ/blob/main/ENGINE_PIN.json) fija su propia revisión de TensorFold. Registra esa revisión, el paquete y el modelo auxiliar si se usa. |
| [Strata v0.2.48](https://github.com/Niko1221/Strata/releases/tag/v0.2.48) | Para [Qwen4](https://huggingface.co/strata-engine/Qwen4-35B-A3B-Strata), distingue Compact, Balanced y Ultra. Verifica la aceleración especulativa efectiva y el contexto sostenido en la GPU elegida. |
| [Basalt v0.12.0](https://github.com/jesdga95/basalt/releases/tag/v0.12.0) | En Linux x86_64 comprueba primero los [requisitos de Blackwell](https://github.com/jesdga95/basalt#readme), la capacidad de cómputo y el modelo admitido. Saber que la tarjeta es NVIDIA resulta insuficiente. |
| [Splash 1.9.3](https://github.com/incoai/splash/releases/tag/1.9.3) | En Apple Silicon verifica el motor externo con `benchmark --identify` y el [proxy Rust](adapter-contract.md#identidad-de-medición-en-el-proxy-rust). El control de carga de la consola Rust sigue limitado a llama.cpp. |

Antes de atribuir un informe a un motor externo, verifica el [contrato del adaptador](adapter-contract.md),
la identidad del motor, compilación y modelo, y las respuestas JSON y SSE
por el proxy. Un endpoint compatible con OpenAI puede responder aunque el
proxy identifique mal el motor. Si hay dudas, detén la comparación.

## 4. Autoriza una medición acotada

Antes de autorizar carga, pide al agente que ejecute
`bin/llm-lan benchmark --identify --json` y te muestre nodo, motor,
compilación, modelo y procedencia. Si falla, revisa la
[identidad del motor](operations.md#medir-motores-externos) y detente.
Sustituye los valores del ejemplo por los que hayas confirmado.

> En llm-lan-ejemplo autorizo una ronda de coding para modelo-q4 con
> motor-ejemplo 1.2.3. Usa una solicitud a la
> vez y hasta 1024 tokens de salida por tarea. Si cambió el nodo, el motor
> o el modelo, detente. Usa la batería incluida y conserva el informe.
> No cambies servicios. Indica qué falló y si hay una comparación válida.

```sh
bin/llm-lan benchmark --node llm-lan-ejemplo \
  --engine motor-ejemplo --build 1.2.3 --model modelo-q4 \
  --role coding --repeat 1 --concurrency 1 --max-tokens 1024 --transport sse --json
bin/llm-lan benchmark --history --json
bin/llm-lan benchmark --compare --json
```

Son tres tareas de razonamiento sobre código. La batería no ejecuta el
código generado. Otros roles disponibles son `assistant`, `automation` y
`agent` (simulado). `--transport sse` elige cómo responde el proxy y
`--json` da formato al informe. Ante un error, consulta el historial antes
de repetir. Si faltan dos informes compatibles, conserva la primera ronda
como referencia.

### Si autorizas una prueba de contexto largo

> Comprueba la identidad y la ventana efectiva con --identify. Si el modelo
> acordado admite 64K, ejecuta una ronda de --long-context 64k con 1024 tokens
> de salida. Fija nodo, motor, compilación y modelo en la orden. Compara la
> entrada inicial con la repetida y muestra los cinco resultados, los tokens
> usados y el pico de memoria observado. Detente si falta cobertura. No
> cambies servicios ni pases a 128K en esta ejecución.

La [práctica del laboratorio](laboratorio.md#5-mide-recuperación-y-reutilización-de-contexto)
explica cómo interpretar las siete solicitudes de una ronda.

## 5. Pide una decisión por rol

> Resume aciertos sobre el total, truncamientos, errores, tiempo hasta el
> primer token, latencia y velocidad. Señala datos ausentes, diferencias
> entre pruebas y qué experimento resolvería la duda. No ejecutes otra ronda.

Para contrastar dos motores usa `bin/llm-lan benchmark --compare-engines --json`.
Si no hay pareja compatible, pide al agente que explique las diferencias
del historial. `--compare` empareja informes por batería y parámetros de ejecución.
Comprueba además hardware, variante, plantilla, contexto, caché y carga
ajena. Si cambian motor y cuantización juntos, la conclusión se aplica a
esa combinación. Si una respuesta se corta al límite de salida, propone
repetir **ambas** configuraciones con el mismo límite ampliado antes de
atribuir la diferencia al motor.

Este flujo aborda las [preguntas 1 y 2 de aceptación](adr/004-onboarding-fresh-install.md).
El perfil documenta viabilidad estimada y el informe aporta evidencia para
una tarea concreta. Quedan por verificar las modalidades fuera de la batería,
la estabilidad sostenida y el consumo máximo de memoria cuando falten mediciones.
