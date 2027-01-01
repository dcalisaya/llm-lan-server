//! Offline inventory. Read bounded metadata, never execute repository code.
use serde::Serialize;
use serde_json::{json, Value};
use std::{
    collections::{BTreeMap, BTreeSet},
    env, fs,
    io::{self, Read},
    path::{Path, PathBuf},
};

const HELP: &str = "llm-lan models discover [--path DIR]... [--hf-cache] [--json]
llm-lan models inspect FILTRO [--path DIR]... [--hf-cache] [--json]
Sin opciones de origen se consulta models/. El filtro busca en el nombre y la ruta relativa.";
const LIMIT: u64 = 32 * 1024 * 1024;
#[derive(Serialize)]
struct Part {
    file: String,
    role: &'static str,
    format: String,
    bytes: u64,
    header: &'static str,
}
#[derive(Serialize)]
struct Group {
    #[serde(skip)]
    config: std::sync::Arc<Value>,
    #[serde(skip)]
    gguf: Option<PathBuf>,
    root: usize,
    name: String,
    directory: String,
    repository: Option<String>,
    revision: Option<String>,
    architecture: Option<String>,
    quantization: Option<String>,
    state: &'static str,
    weight_bytes: u64,
    auxiliary_bytes: u64,
    components: Vec<Part>,
    issues: Vec<String>,
}
#[derive(Default)]
struct Scan {
    groups: Vec<Group>,
    skipped: usize,
}
struct Root {
    index: usize,
    dir: PathBuf,
    hub: bool,
}
fn metadata(path: &Path) -> Option<Value> {
    let meta = path.metadata().ok()?;
    if !meta.is_file() || meta.len() > LIMIT {
        return None;
    }
    serde_json::from_reader(fs::File::open(path).ok()?.take(LIMIT)).ok()
}
fn label(path: &Path) -> String {
    path.file_name()
        .unwrap_or_default()
        .to_string_lossy()
        .into_owned()
}
fn role(name: &str) -> &'static str {
    let n = name.to_ascii_lowercase();
    if matches!(n.as_str(), "voices" | "embeddings") {
        "embedding"
    } else if n.starts_with("mmproj") || n.contains("projector") {
        "projector"
    } else if n.contains("-ple-") {
        "ple"
    } else if n.ends_with("-vision.strata") {
        "vision"
    } else if n.ends_with("-mtp.strata") {
        "mtp"
    } else if n.contains("dflash") || n.contains("draft") || n.ends_with("-assistant") {
        "draft"
    } else if n.starts_with("adapter_model.") {
        "adapter"
    } else {
        "weights"
    }
}
// FITQ v1 embeds JSON before its tensors. Skip the tensor map entirely.
fn fitq_rate(path: &Path) -> Option<String> {
    #[derive(serde::Deserialize)]
    struct Info {
        meta: Meta,
    }
    #[derive(serde::Deserialize)]
    struct Meta {
        code: Code,
    }
    #[derive(serde::Deserialize)]
    struct Code {
        rate: f64,
    }
    let mut f = fs::File::open(path).ok()?;
    let mut prefix = [0; 16];
    f.read_exact(&mut prefix).ok()?;
    let len = u64::from_le_bytes(prefix[8..].try_into().ok()?);
    if prefix[4..8] != 1u32.to_le_bytes() || len > LIMIT {
        return None;
    }
    let mut bytes = vec![];
    f.take(len).read_to_end(&mut bytes).ok()?;
    let info: Info = serde_json::from_slice(&bytes).ok()?;
    Some(format!("{} bpw", info.meta.code.rate))
}
fn header(path: &Path, fmt: &str, size: u64) -> &'static str {
    let mut b = [0u8; 16];
    if fs::File::open(path)
        .and_then(|mut f| f.read_exact(&mut b))
        .is_err()
    {
        return "unreadable";
    }
    let ok = match fmt {
        "gguf" => b.starts_with(b"GGUF"),
        "strata" => b.starts_with(b"STRATA\0"),
        "fitq" => {
            b.starts_with(b"FITQ") && u64::from_le_bytes(b[8..16].try_into().unwrap()) <= size - 16
        }
        "safetensors" => b[8] == b'{' && u64::from_le_bytes(b[..8].try_into().unwrap()) <= size - 8,
        _ => return "unchecked",
    };
    if ok {
        "recognized"
    } else {
        "invalid"
    }
}
fn part(path: &Path, dir: &Path, kind: &'static str) -> Part {
    let fmt = path
        .extension()
        .unwrap_or_default()
        .to_string_lossy()
        .to_ascii_lowercase();
    let bytes = path.metadata().map(|m| m.len()).unwrap_or(0);
    Part {
        file: path
            .strip_prefix(dir)
            .unwrap()
            .to_string_lossy()
            .into_owned(),
        role: kind,
        header: header(path, &fmt, bytes),
        bytes,
        format: fmt,
    }
}
fn normalize(s: &str) -> String {
    s.chars()
        .filter(|c| c.is_alphanumeric())
        .flat_map(char::to_lowercase)
        .collect()
}
fn is_shard(s: &str) -> bool {
    s.rsplit_once("-of-").is_some_and(|(a, b)| {
        a.rsplit('-')
            .next()
            .is_some_and(|n| n.parse::<u32>().is_ok())
            && b.split('.')
                .next()
                .is_some_and(|n| n.parse::<u32>().is_ok())
    })
}
impl Scan {
    fn walk(&mut self, root: &Root, dir: &Path, depth: usize) {
        if depth > 16 {
            self.skipped += 1;
            return;
        }
        let Ok(entries) = fs::read_dir(dir) else {
            self.skipped += 1;
            return;
        };
        let rel = dir.strip_prefix(&root.dir).unwrap();
        let mut dirs = vec![];
        let mut files = BTreeMap::new();
        for entry in entries {
            let Ok(e) = entry else {
                self.skipped += 1;
                continue;
            };
            let path = e.path();
            let name = label(&path);
            if name.starts_with('.')
                || matches!(
                    name.as_str(),
                    "node_modules" | "__pycache__" | "venv" | "site-packages"
                )
            {
                continue;
            }
            let Ok(t) = e.file_type() else {
                self.skipped += 1;
                continue;
            };
            if t.is_dir() {
                if root.hub
                    && ((depth == 0 && !name.starts_with("models--"))
                        || (depth == 1 && name != "snapshots"))
                {
                    continue;
                }
                dirs.push(path);
                continue;
            }
            if t.is_symlink() {
                let valid = path
                    .canonicalize()
                    .is_ok_and(|p| p.starts_with(&root.dir) && p.is_file());
                if !valid {
                    self.skipped += 1;
                    continue;
                }
            } else if !t.is_file() {
                continue;
            }
            if root.hub && depth < 3 {
                continue;
            }
            if !matches!(
                path.extension().and_then(|v| v.to_str()),
                Some(
                    "gguf"
                        | "safetensors"
                        | "fitq"
                        | "strata"
                        | "onnx"
                        | "pt"
                        | "pth"
                        | "bin"
                        | "npz"
                )
            ) && name != "config.json"
                && !name.ends_with(".safetensors.index.json")
            {
                continue;
            }
            files.insert(name, path);
        }
        dirs.sort();
        let before_children = self.groups.len();
        let mut children = vec![];
        for child in dirs {
            let start = self.groups.len();
            self.walk(root, &child, depth + 1);
            if matches!(label(&child).as_str(), "draft" | "dflash" | "drafter")
                && self.groups.len() == start + 1
                && self.groups[start].directory
                    == child.strip_prefix(&root.dir).unwrap().to_string_lossy()
            {
                children.push(self.groups.pop().unwrap());
            }
        }
        let config_file = files.remove("config.json");
        let config = config_file
            .as_deref()
            .and_then(metadata)
            .unwrap_or_default();
        let config = std::sync::Arc::new(config);
        let invalid_config = config_file.is_some() && !config.is_object();
        let (repo, rev) = if root.hub && depth >= 3 {
            let mut parts = rel.iter();
            (
                Some(
                    parts
                        .next()
                        .unwrap()
                        .to_string_lossy()
                        .trim_start_matches("models--")
                        .replace("--", "/"),
                ),
                Some(parts.nth(1).unwrap().to_string_lossy().into_owned()),
            )
        } else {
            (None, None)
        };
        let dirname = if root.hub && depth == 3 {
            repo.clone().unwrap()
        } else {
            label(dir)
        };
        let default_role = role(&dirname);
        let group = |name: String| Group {
            config: config.clone(),
            gguf: None,
            root: root.index,
            name,
            directory: rel.to_string_lossy().into_owned(),
            repository: repo.clone(),
            revision: rev.clone(),
            architecture: config["model_type"].as_str().map(str::to_owned),
            quantization: config["quantization_config"]["quant_method"]
                .as_str()
                .map(str::to_owned)
                .or_else(|| {
                    config["quantization"]["bits"]
                        .as_u64()
                        .map(|bits| format!("{bits}-bit"))
                }),
            state: "unverified",
            weight_bytes: 0,
            auxiliary_bytes: 0,
            components: vec![],
            issues: if invalid_config {
                vec!["invalid_config".into()]
            } else {
                vec![]
            },
        };
        let mut mains = vec![];
        let mut aux = vec![];
        let mut referenced = BTreeSet::new();
        for (index, path) in files
            .iter()
            .filter(|(n, _)| n.ends_with(".safetensors.index.json"))
        {
            let mut g = group(format!("{dirname}/{index}"));
            let data = metadata(path).unwrap_or_default();
            let mut names = BTreeSet::new();
            for v in data["weight_map"]
                .as_object()
                .into_iter()
                .flat_map(|m| m.values())
            {
                if let Some(s) = v
                    .as_str()
                    .filter(|s| s.ends_with(".safetensors") && !s.contains('/'))
                {
                    names.insert(s);
                } else if g.issues.is_empty() {
                    g.issues.push("invalid_index_entry".into());
                }
            }
            if names.is_empty() {
                g.issues.push("invalid_index".into())
            }
            for n in names {
                referenced.insert(n.to_owned());
                if let Some(p) = files.get(n) {
                    g.components.push(part(p, dir, default_role))
                } else {
                    g.issues.push(format!("missing:{n}"))
                }
            }
            mains.push(g);
        }
        for (n, p) in files {
            if referenced.contains(&n) || n.ends_with(".json") {
                continue;
            }
            let kind = if role(&n) == "weights" {
                default_role
            } else {
                role(&n)
            };
            let component = part(&p, dir, kind);
            if kind != "weights" {
                aux.push(component);
                continue;
            }
            let mut g = group(if n.starts_with("model.") {
                format!("{dirname}/{n}")
            } else {
                n.clone()
            });
            if component.format == "fitq" && component.header == "recognized" {
                g.quantization = fitq_rate(&p);
            }
            if component.format == "gguf" {
                g.gguf = Some(p.clone());
            }
            if is_shard(&n) {
                g.issues.push("unindexed_shard".into())
            }
            if component.header == "unchecked" {
                g.issues.push("unverified_container".into())
            }
            g.components.push(component);
            mains.push(g);
        }
        if mains.is_empty()
            && (!aux.is_empty()
                || (root.hub
                    && depth == 3
                    && self.groups.len() == before_children
                    && children.is_empty()))
        {
            mains.push(group(dirname.clone()))
        }
        if mains.len() == 1 {
            for child in children {
                mains[0].issues.extend(child.issues);
                for mut p in child.components {
                    let child_dir = Path::new(&child.directory)
                        .file_name()
                        .unwrap()
                        .to_string_lossy();
                    p.file = format!("{child_dir}/{}", p.file);
                    p.role = "draft";
                    aux.push(p);
                }
            }
            mains[0].components.extend(aux);
        } else {
            self.groups.extend(children);
            if !aux.is_empty() {
                let mut g = group(dirname);
                g.components = aux;
                g.issues.push("ambiguous_association".into());
                mains.push(g);
            }
        }
        self.groups.extend(mains);
    }
}
pub fn run(args: Vec<String>) -> io::Result<()> {
    let invalid = || io::Error::new(io::ErrorKind::InvalidInput, HELP);
    let mut args = args.into_iter();
    let filter = match args.next().as_deref() {
        Some("--help" | "-h") => {
            println!("{HELP}");
            return Ok(());
        }
        Some("inspect") => {
            let f = normalize(
                &args
                    .next()
                    .filter(|v| !v.starts_with("--"))
                    .ok_or_else(invalid)?,
            );
            if f.is_empty() {
                return Err(invalid());
            }
            Some(f)
        }
        Some("discover") => None,
        _ => return Err(invalid()),
    };
    let mut paths = vec![];
    let mut machine = false;
    parse_sources(&mut args, &mut paths, &mut machine)?;
    let (roots, scan) = scan(paths, filter.clone())?;
    if machine {
        println!(
            "{}",
            json!({"schema_version":1,"roots":roots,"skipped":scan.skipped,"artifacts":scan.groups})
        );
    } else {
        println!(
            "{} conjuntos · {} entradas omitidas · tamaños en disco, sin inferencia",
            scan.groups.len(),
            scan.skipped
        );
        for g in scan.groups {
            println!(
                "{} · {} · {:.2} GiB + {:.2} GiB auxiliares · {}",
                g.name.escape_debug(),
                g.state,
                g.weight_bytes as f64 / 1073741824.,
                g.auxiliary_bytes as f64 / 1073741824.,
                g.quantization.as_deref().unwrap_or("—").escape_debug()
            );
            if filter.is_some() {
                println!(
                    "  {} · {}",
                    g.directory.escape_debug(),
                    g.architecture.as_deref().unwrap_or("—").escape_debug()
                );
                for p in g.components {
                    println!(
                        "  {} · {} · {:.2} GiB · {}",
                        p.role,
                        p.format,
                        p.bytes as f64 / 1073741824.,
                        p.file.escape_debug()
                    )
                }
                for e in g.issues {
                    println!("  {}", e.escape_debug())
                }
            }
        }
    }
    Ok(())
}
fn parse_sources(
    args: &mut impl Iterator<Item = String>,
    paths: &mut Vec<(PathBuf, bool)>,
    machine: &mut bool,
) -> io::Result<()> {
    while let Some(flag) = args.next() {
        match flag.as_str() {
            "--json" => *machine = true,
            "--path" => paths.push((
                PathBuf::from(
                    args.next()
                        .filter(|v| !v.starts_with("--"))
                        .ok_or_else(|| io::Error::other(HELP))?,
                ),
                false,
            )),
            "--hf-cache" => {
                let path = env::var_os("HF_HUB_CACHE")
                    .map(PathBuf::from)
                    .or_else(|| env::var_os("HF_HOME").map(|v| PathBuf::from(v).join("hub")))
                    .or_else(|| {
                        env::var_os("HOME").map(|v| PathBuf::from(v).join(".cache/huggingface/hub"))
                    })
                    .ok_or_else(|| io::Error::other(HELP))?;
                paths.push((path, true));
            }
            _ => return Err(io::Error::other(HELP)),
        }
    }
    Ok(())
}

