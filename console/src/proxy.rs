//! OpenAI HTTP surface shared by standalone and supervised inference.
use crate::local;
use axum::{
    body::{Body, Bytes},
    extract::{DefaultBodyLimit, Request, State},
    http::{StatusCode, Uri},
    middleware::{self, Next},
    response::{IntoResponse, Response},
    routing::{get, post},
    Json, Router,
};
use serde_json::{json, Value};
use std::{
    env, fs, io,
    net::{IpAddr, SocketAddr},
    path::Path,
    sync::Arc,
    time::{Duration, Instant, SystemTime},
};
use std::{
    io::{Read, Write},
    sync::atomic::{AtomicBool, Ordering},
};
use subtle::ConstantTimeEq;
use tokio::sync::Mutex;

struct Proxy {
    node: Option<String>,
    gate: Option<Arc<AtomicBool>>,
    client: reqwest::Client,
    base: String,
    backend_local: bool,
    public: String,
    key: String,
    server: Value,
    models: Value,
    context: Option<u64>,
    cache: Mutex<Option<(Instant, Value)>>,
}
type Shared = Arc<Proxy>;

fn yaml(path: &str) -> io::Result<Value> {
    serde_yaml_ng::from_reader(fs::File::open(path)?)
        .map_err(|_| io::Error::other(format!("YAML inválido en {path}")))
}
fn address(host: &str, port: &str) -> io::Result<SocketAddr> {
    let host = if host == "localhost" {
        "127.0.0.1"
    } else {
        host
    };
    let ip = host
        .parse::<IpAddr>()
        .map_err(|_| io::Error::other("Indica una dirección IP o localhost"))?;
    let port = port
        .parse::<u16>()
        .ok()
        .filter(|p| *p > 0)
        .ok_or_else(|| io::Error::other("Puerto inválido"))?;
    Ok(SocketAddr::new(ip, port))
}
#[tokio::main(flavor = "current_thread")]
pub async fn run(managed: bool) -> io::Result<()> {
    let file = match fs::read_to_string(".env") {
        Ok(f) => f,
        Err(e) if e.kind() == io::ErrorKind::NotFound => String::new(),
        Err(e) => return Err(e),
    };
    let setting = |key: &str| {
        env::var(key)
            .ok()
            .filter(|s| !s.is_empty())
            .or_else(|| local::setting(&file, key))
            .filter(|s| !s.is_empty())
    };
    let server = yaml("config/server.yaml")?["server"].take();
    let port = |key, field: &str, default| {
        setting(key).unwrap_or_else(|| server[field].as_u64().unwrap_or(default).to_string())
    };
    let api = address(
        &setting("API_HOST").unwrap_or("127.0.0.1".into()),
        &port("API_PORT", "api_port", 8082),
    )?;
    let backend = address(
        &setting("LLAMA_HOST")
            .unwrap_or_else(|| server["host"].as_str().unwrap_or("127.0.0.1").into()),
        &port("LLAMA_PORT", "port", 8080),
    )?;
    let key = setting("LLM_LAN_API_KEY")
        .or_else(|| setting("LIVETOKENS_API_KEY"))
        .unwrap_or_default();
    if !api.ip().is_loopback() && key.trim().is_empty() {
        return Err(io::Error::other(
            "LLM_LAN_API_KEY es obligatoria fuera de loopback",
        ));
    }
    if api.port() == backend.port() && (api.ip().is_unspecified() || api == backend) {
        return Err(io::Error::other("El proxy apunta a sí mismo"));
    }
    let public = setting("API_MODEL_ID").unwrap_or_else(|| match api.ip() {
        IpAddr::V4(ip) if ip.is_private() => format!("llm-lan-{}", ip.octets()[3]),
        _ => "llm-lan-local".into(),
    });
    let context = setting("LLAMA_CTX_SIZE")
        .and_then(|s| s.parse().ok())
        .or_else(|| server["context_profiles"][setting("CONTEXT_PROFILE")?].as_u64());
    let mut models = if Path::new("config/models.yaml").exists() {
        yaml("config/models.yaml")?["models"].take()
    } else {
        json!({})
    };
    if let Some(map) = models.as_object_mut().filter(|map| !map.is_empty()) {
        let available = local::inventory(Path::new("config/models.yaml"))?;
        map.retain(|name, m| {
            available
                .iter()
                .any(|x| x.name == *name && x.missing.is_empty())
                && (m["vision"] != true || m["mmproj"].as_str().is_some_and(|s| !s.is_empty()))
        });
    }
    let client = reqwest::Client::builder()
        .no_proxy()
        .redirect(reqwest::redirect::Policy::none())
        .connect_timeout(Duration::from_secs(10))
        .read_timeout(Duration::from_secs(600))
        .build()
        .map_err(io::Error::other)?;
    let gate = managed.then(|| Arc::new(AtomicBool::new(false)));
    let state = Arc::new(Proxy {
        node: crate::services::node()?,
        gate: gate.clone(),
        client,
        base: format!("http://{backend}"),
        backend_local: backend.ip().is_loopback(),
        public,
        key,
        server,
        models,
        context,
        cache: Mutex::new(None),
    });
    let app = Router::new()
        .route("/health", get(health))
        .route("/v1/server", get(server_info))
        .route("/runtime", get(runtime))
        .route("/v1/models", get(models_view))
        .route("/v1/completions", post(completion))
        .route("/v1/chat/completions", post(completion))
        .layer(DefaultBodyLimit::max(64 * 1024 * 1024))
        .layer(middleware::from_fn_with_state(state.clone(), authorize))
        .with_state(state);
    let listener = tokio::net::TcpListener::bind(api).await?;
    if let Some(flag) = gate {
        std::thread::spawn(move || {
            let mut byte = [0];
            while io::stdin().read_exact(&mut byte).is_ok() {
                flag.store(byte[0] == 1, Ordering::Release)
            }
            // Losing the private supervisor pipe revokes this managed listener.
            std::process::exit(0)
        });
        writeln!(io::stdout(), "OK")?;
    } else {
        println!("Proxy Rust · http://{api}/v1");
    }
    axum::serve(listener, app).await
}

