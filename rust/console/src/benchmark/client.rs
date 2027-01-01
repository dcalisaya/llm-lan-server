//! Measure the user-facing proxy. Do not contact an inference backend directly.
use super::tasks::Task;
use crate::{local, services};
use reqwest::{header, Client, Response};
use serde::{Deserialize, Serialize};
use serde_json::{json, Value};
use std::{
    env, fs, io,
    net::{IpAddr, SocketAddr},
    time::{Duration, Instant},
};

#[derive(Clone)]
pub struct Proxy {
    client: Client,
    base: String,
    pub pid: Option<u32>,
}
#[derive(Serialize, Deserialize, PartialEq, Debug, Clone)]
pub struct Identity {
    pub node: Option<String>,
    pub public_model: String,
    pub model: String,
    pub engine: String,
    pub build: Option<String>,
    #[serde(default)]
    pub source: Option<String>,
    #[serde(default)]
    pub digest: Option<String>,
    pub context: Option<u64>,
    pub slots: Option<u64>,
}

fn required(v: &Value, key: &str) -> io::Result<String> {
    v[key]
        .as_str()
        .filter(|s| {
            !s.trim().is_empty()
                && s.trim() == *s
                && !s.eq_ignore_ascii_case("unknown")
                && s.len() <= 256
                && !s.chars().any(char::is_control)
        })
        .map(str::to_owned)
        .ok_or_else(|| io::Error::other(format!("Falta el campo {key} en la identidad del proxy")))
}

fn http_error(r: &Response) -> String {
    format!("HTTP {}", r.status().as_u16())
}
fn network(e: reqwest::Error) -> String {
    if e.is_timeout() {
        "timeout"
    } else {
        "connection_error"
    }
    .into()
}

