//! Read-only inventory. No shell evaluation, downloads, or model loading.
use serde::{Deserialize, Serialize};
use std::{
    collections::BTreeMap,
    env, fs,
    io::{self, Read, Write},
    net::{SocketAddr, TcpStream},
    path::Path,
    process::Command,
    time::Duration,
};

#[derive(Deserialize, Default)]
struct Registry {
    models: BTreeMap<String, Entry>,
}
#[derive(Deserialize, Default)]
#[serde(default)]
struct Entry {
    runtime: Option<String>,
    path: Option<String>,
    mmproj: Option<String>,
    draft_model: Option<String>,
    ple_file: Option<String>,
    mirai_model: Option<String>,
    llama_cpp: Option<bool>,
}
#[derive(Serialize)]
pub struct Model {
    pub name: String,
    pub runtime: String,
    #[serde(skip)]
    pub(crate) format: Option<String>,
    pub(crate) bytes: Option<u64>,
    pub missing: Vec<String>,
}

fn size(path: &str) -> Option<u64> {
    let meta = fs::metadata(path).ok()?;
    (meta.is_file() && meta.len() > 0 && fs::File::open(path).is_ok()).then_some(meta.len())
}
pub fn inventory(path: &Path) -> io::Result<Vec<Model>> {
    let registry: Registry = serde_yaml_ng::from_reader(fs::File::open(path)?).map_err(|_| {
        io::Error::new(
            io::ErrorKind::InvalidData,
            "Registro YAML inválido. Revisa config/models.yaml.",
        )
    })?;
    let mut models = Vec::new();
    for (name, cfg) in registry.models {
        let runtime = cfg.runtime.as_deref().unwrap_or("llama.cpp");
        if runtime == "remote" || (runtime == "llama.cpp" && cfg.llama_cpp == Some(false)) {
            continue;
        }
        let mut missing = vec![];
        let mut bytes = cfg.path.as_deref().and_then(size);
        if runtime == "mirai" {
            if let Some(dir) = cfg.mirai_model.as_deref() {
                for file in ["config.json", "model.safetensors", "encoding.json"] {
                    let n = Path::new(dir).join(file).to_str().and_then(size);
                    if n.is_none() {
                        missing.push(file.into());
                    }
                    if file == "model.safetensors" {
                        bytes = n
                    }
                }
            } else {
                missing.push("mirai_model".into())
            }
        } else {
            if bytes.is_none() {
                missing.push("path".into())
            }
            for (field, value) in [
                ("mmproj", cfg.mmproj),
                ("draft_model", cfg.draft_model),
                ("ple_file", cfg.ple_file),
            ] {
                if value
                    .as_deref()
                    .is_some_and(|p| !p.is_empty() && size(p).is_none())
                {
                    missing.push(field.into())
                }
            }
        }
        models.push(Model {
            name,
            runtime: runtime.into(),
            format: if runtime == "mirai" {
                Some("safetensors".into())
            } else {
                cfg.path
                    .as_deref()
                    .and_then(|v| Path::new(v).extension()?.to_str())
                    .map(str::to_ascii_lowercase)
            },
            bytes,
            missing,
        });
    }
    Ok(models)
}

/// Shared env-file contract (ADR-005 D2): skip blanks, comments,
/// lines without `=` and non-identifier keys; trim key and value;
/// remove exactly one matching pair of quotes; last occurrence wins.
/// Exercised against tests/fixtures/env_conformance.json alongside
/// the Shell and Python implementations. Precedence over a non-empty
/// external environment is applied by callers, not here.
pub(crate) fn parse_env(text: &str) -> Vec<(String, String)> {
    let mut entries: Vec<(String, String)> = Vec::new();
    for raw in text.lines() {
        let line = raw.trim();
        if line.is_empty() || line.starts_with('#') {
            continue;
        }
        let Some((key, value)) = line.split_once('=') else {
            continue;
        };
        let key = key.trim();
        let valid = !key.is_empty()
            && key
                .chars()
                .next()
                .is_some_and(|c| c.is_ascii_alphabetic() || c == '_')
            && key.chars().all(|c| c.is_ascii_alphanumeric() || c == '_');
        if !valid {
            continue;
        }
        let value = value.trim();
        let value = if value.len() >= 2
            && value.starts_with(['\'', '"'])
            && value.ends_with(value.chars().next().unwrap())
        {
            &value[1..value.len() - 1]
        } else {
            value
        };
        if let Some(entry) = entries.iter_mut().find(|(k, _)| *k == key) {
            entry.1 = value.to_string();
        } else {
            entries.push((key.to_string(), value.to_string()));
        }
    }
    entries
}

