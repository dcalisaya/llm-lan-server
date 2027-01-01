//! Passive binary inventory and optional, bounded loopback observation.
use crate::{local, services::Plan};
use serde_json::{json, Value};
use std::{env, fs, io, net::TcpStream, os::unix::fs::PermissionsExt, path::Path, time::Duration};

const NAMES: &[&str] = &[
    "llama-server",
    "llama-omni-server",
    "ollama",
    "splash",
    "mirai",
    "strata",
    "tensorfold",
    "basalt",
    "vllm",
];
const USAGE: &str = "llm-lan engines [--candidate BIN] [--probe PORT] [--json] [--node NAME]";

fn executable(path: &Path) -> bool {
    path.metadata()
        .is_ok_and(|m| m.is_file() && m.permissions().mode() & 0o111 != 0)
}

fn inventory(root: &Path, paths: &[std::path::PathBuf], names: &[&str]) -> Vec<Value> {
    let mut found = vec![];
    for name in names {
        let present = paths.iter().any(|dir| executable(&dir.join(name)));
        found.push(json!({"binary":name,"source":"PATH","state":if present {"detected"} else {"not_found"},"version":null}));
    }
    for dir in fs::read_dir(root).into_iter().flatten().flatten() {
        if executable(&dir.path().join("llama-server")) {
            found.push(json!({"binary":"llama-server","source":".engines","directory":dir.file_name().to_string_lossy(),"state":"detected","version":null}));
        }
    }
    found.sort_by_key(|item| item["directory"].as_str().unwrap_or("").to_owned());
    found
}

async fn props(port: u16) -> Option<Value> {
    let client = reqwest::Client::builder()
        .no_proxy()
        .redirect(reqwest::redirect::Policy::none())
        .timeout(Duration::from_millis(800))
        .build()
        .ok()?;
    let mut response = client
        .get(format!("http://127.0.0.1:{port}/props"))
        .send()
        .await
        .ok()?;
    if response.status() != 200 {
        return None;
    }
    let mut bytes = Vec::new();
    while let Some(chunk) = response.chunk().await.ok()? {
        if bytes.len() + chunk.len() > 131072 {
            return None;
        }
        bytes.extend_from_slice(&chunk);
    }
    serde_json::from_slice(&bytes).ok()
}

fn observation(port: u16, managed: Option<&Plan>) -> io::Result<Value> {
    if let Some(p) = managed.filter(|p| p.backend == port && p.engine_pid.is_some()) {
        return Ok(
            json!({"port":port,"source":"supervisor","scope":"managed","engine":"llama.cpp","model":p.model,"version":null,"state":if p.ready {"ready"} else {"starting"}}),
        );
    }
    let addr = ([127, 0, 0, 1], port).into();
    if TcpStream::connect_timeout(&addr, Duration::from_millis(300)).is_err() {
        return Ok(
            json!({"port":port,"source":"tcp","scope":"unknown","state":"unreachable","engine":null,"version":null}),
        );
    }
    let rt = tokio::runtime::Builder::new_current_thread()
        .enable_all()
        .build()?;
    let data = rt.block_on(props(port)).unwrap_or_default();
    let build = data["build_info"].as_str().filter(|s| {
        !s.is_empty() && s.len() <= 128 && s.bytes().all(|b| b.is_ascii_graphic() || b == b' ')
    });
    let compatible = build.is_some()
        && data["default_generation_settings"]["n_ctx"]
            .as_u64()
            .is_some_and(|n| n > 0);
    Ok(
        json!({"port":port,"source":if compatible {"GET /props"} else {"tcp"},"scope":"external","state":"listening","engine":null,"version":null,"protocol_hint":compatible.then_some("llama.cpp"),"reported_build":if compatible {build} else {None}}),
    )
}

pub(crate) fn binaries(names: &[&str]) -> Vec<Value> {
    let paths = env::var_os("PATH")
        .map(|s| env::split_paths(&s).collect::<Vec<_>>())
        .unwrap_or_default();
    let mut binaries = inventory(Path::new(".engines"), &paths, names);
    let file = fs::read_to_string(".env").unwrap_or_default();
    if let Some(path) = env::var("LLAMA_CPP_PATH")
        .ok()
        .or_else(|| local::setting(&file, "LLAMA_CPP_PATH"))
        .filter(|v| !v.is_empty())
    {
        binaries.push(json!({
            "source":"LLAMA_CPP_PATH", "binary":"llama-server", "version":null,
            "state": if executable(Path::new(&path)) {"detected"} else {"not_found"}
        }));
    }
    binaries
}