impl Proxy {
    pub fn new() -> io::Result<Self> {
        let file = match fs::read_to_string(".env") {
            Ok(s) => s,
            Err(e) if e.kind() == io::ErrorKind::NotFound => String::new(),
            Err(e) => return Err(e),
        };
        let get = |key: &str| {
            env::var(key)
                .ok()
                .filter(|v| !v.is_empty())
                .or_else(|| local::setting(&file, key))
                .filter(|v| !v.is_empty())
        };
        let (addr, pid) = if let Some(plan) = services::current() {
            if !plan.proxy || !plan.ready {
                return Err(io::Error::other(
                    "Se requiere una sesión con proxy y modelo activos. Consulta llm-lan status.",
                ));
            }
            (plan.endpoint(), plan.engine_pid)
        } else {
            let host = get("API_HOST").unwrap_or_else(|| "127.0.0.1".into());
            let ip = if host == "localhost" {
                IpAddr::from([127, 0, 0, 1])
            } else {
                host.parse()
                    .map_err(|_| io::Error::other("API_HOST inválido"))?
            };
            if !ip.is_loopback() {
                return Err(io::Error::other("Ejecuta la prueba localmente en el nodo con un proxy administrado o en loopback"));
            }
            let port = if let Some(s) = get("API_PORT") {
                s.parse()
                    .map_err(|_| io::Error::other("API_PORT inválido"))?
            } else {
                let cfg: Value = serde_yaml_ng::from_reader(fs::File::open("config/server.yaml")?)
                    .map_err(io::Error::other)?;
                u16::try_from(cfg["server"]["api_port"].as_u64().unwrap_or(8082))
                    .map_err(io::Error::other)?
            };
            (SocketAddr::new(ip, port), None)
        };
        let mut headers = header::HeaderMap::new();
        if let Some(key) = get("LLM_LAN_API_KEY").or_else(|| get("LIVETOKENS_API_KEY")) {
            let mut auth = header::HeaderValue::from_str(&format!("Bearer {key}"))
                .map_err(|_| io::Error::other("Clave API inválida"))?;
            auth.set_sensitive(true);
            headers.insert(header::AUTHORIZATION, auth);
        }
        let client = Client::builder()
            .default_headers(headers)
            .no_proxy()
            .redirect(reqwest::redirect::Policy::none())
            .connect_timeout(Duration::from_secs(4))
            .timeout(Duration::from_secs(120))
            .build()
            .map_err(io::Error::other)?;
        Ok(Self {
            client,
            base: format!("http://{addr}"),
            pid,
        })
    }
    async fn get(&self, path: &str) -> io::Result<Value> {
        let r = self
            .client
            .get(format!("{}{path}", self.base))
            .timeout(Duration::from_secs(10))
            .send()
            .await
            .map_err(|_| {
                io::Error::other("No se pudo consultar el proxy. Revisa llm-lan status.")
            })?;
        if !r.status().is_success() {
            return Err(io::Error::other(format!("{path} · {}", http_error(&r))));
        }
        r.json()
            .await
            .map_err(|_| io::Error::other(format!("JSON inválido en {path}")))
    }
    pub async fn identify(&self) -> io::Result<Identity> {
        if self.get("/health").await?["backend"] != "up" {
            return Err(io::Error::other("El proxy no tiene un motor disponible"));
        }
        let server = self.get("/v1/server").await?;
        let catalog = self.get("/v1/models").await?;
        let runtime = self.get("/runtime").await?;
        if self.pid.is_some() && services::current().and_then(|p| p.engine_pid) != self.pid {
            return Err(io::Error::other(
                "El proceso del motor cambió. Se descarta la medición.",
            ));
        }
        let [entry] = catalog["data"]
            .as_array()
            .map(Vec::as_slice)
            .unwrap_or_default()
        else {
            return Err(io::Error::other("Se requiere un único modelo activo"));
        };
        let public_model = required(entry, "id")?;
        let model = required(&runtime, "model")?;
        let node = server["node"].as_str().map(str::to_owned);
        if runtime["status"] != "ok"
            || entry["backend_model"] != model
            || server["backend_local"] != true
            || server["public_model"] != public_model
            || server["backend"] != "up"
            || node != services::node()?
        {
            return Err(io::Error::other(
                "Identidad inconsistente entre nodo, catálogo y motor. Se cancela la medición.",
            ));
        }
        let engine = required(&runtime, "backend")?;
        super::evaluation_engine(&engine)?;
        let build = required(&runtime, "build_info")?;
        let source = required(&runtime, "identity_source")?;
        if engine.eq_ignore_ascii_case(&build) {
            return Err(io::Error::other(
                "Falta una versión diferenciada del motor.",
            ));
        }
        match (self.pid.is_some(), source.as_str()) {
            (true, "supervisor") if engine == "llama.cpp" => {}
            (false, "splash_status_v9")
                if engine == "splash"
                    && entry["owned_by"] == "splash"
                    && runtime["source"] == "/status"
                    && runtime["context"].as_u64().is_some_and(|n| n > 0)
                    && runtime["slots"].as_u64().is_some_and(|n| n > 0)
                    && entry["context_length"] == runtime["context"] => {}
            (false, "catalog_v1") => {
                let info = &entry["llm_lan"];
                if info["schema_version"] != 1
                    || info["engine"] != engine
                    || info["build"] != build
                    || entry["context_length"].as_u64().is_some_and(|n| {
                        n > 0 && info["context"].is_number() && info["context"] != n
                    })
                    || info["context"] != runtime["context"]
                    || info["slots"] != runtime["slots"]
                {
                    return Err(io::Error::other(
                        "La declaración del catálogo no coincide con el motor.",
                    ));
                }
            }
            _ => {
                return Err(io::Error::other(
                    "Identidad del motor sin verificar. Se cancela la medición.",
                ))
            }
        }
        Ok(Identity {
            node,
            public_model,
            model,
            engine,
            build: Some(build),
            source: Some(source),
            digest: None,
            context: runtime["context"].as_u64().filter(|v| *v > 0),
            slots: runtime["slots"].as_u64().filter(|v| *v > 0),
        })
    }
    fn body(id: &Identity, task: &Task, stream: bool, max_tokens: u32) -> Value {
        let mut messages = vec![
            json!({"role":"system","content":"Return only the requested JSON value, without Markdown or explanation."}),
            json!({"role":"user","content":task.prompt}),
        ];
        messages.extend_from_slice(&task.turns);
        let mut body = json!({"model":id.public_model,"messages":messages,"max_tokens":max_tokens,"temperature":0,"stream":stream});
        if task.role == "retrieval" && stream {
            body["stream_options"] = json!({"include_usage":true});
        }
        body
    }
    pub async fn count_probe(&self, id: &Identity, task: &Task) -> io::Result<u64> {
        let err = || {
            io::Error::other(
                "La calibración necesita modelo y usage.prompt_tokens en la respuesta JSON.",
            )
        };
        let response = self
            .client
            .post(format!("{}/v1/chat/completions", self.base))
            .json(&Self::body(id, task, false, 1))
            .send()
            .await
            .map_err(|_| err())?;
        if !response.status().is_success() {
            return Err(err());
        }
        let v: Value = response.json().await.map_err(|_| err())?;
        if v["model"] != id.model && v["model"] != id.public_model {
            return Err(err());
        }
        v["usage"]["prompt_tokens"]
            .as_u64()
            .filter(|n| *n > 0)
            .ok_or_else(err)
    }
    pub async fn measure(
        &self,
        id: &Identity,
        task: &Task,
        stream: bool,
        max_tokens: u32,
        round: usize,
    ) -> Sample {
        let body = Self::body(id, task, stream, max_tokens);
        let mut output = Answer::default();
        let start = Instant::now();
        let result = self
            .receive(
                id,
                body,
                &mut output,
                start,
                stream,
                task.role == "retrieval",
            )
            .await;
        let elapsed_ms = start.elapsed().as_secs_f64() * 1000.;
        let error = result.err();
        Sample {
            round,
            read_bytes: None,
            task: task.id.into(),
            role: task.role.into(),
            passed: error.is_none() && task.accepts(&output.text),
            error,
            elapsed_ms,
            first_visible_ms: output.first_ms,
            prompt_tokens: output.prompt_tokens,
            cached_prompt_tokens: output.cached_prompt_tokens,
            finish_reason: output.finish_reason,
            completion_tokens: output.tokens,
            decode_tps: output.decode,
        }
    }
    async fn receive(
        &self,
        id: &Identity,
        body: Value,
        out: &mut Answer,
        start: Instant,
        stream: bool,
        long: bool,
    ) -> Result<(), String> {
        let mut r = self
            .client
            .post(format!("{}/v1/chat/completions", self.base))
            .json(&body)
            .timeout(Duration::from_secs(if long { 900 } else { 120 }))
            .send()
            .await
            .map_err(network)?;
        if !r.status().is_success() {
            return Err(http_error(&r));
        }
        let sse = r
            .headers()
            .get("content-type")
            .and_then(|s| s.to_str().ok())
            .is_some_and(|s| {
                s.split(';')
                    .next()
                    .unwrap_or("")
                    .trim()
                    .eq_ignore_ascii_case("text/event-stream")
            });
        if stream != sse {
            return Err("unexpected_transport".into());
        }
        let mut buffer = Vec::new();
        let mut size = 0;
        let mut event = Vec::new();
        while let Some(chunk) = r.chunk().await.map_err(network)? {
            size += chunk.len();
            if size > 4 * 1024 * 1024 {
                return Err("response_too_large".into());
            }
            buffer.extend_from_slice(&chunk);
            if stream {
                let mut consumed = 0;
                for line in buffer.split_inclusive(|b| *b == b'\n') {
                    if !line.ends_with(b"\n") {
                        break;
                    }
                    consumed += line.len();
                    let line = &line[..line.len() - 1];
                    let line = line.strip_suffix(b"\r").unwrap_or(line);
                    if line.is_empty() && !event.is_empty() {
                        out.event(id, &event, start)?;
                        event.clear();
                    } else if let Some(data) = line.strip_prefix(b"data:") {
                        if !event.is_empty() {
                            event.push(b'\n')
                        }
                        event.extend_from_slice(data.strip_prefix(b" ").unwrap_or(data));
                    }
                }
                buffer.drain(..consumed);
            }
        }
        if !stream {
            out.parse(id, &buffer, false, start)?
        } else if !out.done || !event.is_empty() || !buffer.is_empty() {
            return Err("incomplete_sse".into());
        }
        if !out.model_seen {
            return Err("model_mismatch".into());
        }
        if !out.finished || out.text.trim().is_empty() {
            return Err("incomplete_answer".into());
        }
        Ok(())
    }
}
#[derive(Serialize, Deserialize)]
pub struct Sample {
    #[serde(default)]
    pub round: usize,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub read_bytes: Option<u64>,
    pub role: String,
    pub task: String,
    pub passed: bool,
    pub error: Option<String>,
    pub elapsed_ms: f64,
    pub first_visible_ms: Option<f64>,
    pub prompt_tokens: Option<u64>,
    pub cached_prompt_tokens: Option<u64>,
    pub finish_reason: Option<String>,
    pub completion_tokens: Option<u64>,
    pub decode_tps: Option<f64>,
}

