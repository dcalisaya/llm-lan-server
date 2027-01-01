# Laboratorio de inferencia local

¿Cabe un modelo de 32 GiB en una GPU de 16 GiB? Para responder necesitas
saber qué archivos se cargan, dónde residen y cuánto espacio queda para el
contexto. En esta práctica vas a comparar tres distribuciones del mismo
conjunto de pesos sin iniciar el motor.

**Objetivo** — Identificar qué configuración merece una prueba real y qué
evidencia falta. Necesitas la [consola compilada](../README.md#uso) y acceso
de lectura a pesos locales. La práctica funciona sin conexión y no modifica
el registro.

## Qué merece una prueba

Para programación con agentes, el laboratorio prioriza **64K y 128K por
sesión**. La ventana incluye instrucciones, historial, herramientas, entrada
y salida. Reserva espacio para la respuesta. Una prueba breve sirve para
verificar la instalación y el transporte. Para recomendar un equipo hay que
repetir una tarea representativa cerca del límite que interesa.

| Equipo | Prioridad del laboratorio | Qué verificar |
| --- | --- | --- |
| Apple Silicon con memoria unificada | Contexto largo con modelos de trabajo como Muse-Glimmer o NemoChonk | Memoria disponible, expertos residentes y lecturas de SSD, latencia inicial y presión sostenida |
| NVIDIA con 16 GiB | Contexto largo con Muse-Glimmer o variantes de Qwen4 | VRAM libre, tipo de KV, distribución de expertos y capacidad de RAM |
| Radeon RX 6600 XT | Exploratoria con un modelo pequeño como Qwen3 4B | Confirmar aceleración y controladores antes de invertir en pruebas largas |
| Radeon RX 580 | Fuera de la validación prioritaria de agentes a 64–128K | Si ya existe una instalación funcional, documentar consumo y tiempo por tarea antes de dedicarle más recursos |

Estas prioridades son criterios de laboratorio, no validaciones. La RX 6600
XT y la RX 580 no figuran en la [matriz de AMD para Linux](https://rocm.docs.amd.com/projects/install-on-linux/en/develop/reference/system-requirements.html)
consultada el 1 de enero de 2027. [Vulkan en llama.cpp](https://github.com/ggml-org/llama.cpp/blob/master/docs/build.md)
es una vía por verificar por separado. El perfil CUDA no evalúa GPU AMD.
Cada tarjeta se considera individualmente. Sumar la VRAM de varias tarjetas
presupondría una distribución que la edición comunidad no valida.

## 1. Identifica la variante

Desde la raíz del proyecto, sustituye la ruta y el filtro por los de tu
colección. Para consultar la caché local de Hugging Face puedes usar
`--hf-cache` en lugar de `--path` o combinar ambos.

```sh
bin/llm-lan models discover --path /ruta/modelos
bin/llm-lan models inspect qwen4 --path /ruta/modelos --json
```

Busca el nombre exacto en `artifacts[].name`. Revisa el origen, la revisión,
el formato y los roles de `components`. Un índice Safetensors puede representar
muchos fragmentos. Un archivo pequeño podría ser un proyector o un borrador.
Si hay archivos ausentes, resuelve primero la identificación del conjunto.

Para un GGUF en Apple Silicon basta con una consulta como esta si el filtro
identifica un solo conjunto. Ajusta el filtro a la variante instalada.

```sh
bin/llm-lan benchmark --profile nemochonk --path /ruta/modelos \
  --engine splash --task coding --context long --device ram --json
```

En Apple Silicon la memoria es unificada. Cuenta una sola vez el presupuesto
disponible después de la reserva del sistema.

## 2. Cambia una variable a la vez

En Linux con NVIDIA, el ejemplo usa Qwen4 Compact de Strata. El directorio
de prueba contiene pesos principales, PLE, visión y MTP. Comprueba que esos
roles aparecen en tu inventario antes de repetir los pasos.

```sh
perfil=(bin/llm-lan benchmark --profile qwen4 --path /ruta/modelos
        --variant Qwen4-35B-A3B-Compact.strata --engine strata
        --task coding --device cuda --context long --concurrency 1 --json)

# A. Todos los componentes en la GPU.
"${perfil[@]}"

# B. Solo el principal y PLE en la GPU.
"${perfil[@]}" --aux ple

# C. Misma selección que B, con PLE en RAM.
"${perfil[@]}" --aux ple --ram-aux ple
```

Estos comandos usan arreglos de Bash o Zsh. `--aux` selecciona funciones
auxiliares y `--ram-aux` propone su ubicación. Ninguna opción mueve archivos,
configura el motor ni garantiza que permita esa distribución.

### Qué muestran los números

En una colección de referencia, los pesos principales ocupan 10,70 GiB y
PLE ocupa 20,27 GiB. Visión y MTP suman unos 1,18 GiB. La tabla usa el
extremo inferior de la hipótesis de ejecución, 2 GiB, con valores redondeados.

| Escenario | Mínimo estimado en GPU | Auxiliares en RAM | Lectura con 16 GiB de VRAM |
| --- | ---: | ---: | --- |
| A. Todos | 34,15 GiB | 0 GiB | Excede la capacidad física |
| B. Principal y PLE | 32,97 GiB | 0 GiB | Excluir visión y MTP resulta insuficiente |
| C. PLE en RAM | 12,70 GiB | 20,27 GiB | Faltan datos de KV y soporte del motor |

En C, comprueba que la RAM disponible después de la reserva cubra PLE.
El margen de GPU se calcula sobre la **VRAM libre** menos 1,5 GiB. El
motor podría consumir hasta 5 GiB adicionales a los pesos según la hipótesis
del perfil. La caché KV de este ejemplo es desconocida. El valor de 12,70 GiB
es un mínimo estimado que omite esa caché. Sin KV conocida, el mismo mínimo aparece a 64K y 128K.

## 3. Interpreta el informe

Con `--context long` lee por separado los dos objetos de `viability_targets`.
Cada objeto contiene la evaluación de una ventana. Para una sola usa
`--context 64k` o `--context 128k` y consulta `viability`.

1. Comprueba `inventory.components[].placement` para saber qué se contó.
2. Contrasta `inventory.device_budget_gib` y `estimate` de cada ventana. Si hay
   auxiliares separados en RAM, consulta además `inventory.host_status`.
3. Lee `blockers` y `checks` de cada ventana. Un presupuesto excedido
   descarta esa distribución. Un límite superior desconocido exige más
   evidencia. Aunque haya margen, verifica la ubicación real de los pesos.
4. Repite con otra concurrencia o contexto. Si `kv_gib` es `null`, dos mínimos
   iguales dejan abierto el coste de ampliar el contexto.

## 4. Compara residencia completa y lectura desde SSD

En un modelo de mezcla de expertos, el motor puede conservar una parte de
los expertos en memoria y leer otros bloques bajo demanda. Para estimar el
ahorro necesitas su tamaño en bytes. El porcentaje de expertos cargados
puede ser engañoso si las capas usan cuantizaciones diferentes.

### Práctica con NemoChonk y Splash

Usa un GGUF con tabla de tensores reconocible y su borrador en el directorio
`draft/`. Estos ejemplos de Bash y Zsh mantienen constantes la ventana, la
concurrencia y el presupuesto. Solo cambian la residencia y la precisión KV.

```sh
perfil=(bin/llm-lan benchmark --profile nemochonk --path /ruta/modelos
        --engine splash --task coding --context long --device ram
        --concurrency 1 --memory-limit-gib 28 --json)

"${perfil[@]}" --kv-type int8
for tipo in fp16 int8 int4; do
  "${perfil[@]}" --kv-type "$tipo" --expert-memory-mib 11686 --embedding-cache-mib 7
done
```

El caso de referencia corresponde a un GGUF de 24,92 GiB y un borrador de
1,04 GiB. La tabla de tensores permite separar 22 224 MiB de expertos y
432 MiB de tabla de tokens. El ejemplo conserva 11 686 MiB de expertos y
7 MiB de caché de filas. Usa valores de residencia observados cuando estén
disponibles. Las opciones de la consola expresan hipótesis y no se envían
al motor.

| Distribución | KV de atención a 128K | Proceso a 64K | Proceso a 128K |
| --- | ---: | ---: | ---: |
| Completa, INT8 | 0,50 GiB | 28,21–31,21 GiB | 28,46–31,46 GiB |
| Parcial, FP16 | 1,00 GiB | 17,76–20,76 GiB | 18,26–21,26 GiB |
| Parcial, INT8 | 0,50 GiB | 17,51–20,51 GiB | 17,76–20,76 GiB |
| Parcial, INT4 | 0,25 GiB | 17,38–20,38 GiB | 17,51–20,51 GiB |

Son **estimaciones** para una sesión. En este archivo ocho capas declaran
cabezas KV. A 128K, pasar de FP16 a INT8 ahorra unos 0,50 GiB de datos KV.
La distribución parcial reduce los pesos residentes en 10,71 GiB.
Las escalas de cuantización, estados recurrentes, índices, búferes y la
caché del sistema pueden variar. La fila INT4 sirve para explorar sensibilidad
y requiere confirmar soporte del motor.

Compara `estimate.process_limit` con `estimate.available_now` en cada
ventana. La primera cifra de referencia es un límite propuesto para el
proceso. La segunda evaluación refleja la memoria disponible durante la
consulta. En Apple Silicon revisa también la [presión del sistema](operations.md#memoria-unificada-en-apple-silicon).
Si aparece `monitor_unified_memory`, comprueba primero los requisitos
pendientes y empieza con una sola sesión. Compara la presión máxima y
la variación del swap antes de ampliar la ventana.

Para validar el cálculo registra el pico de memoria en la misma ejecución
que la entrada larga. Mide tiempo hasta el primer token visible, velocidad
de generación y actividad de disco. Una respuesta correcta cerca de 128K
acredita esa solicitud. Por sí sola no permite calcular el error de la
estimación del pico de memoria.

## 5. Mide recuperación y reutilización de contexto

**Esta etapa genera carga real.** Usa un motor identificado por el proxy
con una sola ranura y la ventana requerida. Elige una ventana por ejecución.
`--profile ... --context long` estima dos escenarios sin inferencia.
`--long-context` mide una ventana sin reiniciar el servidor ni cambiar su
configuración.

```sh
bin/llm-lan benchmark --identify --json
```

Comprueba nodo, motor, compilación, modelo y contexto. Sustituye los valores
del ejemplo por los de esa consulta. Empieza con 64K. Antes de pasar a 128K
confirma de nuevo la ventana efectiva y la memoria disponible.

```sh
bin/llm-lan benchmark --long-context 64k --max-tokens 1024 \
  --node llm-lan-ejemplo --engine llama.cpp --build compilacion --model modelo-interno
```

La prueba usa dos solicitudes JSON breves para estimar la longitud de un
bloque de texto con el tokenizador activo. Después envía cinco solicitudes
SSE por ronda, una cada vez. La primera entrada contiene tres códigos de
estación cerca del 10 %, 50 % y 90 % de un archivo sintético repetitivo.

| Fase | Qué pregunta | Qué observar |
| --- | --- | --- |
| `fresh` | Código inicial | Entrada nueva y coste de procesamiento |
| `replay` | La misma petición exacta | Tokens reutilizados y tiempo hasta el primer texto |
| `middle` | Código central | Recuperación tras añadir un turno |
| `end` | Código final | Recuperación hacia el final del archivo |
| `recall` | Tres códigos en orden inverso | Seguimiento de instrucciones con historial |

El historial incluye respuestas de referencia para aislar los fallos de
cada fase. El último turno puede recuperar códigos del diálogo reciente.
Esta prueba controla el crecimiento de la conversación. Falta evaluar
sesiones autónomas con herramientas, distracciones reales y errores acumulados.

La entrada apunta al 98 % de la ventana útil. Se restan primero los tokens
reservados para la salida. Con 64K y 1024 de salida quedan 64 512 tokens
útiles. La prueba acepta de 61 287 a 64 512 tokens de entrada informados por
el motor. Un acierto sin cobertura comprobada no cuenta. Una entrada repetida
puede tener poca reutilización y una nueva puede compartir la plantilla.
Consulta los contadores antes de clasificar la caché como fría o caliente.

Para comprobar estabilidad repite el comando con `--repeat 3`. Son 17
solicitudes en total, incluidas las dos de calibración. Compara las fases
por separado entre rondas. Consulta el [contrato de medición](operations.md#medición-de-contexto-largo)
para interpretar contadores ausentes y errores.

### Ejemplo de una ronda en Linux con CUDA

Muse-Glimmer 1.5 30B IQ3_XXS con llama.cpp, KV q8_0 y una sola secuencia
obtuvo 5/5 en cada ventana. Se reservaron 1024 tokens para la salida.
Los tiempos miden la espera hasta el primer texto visible.

| Ventana | Entrada inicial | Primera petición | Repetición idéntica | Pico de GPU muestreado |
| --- | ---: | ---: | ---: | ---: |
| 64K | 63 200 | 37,95 s | 3,80 s | 10 658 MiB |
| 128K | 127 432 | 83,70 s | 4,79 s | 11 196 MiB |

La primera petición ya reutilizó 157 tokens en ambas ventanas. La repetición
reutilizó todos salvo uno. Esta ronda ilustra cuánto cambia la espera al
repetir un prefijo. Queda por medir el arranque en frío y la variación
entre sesiones.

### Ejemplo con expertos en archivos en Apple Silicon

En un equipo con chip Apple M4 Max y 36 GiB de memoria unificada, Splash 1.9.3
cargó NemoChonk 95B-A7B UD-IQ2_XXS con DFlash2, KV INT8, una secuencia
y ventana de 128K. Con 12G para expertos, el motor avisó de presión y
pausó el crecimiento tras calentar. Se reinició con 6G para expertos,
equivalentes a 3525 ranuras de 14 336 y 5542 MiB efectivos. El límite
solicitado de 28G quedó en 27,1 GiB.
Se reservaron 1024 tokens de salida en ambas pruebas.

| Objetivo | Entrada inicial | Primer texto | Repetición | Aciertos | Pico del dispositivo |
| --- | ---: | ---: | ---: | ---: | ---: |
| 64K | 63 204 | 67,85 s | 2,44 s | 5/5 | 10,76 GiB |
| 128K | 127 436 | 141,23 s | 2,42 s | 5/5 | 11,48 GiB |

Las primeras entradas registraron cero tokens reutilizados. Las repeticiones
reutilizaron 63 200 y 127 424 tokens. El motor ya estaba caliente.
Las 114 muestras tomadas cada dos segundos desde la primera entrada larga
mostraron presión normal y swap estable. El pico informado por Splash es
acumulativo desde el arranque y cubre asignaciones del dispositivo.
Falta medir el pico total del proceso para contrastar el presupuesto.

Los contadores de lecturas de expertos sumaron 145,8 GiB hasta el final
de 64K y otros 200,0 GiB durante la prueba de 128K, incluidas las
calibraciones. El volumen físico leído del SSD queda indeterminado.
Una ronda de recuperación sintética deja pendientes sesiones con herramientas
y solicitudes simultáneas.

### Cómo leer la evidencia

Distingue el máximo declarado por la arquitectura, la ventana configurada,
la ventana efectiva que informa el motor y la mayor entrada procesada con
una respuesta correcta. Anota entrada y salida por separado, los tokens
reutilizados, si hubo truncamiento y el tiempo hasta el primer token visible.
Repite con caché fría y caliente. Un acierto aislado demuestra ese caso.
Para recomendar uso diario, registra también errores y latencia en varias
rondas con herramientas y una tarea de recuperación verificable.

Conserva los resultados de lectura desde SSD separados de los de residencia
completa. La batería breve por rol tampoco genera por sí sola entradas de 64K o 128K.

## 6. Registra la decisión

Conserva los informes en un directorio privado junto con la revisión del
programa. Para compartir el resultado, usa una ficha sin rutas locales,
nombres de nodos, credenciales ni registros de servicio.

| Campo | Qué anotar |
| --- | --- |
| Pregunta | Tarea, modalidad, contexto y sesiones simultáneas |
| Entorno | Plataforma, memoria disponible y versión del motor |
| Variante | Origen público, revisión, formato, cuantización y componentes |
| Hipótesis | Ubicación propuesta, reservas y costes desconocidos |
| Evidencia | Separa tamaños observados, estimaciones y mediciones reales |
| Decisión | Descartar la configuración, investigar una condición o autorizar una prueba |

Si el motor admite la distribución y el modelo está activo, continúa con
[la medición mediante proxy](operations.md#medir-motores-externos).
Un agente puede preparar esta ficha siguiendo la [guía de interacción](uso-con-agentes.md).
El [contrato del perfil local](operations.md#perfil-de-archivos-descubiertos)
describe las opciones y los campos para automatizar la lectura.
