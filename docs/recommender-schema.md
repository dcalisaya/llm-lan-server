# Esquemas del recomendador (v1)

El recomendador Rust (`rust/recommender/`, binario `llm-lan-server-recommend`)
consume un catálogo de perfiles y produce recomendaciones de memoria. Los dos
esquemas están versionados: campos aditivos mantienen la versión; un cambio
incompatible (eliminar, renombrar o cambiar la semántica de un campo) sube
`schema_version` y se documenta aquí.

## Entrada: `profiles/hardware.json` (v1)

```json
{
  "schema_version": 1,
  "profiles": [
    {
      "id": "8gb",
      "label": "8 GB",
      "min_memory_gib": 6,
      "max_memory_gib": 10,
      "system_reserve_gib": 2.5,
      "candidates": [
        {
          "model_key": "qwen3-4b-q4km",
          "label": "4B Q4_K_M",
          "weights_gib": 2.8,
          "runtime_overhead_gib": 0.8,
          "kv_cache_gib": 0.8,
          "context_tokens": 4096,
          "runtime": "llama.cpp"
        }
      ]
    }
  ]
}
```

- La selección de perfil usa rangos `[min_memory_gib, max_memory_gib)`; por
  debajo del rango menor se usa el perfil más pequeño y por encima del mayor,
  el más grande (nunca se abandona la recomendación).
- `system_reserve_gib` es memoria reservada al sistema operativo; no se suma
  al presupuesto del modelo.
- El esquema v1 no admite campos de aplicación (roles de modelos, listas de
  descarga, etc.); los datos de onboarding viven en `config/models.yaml`
  (`role: setup`), no aquí (ADR-001).

## Salida: `--json` (v1)

```json
{
  "schema_version": 1,
  "hardware": {
    "platform": "macos-apple-silicon",
    "architecture": "aarch64",
    "memory_gib": 36.0,
    "gpu_free_gib": null
  },
  "profile": {
    "id": "32gb-plus",
    "label": "32 GB or more",
    "system_reserve_gib": 5.0,
    "usable_memory_gib": 31.0,
    "recommendation_device": "system-memory",
    "device_budget_gib": null
  },
  "recommendations": [
    {
      "model_key": "qwen3-14b-q5km",
      "label": "14B Q5_K_M",
      "runtime": "llama.cpp",
      "context_tokens": 16384,
      "estimated_total_gib": 14.0,
      "command": "make up MODEL=qwen3-14b-q5km"
    }
  ],
  "provenance": {
    "detected": ["hardware.platform", "hardware.architecture", "hardware.memory_gib", "hardware.gpu_free_gib"],
    "assumed": ["…"]
  },
  "note": "Estimates only: …"
}
```

- `hardware`: valores **detectados**; `null` significa «no detectado» y nunca
  se rellena con supuestos.
- `recommendations[]`: candidatos del perfil que caben en el presupuesto
  estimado; `estimated_total_gib = weights_gib + runtime_overhead_gib +
  kv_cache_gib`; `command` es el comando de arranque exacto.
- `provenance` (aditivo): separa campos **detectados** de **supuestos**
  (valores del esquema, derivaciones y estimaciones). `assumed` describe cada
  valor derivado y su regla.
- Modo NVIDIA (`platform == "linux"` con VRAM libre detectada):
  `recommendation_device: "nvidia-vram"`, `device_budget_gib` es la VRAM
  libre menos 1.5 GiB de reserva de dispositivo, y el conjunto de candidatos
  abarca todos los perfiles.

### Sección aditiva `profiles` (`--all-profiles`)

Con `--all-profiles` la salida añade `profiles`: la referencia completa de
los cuatro tramos (8, 12, 16 y 32+ GiB) con sus requisitos y comandos, para
que el Lab los presente sin duplicar la lógica de estimación:

```json
{
  "profiles": [
    {
      "id": "8gb",
      "label": "8 GB",
      "min_memory_gib": 6,
      "max_memory_gib": 10,
      "system_reserve_gib": 2.5,
      "matched": false,
      "candidates": [
        {
          "model_key": "qwen3-4b-q4km",
          "label": "4B Q4_K_M",
          "runtime": "llama.cpp",
          "context_tokens": 4096,
          "weights_gib": 2.8,
          "runtime_overhead_gib": 0.8,
          "kv_cache_gib": 0.8,
          "estimated_total_gib": 4.4,
          "command": "make up MODEL=qwen3-4b-q4km"
        }
      ]
    }
  ]
}
```

`matched: true` marca el perfil seleccionado para la memoria detectada. Los
candidatos de cada tramo son los del catálogo (sin filtrar por ajuste): el
ajuste real a esta máquina ya lo informa `recommendations`.

## Política de versiones

- Aditivo (añadir claves u opcional): mantiene `schema_version: 1`; los
  consumidores deben ignorar claves desconocidas.
- Incompatible: subir `schema_version`, documentar la migración aquí y ajustar
  el validador (`schema_version != 1` falla con error explícito).
- Las estimaciones son orientativas: `note` y `provenance` existen para que
  ningún consumo confunda un valor detectado con una estimación.
