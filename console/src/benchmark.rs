//! Versioned local benchmark of a running OpenAI-compatible proxy.
mod bundle;
mod client;
mod long;
mod profile;
mod tasks;
mod unified;
mod viability;

use client::{Identity, Proxy, Sample};
use serde::{Deserialize, Serialize};
use std::{
    fs, io,
    os::unix::fs::OpenOptionsExt,
    path::Path,
    process::Command,
    time::{Duration, Instant, SystemTime},
};
use tasks::{ROLES, VERSION};
use tokio::task::JoinSet;

const DIR: &str = "experiments/benchmarks";
const HELP: &str = "llm-lan benchmark --list [--json]
llm-lan benchmark --profile MODELO_O_URL [--online] [--lessons ARCHIVO] [--concurrency 1|2|4] [--json]
llm-lan benchmark --profile FILTRO [--path DIR]... [--hf-cache] [--variant ARTEFACTO]
                  [--aux all|none|ROL,...] [--ram-aux ROL,...] [--concurrency 1|2|4] [--json]
                  [--expert-memory-mib N] [--embedding-cache-mib N] [--memory-limit-gib N]
                  [--kv-type fp16|int8|int4]
Opciones de viabilidad (variante opcional con inventario local)
                  [--engine MOTOR --variant ARTEFACTO --task coding|assistant|agent|automation|voice|vision
                   [--context TOKENS|64k|128k|long] [--device ram|cuda]]
llm-lan benchmark --identify [--node NOMBRE] [--json]
llm-lan benchmark --long-context 64k|128k [--repeat 1..20] [--max-tokens N] [--json]
                  [--node NOMBRE] [--engine MOTOR] [--build VERSION] [--model MODELO]
llm-lan benchmark [--quick] [--engine MOTOR] [--build VERSION] [--model MODELO] [--role coding|assistant|agent|automation]
                  [--concurrency 1|2|4] [--repeat 1..20] [--transport sse|json]
                  [--max-tokens 1..8192] [--node NOMBRE] [--json]
llm-lan benchmark --history | --compare | --compare-engines [--json]
Por defecto se permiten 512 tokens de salida por solicitud.
Contexto largo envía 2 calibraciones JSON y 5 solicitudes SSE por ronda. Una ronda por defecto.
La prueba completa ejecuta 3 tareas por rol y 5 rondas. La rápida usa una tarea por rol y una ronda. Solo consulta el proxy activo.";

fn default_tokens() -> u32 {
    512
}