fn error(status: StatusCode, message: &str, kind: &str, code: &str) -> Response {
    (
        status,
        Json(json!({"error":{"message":message,"type":kind,"code":code,"param":null}})),
    )
        .into_response()
}
async fn authorize(State(p): State<Shared>, req: Request, next: Next) -> Response {
    let valid = req
        .headers()
        .get("authorization")
        .and_then(|h| h.to_str().ok())
        .and_then(|s| s.split_once(' '))
        .is_some_and(|(scheme, key)| {
            scheme.eq_ignore_ascii_case("bearer")
                && bool::from(key.as_bytes().ct_eq(p.key.as_bytes()))
        });
    if !p.key.is_empty() && req.uri().path() != "/health" && !valid {
        return error(
            StatusCode::UNAUTHORIZED,
            "Invalid or missing API key.",
            "authentication_error",
            "invalid_api_key",
        );
    }
    if p.gate.as_ref().is_some_and(|g| !g.load(Ordering::Acquire)) {
        match req.uri().path() {
            "/health" => {
                return Json(json!({"status":"degraded","backend":"down"})).into_response()
            }
            "/v1/server" => return server_info(State(p)).await.into_response(),
            "/v1/models" => return Json(json!({"object":"list","data":[]})).into_response(),
            _ => {
                let mut out = error(
                    StatusCode::SERVICE_UNAVAILABLE,
                    "Inference engine unavailable.",
                    "api_error",
                    "engine_unavailable",
                );
                out.headers_mut()
                    .insert("retry-after", "2".parse().unwrap());
                return out;
            }
        }
    }
    next.run(req).await
}
fn entries(v: &Value) -> impl Iterator<Item = &Value> {
    v["data"]
        .as_array()
        .into_iter()
        .flatten()
        .filter(|m| m["id"].is_string())
}
fn canonical(v: &Value) -> Option<&Value> {
    entries(v)
        .find(|m| m["root"].as_str().unwrap_or("").is_empty())
        .or_else(|| entries(v).next())
}
impl Proxy {
    async fn get(&self, path: &str) -> Option<Value> {
        let r = self
            .client
            .get(format!("{}{path}", self.base))
            .send()
            .await
            .ok()?;
        if !r.status().is_success() {
            return None;
        }
        r.json().await.ok()
    }
    async fn normalize(&self, body: &mut Value) {
        let mut cache = self.cache.lock().await;
        if self.gate.is_some()
            || !matches!(&*cache,Some((at,_)) if at.elapsed()<Duration::from_secs(2))
        {
            let Some(v) = self.get("/v1/models").await else {
                return;
            };
            if canonical(&v).is_none() {
                return;
            }
            *cache = Some((Instant::now(), v));
        }
        if let Some((_, v)) = &*cache {
            if body["model"] == self.public || !entries(v).any(|m| m["id"] == body["model"]) {
                if let Some(active) = canonical(v) {
                    body["model"] = active["id"].clone()
                }
            }
        }
    }
}
async fn server_info(State(p): State<Shared>) -> Json<Value> {
    let up = match &p.gate {
        Some(g) => g.load(Ordering::Acquire),
        None => health(State(p.clone())).await.0["backend"] == "up",
    };
    Json(
        json!({"schema_version":1,"node":p.node,"backend_local":p.backend_local,"public_model":p.public,"backend":if up{"up"}else{"down"}}),
    )
}
async fn health(State(p): State<Shared>) -> Json<Value> {
    let up = p
        .client
        .get(format!("{}/health", p.base))
        .send()
        .await
        .is_ok_and(|r| r.status() == 200)
        || p.get("/v1/models")
            .await
            .is_some_and(|v| canonical(&v).is_some());
    Json(if up {
        json!({"status":"ok","backend":"up"})
    } else {
        json!({"status":"degraded","backend":"down"})
    })
}
fn unreachable() -> Response {
    error(
        StatusCode::BAD_GATEWAY,
        "Inference backend unreachable.",
        "api_error",
        "backend_unreachable",
    )
}
async fn completion(State(p): State<Shared>, uri: Uri, bytes: Bytes) -> Response {
    let Ok(mut body) = serde_json::from_slice::<Value>(&bytes) else {
        return error(
            StatusCode::BAD_REQUEST,
            "Request body must be valid JSON.",
            "invalid_request_error",
            "invalid_json",
        );
    };
    if !body.is_object() {
        return error(
            StatusCode::BAD_REQUEST,
            "Request body must be a JSON object.",
            "invalid_request_error",
            "invalid_body",
        );
    }
    p.normalize(&mut body).await;
    let Ok(r) = p
        .client
        .post(format!("{}{}", p.base, uri.path()))
        .json(&body)
        .send()
        .await
    else {
        return unreachable();
    };
    let status = r.status();
    let headers = r.headers().clone();
    let mut response = if status.is_client_error() || status.is_server_error() {
        let Ok(bytes) = r.bytes().await else {
            return unreachable();
        };
        let v = serde_json::from_slice::<Value>(&bytes).unwrap_or_default();
        if v["error"].is_object() {
            (status, Json(v)).into_response()
        } else {
            let text = String::from_utf8_lossy(&bytes);
            let msg = v["detail"].as_str().unwrap_or(text.trim());
            let fallback = format!("Backend returned HTTP {}", status.as_u16());
            error(
                status,
                if msg.is_empty() { &fallback } else { msg },
                "backend_error",
                &status.as_u16().to_string(),
            )
        }
    } else {
        let mut out = Response::new(Body::from_stream(r.bytes_stream()));
        *out.status_mut() = status;
        let mime = headers
            .get("content-type")
            .cloned()
            .unwrap_or_else(|| "application/json".parse().unwrap());
        if mime
            .to_str()
            .unwrap_or("")
            .to_ascii_lowercase()
            .contains("text/event-stream")
        {
            out.headers_mut()
                .insert("cache-control", "no-cache".parse().unwrap());
        }
        out.headers_mut().insert("content-type", mime);
        out
    };
    for name in ["retry-after", "x-request-id"] {
        if let Some(h) = headers.get(name) {
            response.headers_mut().insert(name, h.clone());
        }
    }
    response
}

