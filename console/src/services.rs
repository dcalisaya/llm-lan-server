//! One supervisor per checkout. Only the supervisor holds and stops its children.
use crate::local;
use serde::{Deserialize, Serialize};
use std::{
    env,
    fs::{self, File, OpenOptions},
    io::{self, BufRead, BufReader, Read, Write},
    net::TcpListener,
    os::unix::{
        fs::DirBuilderExt,
        net::{UnixListener, UnixStream},
        process::CommandExt,
    },
    path::Path,
    process::{Child, Command, Stdio},
    thread::sleep,
    time::{Duration, Instant},
};

const DIR: &str = "logs/.control";
const SOCKET: &str = "logs/.control/services.sock";
const STEP: Duration = Duration::from_millis(150);

#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct Plan {
    pub model: String,
    backend: u16,
    pub api: u16,
}

fn port(value: &str) -> io::Result<u16> {
    value
        .parse::<u16>()
        .ok()
        .filter(|n| *n != 0)
        .ok_or_else(|| io::Error::other("Puerto inválido"))
}
fn candidates() -> io::Result<Vec<String>> {
    Ok(local::inventory(Path::new("config/models.yaml"))?
        .into_iter()
        .filter(|m| m.runtime == "llama.cpp" && m.missing.is_empty())
        .map(|m| m.name)
        .collect())
}
impl Plan {
    fn new(model: Option<String>) -> io::Result<Self> {
        let names = candidates()?;
        let model = match model {
            Some(name) if names.contains(&name) => name,
            Some(_) => {
                return Err(io::Error::other(
                    "Modelo llama.cpp no disponible. Consulta llm-lan models.",
                ))
            }
            None if names.len() == 1 => names[0].clone(),
            _ => {
                return Err(io::Error::other(
                    "Indica un modelo disponible: llm-lan start <modelo>",
                ))
            }
        };
        let file = fs::read_to_string(".env").unwrap_or_default();
        let config: serde_yaml_ng::Value =
            serde_yaml_ng::from_reader(File::open("config/server.yaml")?)
                .map_err(|_| io::Error::other("Revisa config/server.yaml"))?;
        let resolve = |key: &str, field: &str, default: u16| {
            let raw = env::var(key)
                .ok()
                .or_else(|| local::setting(&file, key))
                .unwrap_or_else(|| {
                    config["server"][field]
                        .as_u64()
                        .unwrap_or(default as u64)
                        .to_string()
                });
            port(&raw)
        };
        Ok(Self {
            model,
            backend: resolve("LLAMA_PORT", "port", 8080)?,
            api: resolve("API_PORT", "api_port", 8082)?,
        })
    }
    fn check(&self) -> io::Result<()> {
        if self.backend == self.api {
            return Err(io::Error::other(
                "El motor y el proxy deben usar puertos distintos",
            ));
        }
        for p in [self.backend, self.api] {
            TcpListener::bind(("127.0.0.1", p)).map_err(|_| {
                io::Error::other(format!(
                    "Puerto {p} ocupado o no disponible. No se detuvo ningún servicio."
                ))
            })?;
        }
        Ok(())
    }
    fn launch(&self, mut command: Command, log: &str) -> io::Result<Owned> {
        let file = OpenOptions::new().append(true).create(true).open(log)?;
        let child = command
            .env("LLAMA_HOST", "127.0.0.1")
            .env("API_HOST", "127.0.0.1")
            .env("LLAMA_PORT", self.backend.to_string())
            .env("API_PORT", self.api.to_string())
            .env("MODEL_NAME", &self.model)
            .env("DRY_RUN", "false")
            .stdin(Stdio::null())
            .stdout(file.try_clone()?)
            .stderr(file)
            .spawn()?;
        Ok(Owned(child))
    }
}

struct Owned(Child);
impl Drop for Owned {
    fn drop(&mut self) {
        if let Ok(None) = self.0.try_wait() {
            // SAFETY: a live unreaped child retains its PID until wait completes.
            unsafe {
                libc::kill(self.0.id() as i32, libc::SIGTERM);
            }
            for _ in 0..40 {
                if let Ok(Some(_)) = self.0.try_wait() {
                    return;
                }
                sleep(Duration::from_millis(100));
            }
            let _ = self.0.kill();
            let _ = self.0.wait();
        }
    }
}

struct Control(UnixListener);
impl Drop for Control {
    fn drop(&mut self) {
        let _ = fs::remove_file(SOCKET);
    }
}
fn supervise(plan: Plan) -> io::Result<()> {
    let lock = File::create("logs/.control/lock")?;
    lock.try_lock()
        .map_err(|_| io::Error::other("Ya hay una sesión administrada en este directorio"))?;
    plan.check()?;
    if Path::new(SOCKET).exists() {
        fs::remove_file(SOCKET)?;
    }
    let control = Control(UnixListener::bind(SOCKET)?);
    control.0.set_nonblocking(true)?;
    let mut engine = Command::new("bash");
    engine.arg("scripts/start-server.sh");
    let mut backend = plan.launch(engine, "logs/server.log")?;
    let mut proxy = Command::new(env::current_exe()?);
    proxy.arg("proxy");
    let mut api = plan.launch(proxy, "logs/api.log")?;
    let deadline = Instant::now() + Duration::from_secs(120);
    let mut ready = false;
    loop {
        if backend.0.try_wait()?.is_some() || api.0.try_wait()?.is_some() {
            return Err(io::Error::other(
                "El servicio terminó. Revisa logs/server.log y logs/api.log.",
            ));
        }
        match control.0.accept() {
            Ok((mut stream, _)) => {
                stream.set_read_timeout(Some(Duration::from_millis(500)))?;
                let mut request = [0];
                if stream.read_exact(&mut request).is_ok() {
                    match request[0] {
                        b'?' => {
                            let _ = serde_json::to_writer(&stream, &plan);
                        }
                        b'X' => {
                            drop(api);
                            drop(backend);
                            drop(control);
                            drop(lock);
                            stream.write_all(b"ok")?;
                            return Ok(());
                        }
                        _ => (),
                    }
                }
            }
            Err(e) if e.kind() == io::ErrorKind::WouldBlock => (),
            Err(e) => return Err(e),
        }
        if !ready {
            if Instant::now() > deadline {
                return Err(io::Error::other("Tiempo de inicio agotado"));
            }
            if local::health(([127, 0, 0, 1], plan.api).into()).as_deref() == Some("up") {
                writeln!(io::stdout(), "OK")?;
                ready = true;
            }
        }
        sleep(STEP)
    }
}