#[derive(Serialize, Deserialize, PartialEq)]
struct Settings {
    suite_version: u32,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    long_context: Option<u64>,
    role: Option<String>,
    quick: bool,
    concurrency: usize,
    repeat: usize,
    #[serde(default = "default_tokens")]
    max_tokens: u32,
    transport: String,
}
struct Options {
    settings: Settings,
    node: Option<String>,
    json: bool,
    history: bool,
    compare: bool,
    engines: bool,
    identify: bool,
    engine: Option<String>,
    build: Option<String>,
    model: Option<String>,
}
fn invalid(msg: &str) -> io::Error {
    io::Error::new(io::ErrorKind::InvalidInput, msg)
}
fn evaluation_engine(name: &str) -> io::Result<()> {
    if name.eq_ignore_ascii_case("ollama") {
        return Err(invalid("Ollama se conserva como API externa. Queda fuera de la evaluación de motores de llm-lan."));
    }
    Ok(())
}
fn parse(args: Vec<String>) -> io::Result<Options> {
    let mut options = Options {
        node: None,
        json: false,
        history: false,
        compare: false,
        engines: false,
        identify: false,
        engine: None,
        build: None,
        model: None,
        settings: Settings {
            suite_version: VERSION,
            long_context: None,
            role: None,
            quick: false,
            concurrency: 1,
            repeat: 5,
            max_tokens: default_tokens(),
            transport: "sse".into(),
        },
    };
    let s = &mut options.settings;
    let mut args = args.into_iter();
    let mut explicit_repeat = false;
    let mut live = false;
    let mut workload = false;
    while let Some(arg) = args.next() {
        let mut value = || args.next().ok_or_else(|| invalid(HELP));
        if !matches!(
            arg.as_str(),
            "--json" | "--history" | "--compare" | "--compare-engines"
        ) {
            workload |= !matches!(arg.as_str(), "--node" | "--identify");
            live = true
        }
        match arg.as_str() {
            "--role" => {
                let role = value()?;
                if !ROLES.contains(&role.as_str()) {
                    return Err(invalid(HELP));
                }
                s.role = Some(role)
            }
            "--quick" => s.quick = true,
            "--long-context" if s.long_context.is_none() => {
                s.long_context = Some(match value()?.to_ascii_lowercase().as_str() {
                    "64k" => 65536,
                    "128k" => 131072,
                    _ => return Err(invalid(HELP)),
                })
            }
            "--node" if options.node.is_none() => options.node = Some(value()?),
            "--engine" if options.engine.is_none() => options.engine = Some(value()?),
            "--build" if options.build.is_none() => options.build = Some(value()?),
            "--model" if options.model.is_none() => options.model = Some(value()?),
            "--identify" => options.identify = true,
            "--compare-engines" if !options.compare => {
                options.engines = true;
                options.compare = true;
            }
            "--json" => options.json = true,
            "--history" => options.history = true,
            "--compare" if !options.compare => options.compare = true,
            "--transport" => {
                s.transport = value()?;
                if !matches!(s.transport.as_str(), "json" | "sse") {
                    return Err(invalid(HELP));
                }
            }
            "--concurrency" => {
                s.concurrency = value()?.parse().map_err(|_| invalid(HELP))?;
                if !matches!(s.concurrency, 1 | 2 | 4) {
                    return Err(invalid(HELP));
                }
            }
            "--max-tokens" => {
                s.max_tokens = value()?.parse().map_err(|_| invalid(HELP))?;
                if !(1..=8192).contains(&s.max_tokens) {
                    return Err(invalid(HELP));
                }
            }
            "--repeat" => {
                explicit_repeat = true;
                s.repeat = value()?.parse().map_err(|_| invalid(HELP))?;
                if !(1..=20).contains(&s.repeat) {
                    return Err(invalid(HELP));
                }
            }
            _ => return Err(invalid(HELP)),
        }
    }
    if s.long_context.is_some() {
        if s.quick || s.role.is_some() || s.concurrency != 1 || s.transport != "sse" {
            return Err(invalid(HELP));
        }
        s.role = Some("retrieval".into());
    }
    if (s.quick || s.long_context.is_some()) && !explicit_repeat {
        s.repeat = 1
    }
    if options.identify && workload
        || (options.compare || options.history) && live
        || options.compare && options.history
    {
        return Err(invalid(HELP));
    }
    if let Some(engine) = &options.engine {
        evaluation_engine(engine)?;
    }
    Ok(options)
}

#[derive(Default, Serialize, Deserialize)]
struct Memory {
    #[serde(default, skip_serializing_if = "Option::is_none")]
    unified: Option<unified::Monitoring>,
    peak_rss_mib: Option<f64>,
    peak_gpu_mib: Option<u64>,
}
impl Memory {
    fn sample(&mut self, pid: u32) {
        let output = |name: &str, args: &[&str]| {
            let result = Command::new(name).args(args).output().ok()?;
            result
                .status
                .success()
                .then(|| String::from_utf8_lossy(&result.stdout).into_owned())
        };
        if let Some(kib) = output("ps", &["-p", &pid.to_string(), "-o", "rss="])
            .and_then(|s| s.trim().parse::<f64>().ok())
        {
            self.peak_rss_mib = Some(self.peak_rss_mib.unwrap_or_default().max(kib / 1024.));
        }
        if cfg!(target_os = "linux") {
            if let Some(rows) = output(
                "nvidia-smi",
                &[
                    "--query-compute-apps=pid,used_memory",
                    "--format=csv,noheader,nounits",
                ],
            ) {
                let peak = rows
                    .lines()
                    .filter_map(|row| {
                        let (p, m) = row.split_once(',')?;
                        if p.trim().parse::<u32>().ok()? != pid {
                            return None;
                        }
                        m.trim().parse::<u64>().ok()
                    })
                    .max();
                self.peak_gpu_mib = self.peak_gpu_mib.max(peak);
            }
        }
    }
}
#[derive(Serialize, Deserialize)]
struct Summary {
    role: String,
    total: usize,
    passed: usize,
    errors: usize,
    median_elapsed_ms: Option<f64>,
    median_first_visible_ms: Option<f64>,
    median_decode_tps: Option<f64>,
    median_e2e_tps: Option<f64>,
}
fn median(values: impl Iterator<Item = f64>) -> Option<f64> {
    let mut xs: Vec<_> = values.filter(|v| v.is_finite()).collect();
    xs.sort_by(f64::total_cmp);
    let mid = xs.len() / 2;
    Some((xs.get(mid)? + xs[(xs.len() - 1) / 2]) / 2.)
}
fn summarize(samples: &[Sample]) -> Vec<Summary> {
    ROLES
        .into_iter()
        .chain(["retrieval"])
        .filter_map(|role| {
            let rows: Vec<_> = samples.iter().filter(|r| r.role == role).collect();
            if rows.is_empty() {
                return None;
            }
            let valid = rows.iter().filter(|r| r.error.is_none());
            Some(Summary {
                role: role.into(),
                total: rows.len(),
                passed: rows.iter().filter(|r| r.passed).count(),
                errors: rows.len() - valid.clone().count(),
                median_elapsed_ms: median(valid.clone().map(|r| r.elapsed_ms)),
                median_first_visible_ms: median(valid.clone().filter_map(|r| r.first_visible_ms)),
                median_decode_tps: median(valid.clone().filter_map(|r| r.decode_tps)),
                median_e2e_tps: median(
                    valid.filter_map(|r| Some(r.completion_tokens? as f64 * 1000. / r.elapsed_ms)),
                ),
            })
        })
        .collect()
}
#[derive(Serialize, Deserialize)]
struct Report {
    schema_version: u32,
    started_unix_ms: u128,
    settings: Settings,
    identity: Identity,
    hardware: serde_json::Value,
    memory: Memory,
    wall_ms: f64,
    summary: Vec<Summary>,
    samples: Vec<Sample>,
}

