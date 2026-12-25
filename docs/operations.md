# Operaciones

## Preparar

Ejecuta `make setup-local` para crear el entorno Python y una copia local de `config/models.yaml.example`. Instala Rust/Cargo para el recomendador. Descarga un archivo concreto del repositorio del modelo con:

```sh
bash scripts/download-model.sh <hugging-face-repo> <filename> [destination-name]
```

El script requiere la CLI `hf` (`python3 -m pip install -U huggingface_hub`). Revisa la procedencia y declara la ruta exacta en el registro ignorado. La primera ejecución de un motor puede ocupar memoria y almacenamiento importantes.

## Recomendar y arrancar

```sh
make recommend
make lab
make start
make status
make smoke
```

Las recomendaciones estiman memoria para pesos, runtime y KV cache y reservan memoria para el sistema. Ajusta contexto y cuantización al modelo real. El comando sugerido solo arrancará si ese modelo ya está registrado y sus archivos están presentes.

## Clientes

Usa `http://127.0.0.1:8082/v1` en clientes locales. El proxy expone un ID estable y redirige las solicitudes al modelo activo. Comprueba `/health` antes de enviar completions.

## Acceso LAN

El proxy y Lab escuchan en loopback de forma predeterminada. Para abrir el proxy en la red local, configura `API_HOST=0.0.0.0` y una clave larga en `LIVETOKENS_API_KEY` dentro de `.env`, y luego ejecuta `make api-bg`. El script rechaza un host no loopback sin clave. Comparte con clientes autorizados la URL `http://<ip-local>:8082/v1` y usa un perfil compatible con OpenAI, por ejemplo:

```json
{
  "baseURL": "http://<ip-local>:8082/v1",
  "apiKey": "<LIVETOKENS_API_KEY>",
  "models": [{ "id": "local-model", "name": "LLM Lan Server local" }]
}
```

No publiques la clave ni la guardes en archivos versionados. El Lab permanece en `127.0.0.1:8090`.

## Detener y revisar

Usa `make logs` para los registros locales y `make down` para detener los servicios. Modelos, logs y secretos permanecen fuera del control de versiones.