pub fn setting(text: &str, key: &str) -> Option<String> {
    parse_env(text)
        .into_iter()
        .find(|(k, _)| k == key)
        .map(|(_, v)| v)
}
fn proxy() -> (String, Option<String>) {
    let file = fs::read_to_string(".env").unwrap_or_default();
    let get = |key: &str| {
        env::var(key)
            .ok()
            .filter(|s| !s.is_empty())
            .or_else(|| setting(&file, key))
    };
    let host = get("API_HOST").unwrap_or_else(|| "127.0.0.1".into());
    let port = get("API_PORT").unwrap_or_else(|| {
        fs::read_to_string("config/server.yaml")
            .ok()
            .and_then(|s| serde_yaml_ng::from_str::<serde_yaml_ng::Value>(&s).ok())
            .and_then(|v| v["server"]["api_port"].as_u64())
            .unwrap_or(8082)
            .to_string()
    });
    let host = if host == "::1" {
        "[::1]".to_string()
    } else {
        host
    };
    let endpoint = format!("http://{host}:{port}/v1");
    let addr = if host == "localhost" {
        "127.0.0.1"
    } else {
        host.as_str()
    };
    (
        endpoint,
        format!("{addr}:{port}").parse().ok().and_then(health),
    )
}
pub fn health(addr: SocketAddr) -> Option<String> {
    Some(probe(addr)?["backend"].as_str()?.into())
}
pub fn backend_ready(port: u16) -> bool {
    probe(([127, 0, 0, 1], port).into()).is_some_and(|v| v["status"] == "ok")
}
fn probe(addr: SocketAddr) -> Option<serde_json::Value> {
    if !addr.ip().is_loopback() {
        return None;
    }
    let timeout = Duration::from_millis(600);
    let mut stream = TcpStream::connect_timeout(&addr, timeout).ok()?;
    stream.set_read_timeout(Some(timeout)).ok()?;
    stream.set_write_timeout(Some(timeout)).ok()?;
    write!(
        stream,
        "GET /health HTTP/1.0\r\nHost: {addr}\r\nConnection: close\r\n\r\n"
    )
    .ok()?;
    let mut response = String::new();
    stream.take(16384).read_to_string(&mut response).ok()?;
    let (headers, body) = response.split_once("\r\n\r\n")?;
    if headers.split_whitespace().nth(1) != Some("200") {
        return None;
    }
    let data: serde_json::Value = serde_json::from_str(body).ok()?;
    Some(data)
}
pub fn cuda_versions() -> Vec<String> {
    [("v1.2.0", "b13368"), ("v1.3.0", "b13865")]
        .into_iter()
        .filter(|(_, b)| Path::new(&format!(".engines/{b}-cuda12.8/llama-server")).is_file())
        .map(|(v, b)| format!("{v} ({b})"))
        .collect()
}
pub fn snapshot() -> super::Snapshot {
    let managed = crate::services::current();
    let (endpoint, status) = if let Some(p) = &managed {
        (
            format!("http://{}/v1", p.endpoint()),
            if p.proxy {
                Some(if p.ready { "up" } else { "down" }.into())
            } else {
                None
            },
        )
    } else {
        proxy()
    };
    let backend = match status.as_deref() {
        Some("up") => "conectado",
        Some("down") => "sin conexión",
        _ => "sin verificar",
    };
    let model = if let Some(p) = managed {
        p.model
    } else if status.as_deref() == Some("up") {
        fs::read_to_string("logs/server.env")
            .ok()
            .and_then(|s| setting(&s, "MODEL_NAME"))
    } else {
        None
    };
    let models = inventory(Path::new("config/models.yaml"))
        .ok()
        .map(|entries| {
            entries
                .into_iter()
                .filter(|m| m.missing.is_empty())
                .map(|m| format!("{} · {}", m.name, m.runtime))
                .collect()
        });
    let engines = cuda_versions();
    super::Snapshot {
        schema_version: 1,
        endpoint,
        proxy: if status.is_some() {
            "responde"
        } else {
            "sin verificar"
        }
        .into(),
        backend: backend.into(),
        model,
        models: models.unwrap_or_default(),
        engines,
    }
}
fn output(program: &str, args: &[&str]) -> Option<String> {
    let result = Command::new(program).args(args).output().ok()?;
    result
        .status
        .success()
        .then(|| String::from_utf8_lossy(&result.stdout).trim().to_string())
}
fn gib(n: Option<f64>) -> String {
    n.map(|v| format!("{v:.2} GiB"))
        .unwrap_or_else(|| "desconocida".into())
}
pub fn models(json: bool) -> io::Result<()> {
    let entries = inventory(Path::new("config/models.yaml")).map_err(|e| {
        if e.kind() == io::ErrorKind::NotFound {
            io::Error::new(
                e.kind(),
                "Falta config/models.yaml. Ejecuta make setup-local.",
            )
        } else {
            e
        }
    })?;
    if json {
        println!(
            "{}",
            serde_json::json!({"schema_version":1,"models":entries})
        );
        return Ok(());
    }
    for m in entries {
        let state = if m.missing.is_empty() {
            gib(m.bytes.map(|b| b as f64 / 1073741824.0))
        } else {
            format!("faltan archivos · {}", m.missing.join(", "))
        };
        println!("{} · {} · {state}", m.name, m.runtime);
    }
    Ok(())
}
pub fn system_memory() -> (Option<String>, Option<String>, Option<f64>) {
    match env::consts::OS {
        "linux" => {
            let cpu = fs::read_to_string("/proc/cpuinfo").ok().and_then(|s| {
                s.lines()
                    .filter_map(|l| l.split_once(':'))
                    .find(|(k, _)| k.trim() == "model name")
                    .map(|(_, v)| v.trim().to_owned())
            });
            let ram = fs::read_to_string("/proc/meminfo")
                .ok()
                .and_then(|s| {
                    s.lines()
                        .find(|l| l.starts_with("MemAvailable:"))?
                        .split_whitespace()
                        .nth(1)?
                        .parse::<f64>()
                        .ok()
                })
                .map(|v| v / 1048576.);
            (
                fs::read_to_string("/etc/os-release")
                    .ok()
                    .and_then(|s| setting(&s, "PRETTY_NAME")),
                cpu,
                ram,
            )
        }
        "macos" => (
            output("sw_vers", &["-productVersion"]),
            output("sysctl", &["-n", "machdep.cpu.brand_string"]),
            output("vm_stat", &[]).and_then(|s| mac_available(&s)),
        ),
        _ => (None, None, None),
    }
}
pub fn doctor(json: bool) {
    let hw = llm_lan_server_recommend::detect();
    let (os, cpu, available) = system_memory();
    let gpu = if cfg!(target_os = "linux") {
        output(
            "nvidia-smi",
            &[
                "--query-gpu=name,memory.free,memory.total,driver_version",
                "--format=csv,noheader",
            ],
        )
    } else {
        None
    };
    let view = snapshot();
    if json {
        println!(
            "{}",
            serde_json::json!({"schema_version":1,"hardware":hw,"os_version":os,"cpu":cpu,"available_gib":available,"nvidia":gpu,"services":view})
        );
        return;
    }
    println!(
        "{} · {} · {}",
        hw.platform,
        hw.architecture,
        os.as_deref().unwrap_or("versión desconocida")
    );
    println!("CPU · {}", cpu.as_deref().unwrap_or("desconocida"));
    println!(
        "RAM · {} disponible de {}",
        gib(available),
        gib(hw.memory_gib)
    );
    if let Some(info) = gpu {
        println!("NVIDIA · VRAM libre, total y controlador\n{info}")
    }
    println!(
        "{} · proxy {} · motor {}",
        view.endpoint, view.proxy, view.backend
    );
    println!("La detección de hardware no verifica la inferencia.");
}
fn mac_available(s: &str) -> Option<f64> {
    let page = s
        .split_once("page size of ")?
        .1
        .split_whitespace()
        .next()?
        .parse::<f64>()
        .ok()?;
    let pages = |key: &str| {
        s.lines()
            .find_map(|l| l.strip_prefix(key))?
            .trim()
            .trim_end_matches('.')
            .parse::<f64>()
            .ok()
    };
    Some((pages("Pages free:")? + pages("Pages inactive:")?) * page / 1073741824.)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn parse_env_matches_shared_conformance_fixture() {
        let fixture: serde_json::Value =
            serde_json::from_str(include_str!("../../../tests/fixtures/env_conformance.json"))
                .expect("valid fixture");
        for case in fixture["cases"].as_array().expect("cases") {
            let name = case["name"].as_str().unwrap();
            let parsed = parse_env(case["input"].as_str().unwrap());
            let mut expected: Vec<(String, String)> = case["expected"]
                .as_object()
                .unwrap()
                .iter()
                .map(|(k, v)| (k.clone(), v.as_str().unwrap().to_string()))
                .collect();
            let mut actual = parsed.clone();
            expected.sort();
            actual.sort();
            assert_eq!(actual, expected, "case {name}");
        }
    }

    #[test]
    fn mac_memory_uses_page_size() {
        assert_eq!(
            mac_available("page size of 16384 bytes\nPages free: 32768.\nPages inactive: 32768."),
            Some(1.0)
        );
        assert_eq!(mac_available("Pages free: 0."), None);
    }

    #[test]
    fn never_probe_external_address() {
        assert_eq!(health("192.0.2.1:8082".parse().unwrap()), None);
    }

    #[test]
    fn degraded_is_distinct_from_unavailable() {
        let socket = std::net::TcpListener::bind("127.0.0.1:0").unwrap();
        let addr = socket.local_addr().unwrap();
        let server = std::thread::spawn(move || {
            let (mut client, _) = socket.accept().unwrap();
            let mut request = [0u8; 512];
            let mut n = 0;
            while !request[..n].ends_with(b"\r\n\r\n") {
                let count = client.read(&mut request[n..]).unwrap();
                assert!(count > 0);
                n += count;
            }
            assert!(request[..n].starts_with(b"GET /health "));
            client
                .write_all(b"HTTP/1.0 200 OK\r\n\r\n{\"backend\":\"down\"}")
                .unwrap();
        });
        assert_eq!(health(addr).as_deref(), Some("down"));
        server.join().unwrap();
    }

    #[test]
    fn missing_auxiliary_files_and_empty_weights() {
        let dir = env::temp_dir().join(format!("llm-lan-inventory-{}", std::process::id()));
        fs::create_dir(&dir).unwrap();
        let registry = dir.join("models.yaml");
        let empty = dir.join("empty");
        fs::write(&empty, []).unwrap();
        fs::write(
            &registry,
            format!(
                "models:\n  a:\n    path: '{}'\n    mmproj: '{}'\n  b:\n    runtime: remote\n",
                empty.display(),
                empty.display()
            ),
        )
        .unwrap();
        let entries = inventory(&registry).unwrap();
        assert_eq!(entries.len(), 1);
        assert_eq!(entries[0].missing, ["path", "mmproj"]);
        fs::write(&empty, [1, 2]).unwrap();
        assert_eq!(inventory(&registry).unwrap()[0].bytes, Some(2));
        fs::write(&registry, "not: [valid").unwrap();
        assert!(inventory(&registry).is_err());
        fs::remove_file(registry).unwrap();
        fs::remove_file(empty).unwrap();
        fs::remove_dir(dir).unwrap();
    }
}