fn num(v: Option<f64>) -> String {
    v.map(|x| format!("{x:.1}")).unwrap_or_else(|| "—".into())
}
impl Report {
    fn show(&self) {
        let id = &self.identity;
        println!(
            "\n{} · {} · {} · {} · {}",
            self.started_unix_ms,
            id.node.as_deref().unwrap_or("local"),
            id.engine,
            id.build.as_deref().unwrap_or("versión desconocida"),
            id.model
        );
        println!(
            "{} · {} · rondas {} · concurrencia {} · límite {} tokens",
            if self.settings.long_context.is_some() {
                "Recuperación en contexto largo"
            } else if self.settings.quick {
                "Rápida"
            } else {
                "Completa"
            },
            self.settings.transport,
            self.settings.repeat,
            self.settings.concurrency,
            self.settings.max_tokens
        );
        println!(
            "{} · {} · contexto {} · ranuras {}",
            self.hardware["platform"].as_str().unwrap_or("—"),
            self.hardware["detected_device"]
                .as_str()
                .unwrap_or("dispositivo desconocido"),
            id.context.map(|n| n.to_string()).unwrap_or("—".into()),
            id.slots.map(|n| n.to_string()).unwrap_or("—".into())
        );
        println!(
            "{:<12} {:>8} {:>8} {:>11} {:>11} {:>12} {:>11}",
            "Rol", "Aciertos", "Errores", "Visible ms", "Total ms", "Motor tok/s", "E2E tok/s"
        );
        for row in &self.summary {
            println!(
                "{:<12} {:>8} {:>8} {:>11} {:>11} {:>12} {:>11}",
                row.role,
                format!("{}/{}", row.passed, row.total),
                row.errors,
                num(row.median_first_visible_ms),
                num(row.median_elapsed_ms),
                num(row.median_decode_tps),
                num(row.median_e2e_tps)
            );
        }
        println!(
            "Medianas · pico observado del motor en MiB · RSS {} · GPU {}",
            num(self.memory.peak_rss_mib),
            num(self.memory.peak_gpu_mib.map(|v| v as f64))
        );
        if let Some(m) = &self.memory.unified {
            m.show();
        }
        if let Some(window) = self.settings.long_context {
            println!("Ventana {window} · fase · entrada · caché · primer texto ms · total ms · lectura MiB · exactitud");
            for s in &self.samples {
                let count = |n: Option<u64>| n.map(|v| v.to_string()).unwrap_or_else(|| "—".into());
                println!(
                    "{} · {} · {} · {} · {} · {} · {} · {}",
                    s.round,
                    s.task,
                    count(s.prompt_tokens),
                    count(s.cached_prompt_tokens),
                    num(s.first_visible_ms),
                    num(Some(s.elapsed_ms)),
                    num(s.read_bytes.map(|b| b as f64 / 1048576.)),
                    if s.passed { "sí" } else { "no" }
                );
            }
        }
        let mut errors = std::collections::BTreeMap::new();
        for reason in self.samples.iter().filter_map(|r| r.error.as_ref()) {
            *errors.entry(reason).or_insert(0) += 1;
        }
        for (reason, count) in errors {
            let tasks: std::collections::BTreeSet<_> = self
                .samples
                .iter()
                .filter(|v| v.error.as_ref() == Some(reason))
                .map(|v| v.task.as_str())
                .collect();
            println!(
                "  {reason} × {count} · {}",
                tasks.into_iter().collect::<Vec<_>>().join(", ")
            );
            if reason == "truncated" {
                println!("  Revisa el contexto disponible antes de aumentar --max-tokens.")
            }
        }
        let total = self.samples.len();
        let correct = self.samples.iter().filter(|r| r.passed).count();
        if self.wall_ms > 0. {
            println!("Aciertos {correct}/{total} · {:.2} respuestas correctas/min durante las solicitudes",correct as f64*60_000./self.wall_ms);
        }
        if self.settings.quick || self.settings.repeat == 1 {
            println!("Muestra breve. Repite las pruebas antes de elegir una configuración.")
        }
    }
    fn save(&self) -> io::Result<()> {
        fs::create_dir_all(DIR)?;
        let file = fs::OpenOptions::new()
            .write(true)
            .create_new(true)
            .mode(0o600)
            .open(format!("{DIR}/{}.json", self.started_unix_ms))?;
        serde_json::to_writer_pretty(file, self)?;
        Ok(())
    }
}
fn engine_pair(a: &Report, b: &Report) -> bool {
    let (x, y) = (&a.identity, &b.identity);
    x.source.is_some()
        && y.source.is_some()
        && x.build.is_some()
        && y.build.is_some()
        && x.engine != y.engine
        && x.node.is_some()
        && x.node == y.node
        && x.model == y.model
        && x.context.is_some()
        && x.context == y.context
        && x.slots.is_some()
        && x.slots == y.slots
        && x.digest == y.digest
        && ["platform", "architecture", "memory_gib", "detected_device"]
            .iter()
            .all(|k| !a.hardware[*k].is_null() && a.hardware[*k] == b.hardware[*k])
}
fn reports(
    limit: usize,
    compare: bool,
    engines: bool,
    accept: impl Fn(&Report) -> bool,
) -> io::Result<Vec<Report>> {
    let mut paths = Vec::new();
    if Path::new(DIR).exists() {
        for entry in fs::read_dir(DIR)? {
            let e = entry?;
            if e.file_type()?.is_file() && e.path().extension().is_some_and(|v| v == "json") {
                paths.push(e.path())
            }
        }
    }
    paths.sort();
    let mut reports: Vec<Report> = Vec::new();
    for path in paths.into_iter().rev() {
        let Ok(r) = serde_json::from_reader::<_, Report>(fs::File::open(path)?) else {
            continue;
        };
        if r.schema_version != 1 || !accept(&r) {
            continue;
        }
        if compare
            && reports.first().is_some_and(|latest| {
                latest.settings != r.settings || (engines && !engine_pair(latest, &r))
            })
        {
            continue;
        }
        reports.push(r);
        if reports.len() == limit {
            break;
        }
    }
    Ok(reports)
}
fn history(options: &Options) -> io::Result<()> {
    let reports = reports(
        if options.compare { 2 } else { 20 },
        options.compare,
        options.engines,
        |r| !options.compare || evaluation_engine(&r.identity.engine).is_ok(),
    )?;
    if options.engines && reports.len() < 2 {
        return Err(invalid("Sin pareja para el último informe. Se requieren motores distintos con identidad, nodo, equipo, modelo, contexto y carga comparables."));
    }
    if options.compare && reports.len() < 2 {
        return Err(invalid(
            "Faltan dos mediciones con la misma batería, rol, modo, transporte y carga.",
        ));
    }
    if options.json {
        println!("{}", serde_json::to_string(&reports)?)
    } else {
        if reports.is_empty() {
            println!("Sin mediciones. Ejecuta llm-lan benchmark --quick.")
        }
        for r in &reports {
            r.show()
        }
        if options.compare {
            println!("Comparación de configuraciones · última frente a anterior");
            if reports[0].identity.model != reports[1].identity.model
                || reports[0].identity.context != reports[1].identity.context
                || reports[0].identity.node != reports[1].identity.node
            {
                println!("Cambió el modelo, contexto o nodo. La diferencia incluye esos cambios.")
            }
            for (a, b) in reports[0].summary.iter().zip(&reports[1].summary) {
                let latency = if a.errors == 0 && b.errors == 0 && a.total == b.total {
                    a.median_elapsed_ms
                        .zip(b.median_elapsed_ms)
                        .map(|(x, y)| format!("{:+.1} ms", x - y))
                } else {
                    None
                };
                println!(
                    "{:<12} {:+} aciertos · {:+} errores · latencia {}",
                    a.role,
                    a.passed as i64 - b.passed as i64,
                    a.errors as i64 - b.errors as i64,
                    latency
                        .as_deref()
                        .unwrap_or("sin comparación por muestras incompletas")
                )
            }
            println!("Comprueba pesos, hardware y contexto antes de atribuir diferencias al motor.")
        }
    }
    Ok(())
}

