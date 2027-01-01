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

Estas prioridades son criterios de laboratorio. La RX 6600 XT y la RX 580
no figuran en la [matriz de AMD para Linux](https://rocm.docs.amd.com/projects/install-on-linux/en/develop/reference/system-requirements.html)
consultada el 1 de enero de 2027. [Vulkan en llama.cpp](https://github.com/ggml-org/llama.cpp/blob/master/docs/build.md)
es una vía por verificar por separado. El perfil CUDA no evalúa Radeon.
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

## 4. Documenta el contexto realmente probado

Distingue el máximo declarado por la arquitectura, la ventana configurada,
la ventana efectiva que informa el motor y la mayor entrada procesada con
una respuesta correcta. Anota entrada y salida por separado, los tokens
reutilizados, si hubo truncamiento y el tiempo hasta el primer token visible.
Repite con caché fría y caliente. Un acierto aislado demuestra ese caso.
Para recomendar uso diario, registra también errores y latencia en varias
rondas con herramientas y una tarea de recuperación verificable.

Si el motor lee expertos desde SSD, conserva esa prueba como configuración
distinta. El perfil actual calcula residencia de los pesos seleccionados.
Un bloqueo de ese escenario deja abierta la variante con lectura desde disco.
La batería breve por rol tampoco genera por sí sola entradas de 64K o 128K.

## 5. Registra la decisión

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