fn scan(
    mut paths: Vec<(PathBuf, bool)>,
    filter: Option<String>,
) -> io::Result<(Vec<&'static str>, Scan)> {
    let invalid = || io::Error::new(io::ErrorKind::InvalidInput, HELP);
    if paths.is_empty() {
        paths.push((PathBuf::from("models"), false))
    }
    let mut scan = Scan::default();
    let mut roots = vec![];
    let mut seen = BTreeSet::new();
    for (path, hub) in paths {
        let dir = path.canonicalize().map_err(|_| {
            io::Error::other(format!("Directorio no disponible: {}", path.display()))
        })?;
        if !dir.is_dir() {
            return Err(invalid());
        }
        if !seen.insert(dir.clone()) {
            continue;
        }
        roots.push(if hub { "hf_cache" } else { "directory" });
        let root = Root {
            dir,
            index: roots.len() - 1,
            hub,
        };
        scan.walk(&root, &root.dir, 0);
    }
    scan.groups.retain(|g| {
        filter
            .as_ref()
            .is_none_or(|q| normalize(&format!("{}/{}", g.directory, g.name)).contains(q))
    });
    for g in &mut scan.groups {
        for p in &g.components {
            if p.role == "weights" {
                g.weight_bytes += p.bytes
            } else {
                g.auxiliary_bytes += p.bytes
            }
            if matches!(p.header, "invalid" | "unreadable") {
                g.issues.push(format!("{}:{}", p.header, p.file))
            }
        }
        g.state = if !g.issues.is_empty() {
            "needs_review"
        } else if g.components.is_empty() {
            "metadata_only"
        } else if g.weight_bytes == 0 {
            "auxiliary_only"
        } else {
            "unverified"
        };
    }
    Ok((roots, scan))
}