#[tokio::main(flavor = "current_thread")]
async fn measure(opts: Options) -> io::Result<()> {
    let proxy = Proxy::new()?;
    let id = proxy.identify().await?;
    if opts.node.is_some() && opts.node != id.node {
        return Err(invalid("Nodo inesperado. No se enviaron tareas."));
    }
    if opts.identify {
        if opts.json {
            println!("{}", serde_json::to_string(&id)?);
        } else {
            println!(
                "{} · {} · {} · {} · {}",
                id.node.as_deref().unwrap_or("local"),
                id.engine,
                id.build.as_deref().unwrap_or("—"),
                id.model,
                id.source.as_deref().unwrap_or("—")
            );
        }
        return Ok(());
    }
    if opts.engine.as_ref().is_some_and(|e| e != &id.engine)
        || opts.build.is_some() && opts.build != id.build
        || opts.model.as_ref().is_some_and(|m| m != &id.model)
    {
        return Err(invalid(
            "Motor, versión o modelo inesperado. No se enviaron tareas.",
        ));
    }
    let s = opts.settings;
    if id.context.is_some_and(|ctx| u64::from(s.max_tokens) >= ctx) {
        return Err(invalid("El límite de salida debe dejar espacio para la entrada en el contexto del motor. Ajusta --max-tokens."));
    }
    let blocks = if let Some(target) = s.long_context {
        Some(long::calibrate(&proxy, &id, target, s.max_tokens).await?)
    } else {
        None
    };
    let mut seen = std::collections::HashSet::new();
    let tasks: Vec<_> = tasks::suite()
        .into_iter()
        .filter(|t| {
            s.role.as_deref().is_none_or(|role| role == t.role) && (!s.quick || seen.insert(t.role))
        })
        .collect();
    let mut hardware = serde_json::to_value(llm_lan_server_recommend::detect())?;
    let device = if cfg!(target_os = "macos") {
        Command::new("sysctl")
            .args(["-n", "machdep.cpu.brand_string"])
            .output()
    } else {
        Command::new("nvidia-smi")
            .args(["--query-gpu=name", "--format=csv,noheader"])
            .output()
    };
    hardware["detected_device"] = serde_json::json!(device
        .ok()
        .filter(|d| d.status.success())
        .map(|d| String::from_utf8_lossy(&d.stdout)
            .trim()
            .replace('\n', ", "))
        .filter(|s| !s.is_empty())
        .or_else(|| crate::local::system_memory().1));
    let started_unix_ms = SystemTime::now()
        .duration_since(SystemTime::UNIX_EPOCH)
        .map_err(io::Error::other)?
        .as_millis();
    let mut samples = Vec::new();
    let mut memory = Memory::default();
    if cfg!(all(target_os = "macos", target_arch = "aarch64")) {
        memory.unified.get_or_insert_default().sample();
    }
    let start = Instant::now();
    let mut wall_ms = 0.;
    'rounds: for round in 1..=s.repeat {
        let retrieval = blocks.map(|n| long::suite(started_unix_ms + round as u128, n));
        for task in retrieval.as_ref().unwrap_or(&tasks) {
            if !opts.json {
                eprintln!(
                    "Ronda {round}/{} · {} · {} × {}",
                    s.repeat, task.role, task.id, s.concurrency
                )
            }
            if proxy.identify().await? != id {
                return Err(invalid(
                    "Cambió el modelo o el motor. Se descarta la medición.",
                ));
            }
            let read_start = if blocks.is_some() {
                proxy.pid.and_then(long::reads)
            } else {
                None
            };
            let mut jobs = JoinSet::new();
            let batch = Instant::now();
            let max_tokens = s.max_tokens;
            for _ in 0..s.concurrency {
                let (proxy, id, task, stream) = (
                    proxy.clone(),
                    id.clone(),
                    task.clone(),
                    s.transport == "sse",
                );
                jobs.spawn(
                    async move { proxy.measure(&id, &task, stream, max_tokens, round).await },
                );
            }
            // Sampling stays outside the async HTTP path.
            while !jobs.is_empty() {
                if proxy.pid.is_some() || memory.unified.is_some() {
                    tokio::select! {
                        result = jobs.join_next() => samples.push(result.unwrap().map_err(io::Error::other)?),
                        _ = tokio::time::sleep(Duration::from_millis(500)) => {
                            if let Some(m) = &mut memory.unified { m.sample(); }
                            if let Some(pid) = proxy.pid {
                                memory = tokio::task::spawn_blocking(move || {
                                    memory.sample(pid);
                                    memory
                                }).await.map_err(io::Error::other)?;
                            }
                        }
                    }
                } else {
                    samples.push(jobs.join_next().await.unwrap().map_err(io::Error::other)?)
                }
            }
            wall_ms += batch.elapsed().as_secs_f64() * 1000.;
            if let Some(m) = &mut memory.unified {
                m.sample();
            }
            if let Some(pid) = proxy.pid {
                memory.sample(pid)
            }
            if let Some(target) = s.long_context {
                let sample = samples.last_mut().unwrap();
                sample.read_bytes = read_start
                    .and_then(|before| proxy.pid.and_then(long::reads)?.checked_sub(before));
                long::validate(sample, target, s.max_tokens);
                if sample.error.is_some() && sample.error.as_deref() != Some("model_mismatch") {
                    break 'rounds;
                }
            }
            if samples
                .iter()
                .any(|r| r.error.as_deref() == Some("model_mismatch"))
            {
                return Err(invalid(
                    "El modelo de la respuesta difiere del catálogo. Se descarta la medición.",
                ));
            }
        }
    }
    if proxy.identify().await? != id {
        return Err(invalid("La identidad cambió durante la medición."));
    }
    let failed = samples.iter().any(|r| r.error.is_some());
    let report = Report {
        schema_version: 1,
        started_unix_ms,
        identity: id,
        hardware,
        settings: s,
        memory,
        wall_ms,
        summary: summarize(&samples),
        samples,
    };
    report.save()?;
    if opts.json {
        println!("{}", serde_json::to_string(&report)?)
    } else {
        report.show();
        println!(
            "Guardado en {DIR}/{}.json · {:.1} s",
            started_unix_ms,
            start.elapsed().as_secs_f64()
        )
    }
    if failed {
        return Err(io::Error::other(
            "Hay solicitudes fallidas. Revisa los errores del informe.",
        ));
    }
    Ok(())
}
pub fn run(args: Vec<String>) -> io::Result<()> {
    if args == ["--help"] || args == ["-h"] {
        println!("{HELP}");
        return Ok(());
    }
    if args
        .iter()
        .any(|s| matches!(s.as_str(), "--list" | "--profile"))
    {
        return profile::run(args);
    }
    let opts = parse(args)?;
    if opts.history || opts.compare {
        history(&opts)
    } else {
        measure(opts)
    }
}
pub fn menu() -> io::Result<()> {
    println!("1. Prueba rápida (4 solicitudes)\n2. Prueba completa (60 solicitudes)\n3. Historial\n4. Comparar\n0. Volver");
    let mut line = String::new();
    io::stdin().read_line(&mut line)?;
    run(match line.trim() {
        "1" => vec!["--quick".into()],
        "2" => vec![],
        "3" => vec!["--history".into()],
        "4" => vec!["--compare".into()],
        _ => return Ok(()),
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn quick_limits_and_incompatible_options() {
        let parse_line = |s: &str| parse(s.split_whitespace().map(str::to_owned).collect());
        let quick = parse_line("--quick --role agent --concurrency 4 --max-tokens 1024").unwrap();
        assert_eq!(quick.settings.repeat, 1);
        assert_eq!(quick.settings.max_tokens, 1024);
        for line in [
            "--role invalid",
            "--repeat 0",
            "--repeat 21",
            "--quick --compare",
            "--history --compare",
            "--max-tokens 0",
            "--concurrency 3",
            "--node",
        ] {
            assert!(parse_line(line).is_err(), "{line}");
        }
    }

    #[test]
    fn medians_keep_unknown_distinct_from_zero() {
        assert_eq!(median([].into_iter()), None);
        assert_eq!(median([0., 2., 1., 3.].into_iter()), Some(1.5));
        assert_eq!(median([4., 3., 2.].into_iter()), Some(3.));
    }
}