pub fn run(args: &[String], node: Option<String>, plan: Option<Plan>) -> io::Result<()> {
    let mut names = NAMES.to_vec();
    let mut port = None;
    let mut machine = false;
    let mut it = args.iter();
    let invalid = || io::Error::new(io::ErrorKind::InvalidInput, USAGE);
    while let Some(flag) = it.next() {
        match flag.as_str() {
            "--json" => machine = true,
            "--probe" if port.is_none() => {
                port = Some(
                    it.next()
                        .and_then(|s| s.parse::<u16>().ok())
                        .filter(|n| *n > 0)
                        .ok_or_else(invalid)?,
                )
            }
            "--candidate" => {
                let name = it.next().ok_or_else(invalid)?.as_str();
                if matches!(name, "" | "." | "..")
                    || name.len() > 100
                    || !name
                        .bytes()
                        .all(|b| b.is_ascii_alphanumeric() || b"_-.".contains(&b))
                {
                    return Err(invalid());
                }
                if !names.contains(&name) {
                    names.push(name);
                }
            }
            _ => return Err(invalid()),
        }
    }
    let binaries = binaries(&names);
    let mut services = vec![];
    let managed = plan.as_ref().filter(|p| p.engine_pid.is_some());
    if let Some(p) = managed {
        services.push(observation(p.backend, managed)?);
    }
    if let Some(n) = port.filter(|n| Some(*n) != managed.map(|p| p.backend)) {
        services.push(observation(n, managed)?);
    }
    let cuda = local::cuda_versions();
    if machine {
        println!(
            "{}",
            json!({"schema_version":2,"node":node,"cuda":cuda,"binaries":binaries,"services":services})
        );
    } else {
        if !cuda.is_empty() {
            println!("CUDA · {}", cuda.join(", "));
        }
        for b in binaries.iter().filter(|b| {
            b["state"] == "not_found" && !NAMES.contains(&b["binary"].as_str().unwrap_or(""))
        }) {
            println!("{} · sin detectar en PATH", b["binary"].as_str().unwrap());
        }
        for b in binaries.iter().filter(|b| b["state"] == "detected") {
            println!(
                "{} · {} {}",
                b["binary"].as_str().unwrap(),
                b["source"].as_str().unwrap(),
                b["directory"].as_str().unwrap_or("").escape_default()
            );
        }
        if services.is_empty() {
            println!("Sin motor supervisado. Usa --probe PUERTO para consultar un servicio local.");
        }
        for s in services {
            println!(
                "{} · {} · {} · {}",
                s["port"],
                s["scope"].as_str().unwrap(),
                s["state"].as_str().unwrap(),
                s["engine"]
                    .as_str()
                    .unwrap_or(if s["protocol_hint"].is_string() {
                        "compatible con llama.cpp sin verificar"
                    } else {
                        "sin identificar"
                    })
            );
        }
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::{
        io::{Read, Write},
        net::TcpListener,
    };

    #[test]
    fn supervised_engine_uses_session_evidence() {
        let plan = Plan {
            model: Some("test".into()),
            node: None,
            proxy: false,
            ready: true,
            engine_pid: Some(7),
            host: "127.0.0.1".parse().unwrap(),
            backend: 8080,
            api: 8082,
        };
        let item = observation(plan.backend, Some(&plan)).unwrap();
        assert_eq!(item["scope"], "managed");
        assert_eq!(item["engine"], "llama.cpp");
        assert_eq!(item["model"], "test");
    }

    fn external(body: Value) -> Value {
        let listener = TcpListener::bind(("127.0.0.1", 0)).unwrap();
        let port = listener.local_addr().unwrap().port();
        let worker = std::thread::spawn(move || {
            drop(listener.accept().unwrap());
            let (mut stream, _) = listener.accept().unwrap();
            let mut buf = [0; 1024];
            let n = stream.read(&mut buf).unwrap();
            assert!(buf[..n].starts_with(b"GET /props "));
            write!(stream, "HTTP/1.1 200 OK\r\nConnection: close\r\n\r\n{body}").unwrap();
        });
        let item = observation(port, None).unwrap();
        worker.join().unwrap();
        item
    }
    #[test]
    fn compatible_protocol_is_not_identity() {
        let item =
            external(json!({"build_info":"b123","default_generation_settings":{"n_ctx":4096}}));
        assert_eq!(item["scope"], "external");
        assert_eq!(item["protocol_hint"], "llama.cpp");
        assert_eq!(item["reported_build"], "b123");
        assert!(item["engine"].is_null());
    }
    #[test]
    fn unknown_listener_does_not_inherit_defaults() {
        let item = external(json!({"status":"ok","model":"private"}));
        assert_eq!(item["state"], "listening");
        assert!(item["engine"].is_null() && item["protocol_hint"].is_null());
        assert!(!item.to_string().contains("private"));
    }
    #[test]
    fn arbitrary_candidate_and_missing_binary() {
        let exe = env::current_exe().unwrap();
        let name = exe.file_name().unwrap().to_str().unwrap();
        let items = inventory(
            &exe,
            &[exe.parent().unwrap().into()],
            &[name, "absent-engine"],
        );
        assert_eq!(items[0]["state"], "detected");
        assert_eq!(items[1]["state"], "not_found");
        assert!(items[0]["version"].is_null());
    }
    #[test]
    fn reject_nonlocal_targets_and_paths() {
        for args in [
            ["--probe", "0"],
            ["--probe", "example.org:80"],
            ["--candidate", "../x"],
        ] {
            assert!(run(&args.map(String::from), None, None).is_err());
        }
    }
}