pub(crate) fn select(
    sources: Vec<String>,
    query: &str,
    variant: Option<&str>,
) -> io::Result<(Value, Value)> {
    let mut paths = vec![];
    parse_sources(&mut sources.into_iter(), &mut paths, &mut false)?;
    let filter = normalize(query);
    if filter.is_empty() {
        return Err(io::Error::other(HELP));
    }
    let (roots, scan) = scan(paths, Some(filter))?;
    let mut matches = scan
        .groups
        .into_iter()
        .filter(|g| variant.is_none_or(|v| v == g.name));
    let group = matches.next().ok_or_else(|| {
        io::Error::other("Sin coincidencias. Revisa models inspect con los mismos orígenes.")
    })?;
    if matches.next().is_some() {
        return Err(io::Error::other(
            "Hay varias coincidencias. Precisa --variant o el directorio con models inspect.",
        ));
    }
    if group.state != "unverified" {
        return Err(io::Error::other(format!(
            "Conjunto no evaluable ({}). Revisa pesos, fragmentos y auxiliares en models inspect.",
            group.state
        )));
    }
    let mut artifact = serde_json::to_value(&group)?;
    artifact["origin"] = json!(roots[group.root]);
    artifact["skipped"] = json!(scan.skipped);
    let mut config = (*group.config).clone();
    if let Some(file) = group.gguf {
        config = super::gguf::config(&file).unwrap_or_default();
    }
    Ok((artifact, config))
}