#[derive(Default)]
struct Answer {
    model_seen: bool,
    text: String,
    done: bool,
    finished: bool,
    first_ms: Option<f64>,
    prompt_tokens: Option<u64>,
    cached_prompt_tokens: Option<u64>,
    finish_reason: Option<String>,
    tokens: Option<u64>,
    decode: Option<f64>,
}
impl Answer {
    fn event(&mut self, id: &Identity, data: &[u8], start: Instant) -> Result<(), String> {
        if self.done {
            return Err("data_after_done".into());
        }
        if data == b"[DONE]" {
            self.done = true;
            return Ok(());
        }
        self.parse(id, data, true, start)
    }
    fn parse(
        &mut self,
        id: &Identity,
        data: &[u8],
        stream: bool,
        start: Instant,
    ) -> Result<(), String> {
        let v: Value = serde_json::from_slice(data).map_err(|_| "invalid_json")?;
        if !v["error"].is_null() {
            return Err("api_error".into());
        }
        if let Some(model) = v["model"].as_str() {
            self.model_seen = true;
            if model != id.model && model != id.public_model {
                return Err("model_mismatch".into());
            }
        }
        self.prompt_tokens = v["usage"]["prompt_tokens"].as_u64().or(self.prompt_tokens);
        self.cached_prompt_tokens = v["usage"]["prompt_tokens_details"]["cached_tokens"]
            .as_u64()
            .or(self.cached_prompt_tokens);
        self.tokens = v["usage"]["completion_tokens"]
            .as_u64()
            .or_else(|| v["timings"]["predicted_n"].as_u64())
            .or(self.tokens);
        self.decode = v["timings"]["predicted_per_second"]
            .as_f64()
            .filter(|n| *n > 0.)
            .or(self.decode);
        if stream && v["choices"] == json!([]) && v["usage"].is_object() {
            return Ok(());
        }
        let choice = &v["choices"][0];
        if !choice.is_object() || self.finished {
            return Err("invalid_choice".into());
        }
        let part = &choice[if stream { "delta" } else { "message" }];
        if !part["role"].is_null() && part["role"] != "assistant" {
            return Err("invalid_role".into());
        }
        if let Some(text) = part["content"].as_str() {
            if stream && self.first_ms.is_none() && !text.trim().is_empty() {
                self.first_ms = Some(start.elapsed().as_secs_f64() * 1000.)
            }
            self.text.push_str(text);
        }
        match choice["finish_reason"].as_str() {
            Some(reason @ ("stop" | "length")) => {
                self.finish_reason = Some(reason.into());
                if reason == "length" {
                    return Err("truncated".into());
                }
                self.finished = true;
            }

            Some(_) => return Err("unexpected_finish".into()),
            None => (),
        }
        Ok(())
    }
}