fn positive(v: &Value) -> Option<u64> {
    v.as_u64()
        .or_else(|| v.as_str()?.parse().ok())
        .filter(|n| *n > 0)
}
fn merge(target: &mut Value, fields: Value) {
    if !target.is_object() {
        *target = json!({})
    }
    target
        .as_object_mut()
        .unwrap()
        .extend(fields.as_object().unwrap().clone());
}
impl Proxy {
    fn profile(&self, id: &Value, first: bool) -> (Value, Value, Value) {
        let models = self.models.as_object();
        let selected = models.and_then(|map| {
            map.iter()
                .find(|(name, m)| {
                    id.is_string()
                        && (id == *name
                            || ["alias", "path", "splash_model"]
                                .iter()
                                .any(|k| m[*k] == *id))
                })
                .or_else(|| map.get_key_value(self.server["active_model"].as_str()?))
                .or_else(|| if first { map.iter().next() } else { None })
        });
        let Some((name, m)) = selected else {
            return (
                Value::Null,
                Value::Null,
                json!({"context":0,"max_output_tokens":0,"reasoning":false,"vision":false,"reasoning_effort":null,"reasoning_budget":null}),
            );
        };
        let field = |key: &str, default: Value| {
            [&m[key], &self.server["defaults"][key]]
                .into_iter()
                .find(|v| !v.is_null())
                .cloned()
                .unwrap_or(default)
        };
        (
            json!(name),
            m.clone(),
            json!({
                "context": self.context.map(Value::from).unwrap_or_else(||field("ctx_size",json!(32768))),
                "max_output_tokens": field("output_tokens",json!(8192)),
                "reasoning": field("reasoning",json!(false)),
                "reasoning_effort": field("reasoning_effort",json!("default")),
                "reasoning_budget": field("reasoning_budget",json!(-1)),
                "vision": m["vision"]==true||m["mmproj"].as_str().is_some_and(|s|!s.is_empty())
            }),
        )
    }
}
fn alias(props: &Value) -> Value {
    [&props["model_alias"], &props["model"]]
        .into_iter()
        .find(|s| s.as_str().is_some_and(|s| !s.is_empty()))
        .cloned()
        .unwrap_or_default()
}
async fn runtime(State(p): State<Shared>) -> Response {
    if let Some(props) = p.get("/props").await.filter(Value::is_object) {
        let mut id = alias(&props);
        if id.is_null() {
            if let Some(v) = p.get("/v1/models").await {
                if entries(&v).count() == 1 {
                    id = canonical(&v).unwrap()["id"].clone()
                }
            }
            if id.is_null() {
                id = json!(props["model_path"]
                    .as_str()
                    .and_then(|s| Path::new(s).file_stem()?.to_str())
                    .unwrap_or("unknown"))
            }
        }
        let (name, _, mut result) = p.profile(&id, false);
        if name.is_null() {
            result["max_output_tokens"] = p.server["defaults"]["output_tokens"].clone()
        }
        merge(
            &mut result,
            json!({
                "schema_version": 1,
                "status": "ok",
                "backend": "llama.cpp",
                "source": "/props",
                "identity_source": if p.gate.is_some() {"supervisor"} else {"protocol_hint"},
                "model": id,
                "model_name": name,
                "context": positive(&props["default_generation_settings"]["n_ctx"]).unwrap_or(0),
                "slots": positive(&props["total_slots"]).unwrap_or(0),
                "model_path": props["model_path"],
                "build_info": props["build_info"],
            }),
        );
        return Json(result).into_response();
    }
    let hint = local::setting(
        &fs::read_to_string("logs/server.env").unwrap_or_default(),
        "BACKEND",
    );
    let (backend, source) = match hint.as_deref() {
        Some("ollama") => ("ollama", "/api/ps"),
        Some("mirai") => ("mirai", "/v1/models"),
        Some("splash") => ("splash", "/v1/models"),
        _ => ("unknown", "/v1/models"),
    };
    let v = p.get(source).await.unwrap_or_default();
    // Only a unique catalog entry may declare an external runtime.
    if let Some([m]) = v["data"].as_array().map(Vec::as_slice) {
        let info = &m["llm_lan"];
        if info["schema_version"] == 1 && m["id"].is_string() {
            return Json(json!({
                "schema_version":1, "status":"ok", "source":source,
                "identity_source":"catalog_v1", "model":m["id"],
                "backend":info["engine"].as_str(), "build_info":info["build"].as_str(),
                "context":positive(&info["context"]), "slots":positive(&info["slots"]),
                "model_path":null
            }))
            .into_response();
        }
    }
    let item = if backend == "ollama" {
        v["models"]
            .as_array()
            .filter(|a| a.len() == 1)
            .map(|a| (&a[0], &a[0]["name"]))
    } else {
        canonical(&v).map(|m| (m, &m["id"]))
    };
    if let Some((m, id)) = item.filter(|(_, id)| id.is_string()) {
        let context = ["max_model_len", "context_length", "max_context_length"]
            .iter()
            .find_map(|k| positive(&m[*k]))
            .unwrap_or(0);
        if backend == "splash"
            && m["owned_by"] == "splash"
            && context > 0
            && v["data"].as_array().is_some_and(|items| items.len() == 1)
        {
            if let Some(status) = p.get("/status").await {
                let build = &status["identity"]["cache"]["build_id"];
                let slots = positive(&status["memory_plan"]["budget"]["concurrent_requests"]);
                if status["schema_version"] == 9
                    && status["ready"] == true
                    && status["maximum_context_tokens"] == context
                    && slots.is_some()
                    && build.as_str().is_some_and(|b| !b.trim().is_empty())
                {
                    return Json(json!({
                        "schema_version":1,"status":"ok","backend":backend,"source":"/status",
                        "identity_source":"splash_status_v9","model":id,"context":context,
                        "slots":slots,"build_info":build,"model_path":null
                    }))
                    .into_response();
                }
            }
        }
        if backend == "ollama" {
            if let Some(version) = p.get("/api/version").await {
                if let Some(build) = version["version"].as_str() {
                    return Json(json!({
                        "schema_version":1, "status":"ok","source":source,
                        "identity_source":"ollama_api","backend":backend,"model":id,
                        "build_info":build,"context":context,"slots":null,"model_path":null,
                        "digest":m["digest"].as_str()
                    }))
                    .into_response();
                }
            }
        }
        return Json(json!({
            "identity_source":"unverified",
            "schema_version": 1, "status": "ok", "backend": backend, "source": source,
            "model": id, "context": context, "slots": 1, "model_path": null,
            "build_info": (backend == "splash").then_some("Splash")
        }))
        .into_response();
    }
    (
        StatusCode::SERVICE_UNAVAILABLE,
        Json(json!({"detail":"Inference runtime properties unavailable"})),
    )
        .into_response()
}
async fn models_view(State(p): State<Shared>) -> Json<Value> {
    let props = p.get("/props").await.filter(Value::is_object);
    let mut list = if props.is_none() {
        p.get("/v1/models").await.unwrap_or_default()
    } else {
        Value::Null
    };
    let props = props.unwrap_or_default();
    let mut entry = canonical(&list).cloned().unwrap_or_default();
    let catalog = entry.is_object();
    let mut id = if catalog {
        entry["id"].clone()
    } else {
        alias(&props)
    };
    let (name, cfg, mut meta) = p.profile(&id, !catalog);
    if !catalog && name.is_null() {
        return Json(json!({"object":"list","data":[]}));
    }
    if id.is_null() {
        id = if cfg["alias"].is_string() {
            cfg["alias"].clone()
        } else {
            name.clone()
        }
    }
    let context = [
        &props["default_generation_settings"]["n_ctx"],
        &entry["context_length"],
        &entry["llm_lan"]["context"],
        &entry["max_context_length"],
        &entry["meta"]["context_length"],
        &meta["context"],
    ]
    .into_iter()
    .find_map(positive)
    .unwrap_or(0);
    merge(
        &mut meta,
        json!({"backend_model":id,"context":context,"context_length":context,"max_context_length":context}),
    );
    if catalog {
        merge(&mut entry, meta.clone())
    } else {
        list = json!({"object":"list"});
        entry = json!({});
        meta["description"] = json!(cfg["description"].as_str().unwrap_or(""));
        meta["tags"] = cfg["tags"]
            .as_array()
            .map(|a| json!(a))
            .unwrap_or(json!([]));
    }
    if !name.is_null() || entry["meta"]["name"].is_null() {
        meta["name"] = name
    }
    merge(&mut entry["meta"], meta.clone());
    let owner = entry["owned_by"].as_str().unwrap_or("local").to_owned();
    merge(
        &mut entry,
        json!({
            "id": p.public,
            "object": "model",
            "created": SystemTime::now().duration_since(SystemTime::UNIX_EPOCH).unwrap_or_default().as_secs(),
            "owned_by": owner,
            "backend_model": id,
            "context_length": context,
            "max_context_length": context,
            "max_output_tokens": meta["max_output_tokens"],
            "reasoning": meta["reasoning"],
            "vision": meta["vision"],
        }),
    );
    list["data"] = json!([entry]);
    Json(list)
}
