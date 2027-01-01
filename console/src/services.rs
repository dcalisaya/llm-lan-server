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
    pub model: Option<String>,
    pub node: Option<String>,
    pub proxy: bool,
    pub ready: bool,
    #[serde(default)]
    pub engine_pid: Option<u32>,
    pub host: std::net::IpAddr,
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
pub fn node() -> io::Result<Option<String>> {
    let file = match fs::read_to_string(".env") {
        Ok(v) => v,
        Err(e) if e.kind() == io::ErrorKind::NotFound => String::new(),
        Err(e) => return Err(e),
    };
    let value = local::setting(&file, "LLM_LAN_NODE").filter(|s| !s.is_empty());
    if value.as_ref().is_some_and(|s| {
        s.len() > 63
            || !s.starts_with("llm-lan-")
            || s.ends_with('-')
            || !s
                .bytes()
                .all(|b| b.is_ascii_lowercase() || b.is_ascii_digit() || b == b'-')
    }) {
        return Err(io::Error::other(
            "LLM_LAN_NODE debe usar llm-lan- seguido de letras minúsculas, números o guiones",
        ));
    }
    Ok(value)
}
fn select(model: Option<String>) -> io::Result<String> {
    let names = candidates()?;
    match model {
        Some(name) if names.contains(&name) => Ok(name),
        None if names.len() == 1 => Ok(names[0].clone()),
        _ => Err(io::Error::other(
            "Indica un modelo llama.cpp disponible. Consulta llm-lan models.",
        )),
    }
}
impl Plan {
    fn new() -> io::Result<Self> {
        let file = fs::read_to_string(".env").unwrap_or_default();
        let host = std::net::Ipv4Addr::LOCALHOST.into();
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
            model: None,
            node: node()?,
            proxy: false,
            ready: false,
            engine_pid: None,
            host,
            backend: resolve("LLAMA_PORT", "port", 8080)?,
            api: resolve("API_PORT", "api_port", 8082)?,
        })
    }
    fn check(&self, proxy: bool) -> io::Result<()> {
        if self.api == self.backend {
            return Err(io::Error::other(
                "El motor y el proxy deben usar puertos distintos",
            ));
        }
        let addr = if proxy {
            self.endpoint()
        } else {
            ([127, 0, 0, 1], self.backend).into()
        };
        TcpListener::bind(addr).map_err(|_| {
            io::Error::other(format!(
                "Dirección {addr} ocupada o no disponible. No se detuvo ningún servicio."
            ))
        })?;
        Ok(())
    }
    pub fn endpoint(&self) -> std::net::SocketAddr {
        (self.host, self.api).into()
    }
    fn launch(&self, model: Option<&str>) -> io::Result<Owned> {
        let (mut cmd, log) = if let Some(name) = model {
            let mut cmd = Command::new("bash");
            cmd.arg("scripts/start-server.sh")
                .env("MODEL_NAME", name)
                .stdin(Stdio::null());
            (cmd, "logs/server.log")
        } else {
            let mut cmd = Command::new(env::current_exe()?);
            cmd.arg("__proxy").stdin(Stdio::piped());
            (cmd, "logs/api.log")
        };
        let file = OpenOptions::new().append(true).create(true).open(log)?;
        let mut child = Owned(
            cmd.env("LLAMA_HOST", "127.0.0.1")
                .env("API_HOST", self.host.to_string())
                .env("LLAMA_PORT", self.backend.to_string())
                .env("API_PORT", self.api.to_string())
                .env("DRY_RUN", "false")
                .stdout(if model.is_none() {
                    Stdio::piped()
                } else {
                    file.try_clone()?.into()
                })
                .stderr(file)
                .spawn()?,
        );
        if model.is_none() {
            let mut line = String::new();
            BufReader::new(child.0.stdout.take().unwrap()).read_line(&mut line)?;
            if line.trim() != "OK" {
                return Err(io::Error::other(
                    "No se inició el proxy. Revisa logs/api.log",
                ));
            }
        }
        Ok(child)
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
#[derive(Serialize, Deserialize, Clone)]
enum Action {
    Start(String),
    ProxyStart(bool),
    ProxyStop,
    Load(String),
    Switch(String),
    Unload,
    Stop,
    Restart,
    Status,
}
#[derive(Serialize, Deserialize)]
struct Request {
    node: Option<String>,
    action: Action,
}
struct Session {
    plan: Plan,
    engine: Option<Owned>,
    proxy: Option<Owned>,
    deadline: Option<Instant>,
}
impl Session {
    fn sync(&mut self) {
        if let Some(p) = &mut self.proxy {
            if p.0
                .stdin
                .as_mut()
                .unwrap()
                .write_all(&[u8::from(self.plan.ready)])
                .is_err()
            {
                self.proxy = None;
                self.plan.proxy = false;
            }
        }
    }
    fn unload(&mut self) {
        self.plan.ready = false;
        self.plan.model = None;
        self.plan.engine_pid = None;
        self.deadline = None;
        self.sync();
        self.engine = None;
    }
    fn proxy(&mut self, lan: bool) -> io::Result<()> {
        if self.proxy.is_some() {
            if lan && self.plan.host.is_loopback() {
                return Err(io::Error::other(
                    "Detén primero el proxy local con proxy stop",
                ));
            }
            return Ok(());
        }
        self.plan.host = if lan {
            let file = fs::read_to_string(".env").unwrap_or_default();
            env::var("API_HOST")
                .ok()
                .or_else(|| local::setting(&file, "API_HOST"))
                .and_then(|s| s.parse::<std::net::IpAddr>().ok())
                .filter(|ip| !ip.is_unspecified() && !ip.is_loopback())
                .ok_or_else(|| {
                    io::Error::other("Configura API_HOST con la IP concreta de la interfaz LAN")
                })?
        } else {
            std::net::Ipv4Addr::LOCALHOST.into()
        };
        self.plan.check(true)?;
        self.proxy = Some(self.plan.launch(None)?);
        self.plan.proxy = true;
        self.sync();
        Ok(())
    }
    fn load(&mut self, name: String) -> io::Result<()> {
        self.plan.check(false)?;
        self.engine = Some(self.plan.launch(Some(&name))?);
        self.plan.engine_pid = self.engine.as_ref().map(|e| e.0.id());
        self.plan.model = Some(name);
        self.deadline = Some(Instant::now() + Duration::from_secs(120));
        Ok(())
    }
    fn apply(&mut self, r: Request) -> io::Result<()> {
        if r.node != self.plan.node {
            return Err(io::Error::other(
                "El nodo de la sesión no coincide. Operación rechazada.",
            ));
        }
        match r.action {
            Action::Status => (),
            Action::Stop => {
                self.proxy = None;
                self.plan.proxy = false;
                self.unload();
            }
            Action::ProxyStart(lan) => self.proxy(lan)?,
            Action::ProxyStop => {
                self.proxy = None;
                self.plan.proxy = false;
            }
            Action::Unload => self.unload(),
            Action::Load(ref name) | Action::Start(ref name) => {
                let both = matches!(r.action, Action::Start(_));
                let name = name.clone();
                if let Some(running) = &self.plan.model {
                    if running != &name {
                        return Err(io::Error::other(
                            "Hay otro modelo activo. Usa model switch.",
                        ));
                    }
                } else {
                    self.plan.check(false)?
                }
                if both {
                    self.proxy(false)?
                }
                if self.engine.is_none() {
                    self.load(name)?
                }
            }
            Action::Switch(_) | Action::Restart => {
                let name = match r.action {
                    Action::Switch(name) => name,
                    _ => self
                        .plan
                        .model
                        .clone()
                        .ok_or_else(|| io::Error::other("Sin motor para reiniciar"))?,
                };
                let name = select(Some(name))?;
                self.unload();
                self.load(name)?
            }
        }
        Ok(())
    }
    fn tick(&mut self) -> io::Result<()> {
        if let Some(p) = &mut self.proxy {
            if p.0.try_wait()?.is_some() {
                self.proxy = None;
                self.plan.proxy = false;
            }
        }
        if let Some(e) = &mut self.engine {
            if e.0.try_wait()?.is_some() || self.deadline.is_some_and(|t| Instant::now() > t) {
                self.unload()
            } else if !self.plan.ready && local::backend_ready(self.plan.backend) {
                self.plan.ready = true;
                self.deadline = None;
                self.sync()
            }
        }
        Ok(())
    }
}
fn supervise(plan: Plan) -> io::Result<()> {
    let lock = File::create("logs/.control/lock")?;
    lock.try_lock()
        .map_err(|_| io::Error::other("Ya hay una sesión administrada"))?;
    if Path::new(SOCKET).exists() {
        fs::remove_file(SOCKET)?
    }
    let control = Control(UnixListener::bind(SOCKET)?);
    control.0.set_nonblocking(true)?;
    let mut session = Session {
        plan,
        engine: None,
        proxy: None,
        deadline: None,
    };
    writeln!(io::stdout(), "OK")?;
    let idle = Instant::now() + Duration::from_secs(5);
    let mut used = false;
    loop {
        session.tick()?;
        match control.0.accept() {
            Ok((stream, _)) => {
                stream.set_read_timeout(Some(Duration::from_millis(500)))?;
                stream.set_write_timeout(Some(Duration::from_secs(1)))?;
                let mut line = String::new();
                if BufReader::new((&stream).take(8192))
                    .read_line(&mut line)
                    .is_err()
                {
                    continue;
                }
                let Ok(req) = serde_json::from_str::<Request>(&line) else {
                    continue;
                };
                used = true;
                let result = session
                    .apply(req)
                    .map(|_| &session.plan)
                    .map_err(|e| e.to_string());
                let done = session.engine.is_none() && session.proxy.is_none();
                if done {
                    drop(control);
                    drop(lock);
                    let _ = serde_json::to_writer(&stream, &result);
                    return Ok(());
                }
                let _ = serde_json::to_writer(&stream, &result);
            }
            Err(e) if e.kind() == io::ErrorKind::WouldBlock => (),
            Err(e) => return Err(e),
        }
        if session.engine.is_none() && session.proxy.is_none() && (used || Instant::now() > idle) {
            return Ok(());
        }
        sleep(Duration::from_millis(30))
    }
}
fn send(mut stream: UnixStream, request: &Request) -> io::Result<Plan> {
    stream.set_read_timeout(Some(Duration::from_secs(15)))?;
    serde_json::to_writer(&stream, request)?;
    stream.write_all(b"\n")?;
    serde_json::from_reader::<_, Result<Plan, String>>(stream.take(8192))?.map_err(io::Error::other)
}
pub fn current() -> Option<Plan> {
    send(
        UnixStream::connect(SOCKET).ok()?,
        &Request {
            node: node().ok()?,
            action: Action::Status,
        },
    )
    .ok()
}
fn spawn(plan: Plan) -> io::Result<UnixStream> {
    fs::DirBuilder::new()
        .recursive(true)
        .mode(0o700)
        .create(DIR)?;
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
        return Err(io::Error::other("Revisa logs/supervisor.log"));
    }
    UnixStream::connect(SOCKET)
}
fn run(action: Action) -> io::Result<()> {
    let expected = node()?;
    let stream = match UnixStream::connect(SOCKET) {
        Ok(s) => s,
        Err(e)
            if matches!(
                e.kind(),
                io::ErrorKind::NotFound | io::ErrorKind::ConnectionRefused
            ) && matches!(
                action,
                Action::Start(_) | Action::Load(_) | Action::ProxyStart(_)
            ) =>
        {
            spawn(Plan::new()?)?
        }
        Err(_) => return Err(io::Error::other("No hay una sesión Rust controlable.")),
    };
    let wait = matches!(
        action,
        Action::Start(_) | Action::Load(_) | Action::Switch(_) | Action::Restart
    );
    let needs_proxy = matches!(action, Action::Start(_) | Action::ProxyStart(_));
    let mut plan = send(
        stream,
        &Request {
            node: expected,
            action,
        },
    )?;
    let deadline = Instant::now() + Duration::from_secs(125);
    while wait && !plan.ready {
        if plan.model.is_none() || Instant::now() > deadline {
            return Err(io::Error::other(
                "Motor no disponible. Revisa logs/server.log",
            ));
        }
        sleep(STEP);
        plan = current()
            .ok_or_else(|| io::Error::other("El motor terminó. Revisa logs/server.log"))?;
    }
    if needs_proxy && !plan.proxy {
        return Err(io::Error::other("El proxy terminó. Revisa logs/api.log"));
    }
    summary(&plan);
    Ok(())
}
fn summary(p: &Plan) {
    println!(
        "Nodo {} · proxy {} · motor {}",
        p.node.as_deref().unwrap_or("sin configurar"),
        if p.proxy {
            format!("http://{}/v1", p.endpoint())
        } else {
            "detenido".into()
        },
        p.model.as_deref().unwrap_or("detenido")
    );
}
pub fn execute(action: &str, args: &[String]) -> io::Result<()> {
    if let ("__serve", [raw]) = (action, args) {
        return supervise(serde_json::from_str(raw)?);
    }
    let identity = node()?;
    let args = match args {
        [rest @ .., flag, id] if flag == "--node" => {
            if identity.as_ref() != Some(id) {
                return Err(io::Error::other(
                    "Nodo incorrecto o sin configurar. Operación rechazada.",
                ));
            }
            rest
        }
        _ => args,
    };
    match (action, args) {
        ("node", []) => {
            println!(
                "{}",
                identity
                    .as_deref()
                    .unwrap_or("Sin configurar. Define LLM_LAN_NODE en .env")
            );
            Ok(())
        }
        ("start", []) | ("start", [_]) => run(Action::Start(select(args.first().cloned())?)),
        ("stop", []) => run(Action::Stop),
        ("restart", []) => run(Action::Restart),
        ("proxy", [cmd]) if cmd == "start" => run(Action::ProxyStart(false)),
        ("proxy", [cmd, flag]) if cmd == "start" && flag == "--lan" => {
            run(Action::ProxyStart(true))
        }
        ("proxy", [cmd]) if cmd == "stop" => run(Action::ProxyStop),
        ("model", [cmd, name]) if cmd == "load" => {
            run(Action::Load(select(Some(name.clone()))?))
        }
        ("model", [cmd, name]) if cmd == "switch" => run(Action::Switch(name.clone())),
        ("model", [cmd]) if cmd == "unload" => run(Action::Unload),
        ("proxy", [cmd]) if cmd == "status" => execute("status", &[]),
        ("status", []) | ("status", [_]) if args.is_empty() || args[0] == "--json" => {
            let managed = current();
            if !args.is_empty() {
                println!(
                    "{}",
                    serde_json::json!({"schema_version":2,"node":identity,"services":local::snapshot(),"managed":managed})
                )
            } else if let Some(p) = managed {
                summary(&p)
            } else {
                let view = local::snapshot();
                println!(
                    "Nodo {} · {} · proxy {} · motor {} · sin sesión Rust",
                    identity.as_deref().unwrap_or("sin configurar"),
                    view.endpoint,
                    view.proxy,
                    view.backend
                )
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
            "Uso: llm-lan start [modelo] | stop | restart | status | node | proxy start [--lan] | proxy stop | model load/switch <modelo> | model unload | engines [--node nombre]",
        )),
    }
}

pub fn menu() -> io::Result<()> {
    execute("status", &[])?;
    println!(
        "1. Iniciar proxy local   2. Detener proxy
3. Cargar modelo         4. Liberar modelo
5. Cambiar modelo        0. Volver"
    );
    let mut line = String::new();
    io::stdin().read_line(&mut line)?;
    match line.trim() {
        "1" => run(Action::ProxyStart(false)),
        "2" | "4" => {
            let action = if line.trim() == "2" {
                Action::ProxyStop
            } else {
                Action::Unload
            };
            println!("¿Confirmas la interrupción de las solicitudes activas? [s/N]");
            line.clear();
            io::stdin().read_line(&mut line)?;
            if line.trim().eq_ignore_ascii_case("s") {
                run(action)?
            }
            Ok(())
        }
        "3" => choose(Action::Load),
        "5" => choose(Action::Switch),
        _ => Ok(()),
    }
}
pub fn guided() -> io::Result<()> {
    choose(Action::Start)
}
fn choose(action: fn(String) -> Action) -> io::Result<()> {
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
    run(action(name.clone()))
}