fn connection() -> io::Result<UnixStream> {
    let stream = UnixStream::connect(SOCKET)?;
    stream.set_read_timeout(Some(Duration::from_secs(2)))?;
    Ok(stream)
}
pub fn current() -> Option<Plan> {
    let mut s = connection().ok()?;
    s.write_all(b"?").ok()?;
    serde_json::from_reader(s.take(8192)).ok()
}
fn stop() -> io::Result<()> {
    let mut s = connection().map_err(|_| {
        io::Error::other("No hay una sesión Rust controlable. No se detuvo ningún proceso.")
    })?;
    s.set_read_timeout(Some(Duration::from_secs(15)))?;
    s.write_all(b"X")?;
    let mut response = [0; 2];
    s.read_exact(&mut response)?;
    if &response != b"ok" {
        return Err(io::Error::other("Parada no confirmada"));
    }
    println!("Motor y proxy detenidos.");
    Ok(())
}
fn start(plan: Plan) -> io::Result<()> {
    plan.check()?;
    fs::DirBuilder::new()
        .recursive(true)
        .mode(0o700)
        .create(DIR)?;
    println!("Iniciando {} en loopback…", plan.model);
    let mut child = Command::new(env::current_exe()?)
        .arg("__serve")
        .arg(serde_json::to_string(&plan)?)
        .process_group(0)
        .stdin(Stdio::null())
        .stdout(Stdio::piped())
        .stderr(
            OpenOptions::new()
                .create(true)
                .append(true)
                .open("logs/supervisor.log")?,
        )
        .spawn()?;
    let mut line = String::new();
    BufReader::new(child.stdout.take().unwrap()).read_line(&mut line)?;
    if line.trim() != "OK" {
        let _ = child.wait();
        return Err(io::Error::other(
            "Inicio fallido. Revisa logs/supervisor.log, logs/server.log y logs/api.log.",
        ));
    }
    println!("Proxy conectado · http://127.0.0.1:{}/v1", plan.api);
    Ok(())
}

pub fn execute(action: &str, args: &[String]) -> io::Result<()> {
    match (action, args) {
        ("__serve", [raw]) => supervise(serde_json::from_str(raw)?),
        ("start", []) | ("start", [_]) => start(Plan::new(args.first().cloned())?),
        ("stop", []) => stop(),
        ("restart", []) => {
            let plan =
                current().ok_or_else(|| io::Error::other("No hay sesión Rust que reiniciar"))?;
            if !candidates()?.contains(&plan.model) {
                return Err(io::Error::other(
                    "Modelo no disponible. Se conserva la sesión.",
                ));
            }
            stop()?;
            start(plan)
        }
        ("status", []) | ("status", [_]) if args.is_empty() || args[0] == "--json" => {
            let view = local::snapshot();
            let managed = current();
            if !args.is_empty() {
                println!(
                    "{}",
                    serde_json::json!({"schema_version":1,"services":view,"managed":managed})
                );
            } else {
                println!(
                    "{} · proxy {} · motor {}",
                    view.endpoint, view.proxy, view.backend
                );
                if let Some(p) = managed {
                    println!("Sesión Rust · {}", p.model)
                } else {
                    println!("Sin sesión administrada por Rust.")
                }
            }
            Ok(())
        }
        ("engines", []) | ("engines", [_]) if args.is_empty() || args[0] == "--json" => {
            let engines = local::snapshot().engines;
            if !args.is_empty() {
                println!("{}", serde_json::json!({"schema_version":1,"cuda":engines}))
            } else {
                println!(
                    "llama.cpp · versiones CUDA locales: {}",
                    if engines.is_empty() {
                        "ninguna".into()
                    } else {
                        engines.join(", ")
                    }
                )
            }
            Ok(())
        }
        _ => Err(io::Error::other(
            "Uso: llm-lan start [modelo] | stop | restart | status | engines",
        )),
    }
}

pub fn guided() -> io::Result<()> {
    let names = candidates()?;
    if names.is_empty() {
        return Err(io::Error::other(
            "Sin modelos llama.cpp disponibles. Para otros motores usa Inicio avanzado.",
        ));
    }
    for (i, name) in names.iter().enumerate() {
        println!("{}. {name}", i + 1)
    }
    println!("Elige un modelo [Enter: 1, 0: volver]");
    let mut line = String::new();
    if io::stdin().read_line(&mut line)? == 0 || line.trim() == "0" {
        return Ok(());
    }
    let index: usize = if line.trim().is_empty() {
        1
    } else {
        line.trim().parse().unwrap_or(0)
    };
    let name = names
        .get(index.wrapping_sub(1))
        .ok_or_else(|| io::Error::other("Selección inválida"))?;
    start(Plan::new(Some(name.clone()))?)
}
