//! Read-only screening before inference. Remote data is never evaluated as code.
use super::{bundle::Bundle, invalid, reports, tasks, viability::Request, HELP};
use crate::local;
use serde_json::{json, Value};
use std::{collections::BTreeSet, fs, io, path::Path, process::Command};

const GIB: f64 = 1073741824.;
const HUB: &str = "https://huggingface.co/";
fn repo(input: &str) -> io::Result<&str> {
    let id = input
        .strip_prefix(HUB)
        .unwrap_or(input)
        .trim_end_matches('/');
    let parts: Vec<_> = id.split('/').collect();
    if !(1..=2).contains(&parts.len())
        || parts.iter().any(|v| {
            v.is_empty()
                || v.len() > 96
                || v.contains("..")
                || v.starts_with(['.', '-'])
                || !v
                    .bytes()
                    .all(|b| b.is_ascii_alphanumeric() || b"_.-".contains(&b))
        })
    {
        return Err(invalid(
            "Usa un ID local, autor/modelo o la URL de la ficha en huggingface.co",
        ));
    }
    Ok(id)
}
fn bytes(path: &str) -> io::Result<Vec<u8>> {
    // curl supplies system TLS without adding a second TLS stack to the proxy.
    let response = Command::new("curl")
        .args([
            "--disable",
            "--fail",
            "--silent",
            "--proto",
            "=https",
            "--max-time",
            "15",
            "--max-filesize",
            "4194304",
            &format!("{HUB}{path}"),
        ])
        .output()?;
    if !response.status.success() {
        return Err(io::Error::other(
            "No se pudieron consultar los metadatos públicos en Hugging Face",
        ));
    }
    Ok(response.stdout)
}
fn fetch(path: &str) -> io::Result<Value> {
    serde_json::from_slice(&bytes(path)?).map_err(|_| invalid("Respuesta de metadatos inválida"))
}
fn metadata(id: &str) -> io::Result<Value> {
    if !id.contains('/') {
        return Err(invalid(
            "--online requiere autor/modelo o una URL de Hugging Face",
        ));
    }
    let d = fetch(&format!("api/models/{id}?blobs=true"))?;
    if d["id"] != id
        || !d["sha"]
            .as_str()
            .is_some_and(|s| s.len() == 40 && s.bytes().all(|b| b.is_ascii_hexdigit()))
    {
        return Err(invalid(
            "La identidad o revisión del repositorio no coincide",
        ));
    }
    Ok(d)
}
fn published(data: &Value) -> Vec<Value> {
    let mut scores = vec![];
    for item in data["model-index"].as_array().into_iter().flatten() {
        for result in item["results"].as_array().into_iter().flatten() {
            for metric in result["metrics"].as_array().into_iter().flatten() {
                if let Some(score) = metric["value"].as_f64() {
                    scores.push(json!({"benchmark":result["dataset"]["name"],"dataset_id":result["dataset"]["type"],"metric":metric["type"],"score":score}));
                }
            }
        }
    }
    scores
}
// Only extract numeric benchmark values. Attribution links are data, never fetched.
fn extract_scores(raw: &[u8], url: &str) -> io::Result<Vec<Value>> {
    let rows: Vec<Value> =
        serde_yaml_ng::from_slice(raw).map_err(|_| invalid("Formato de evaluación desconocido"))?;
    Ok(rows
        .into_iter()
        .filter_map(|r| {
            let dataset = r["dataset"]["id"].as_str()?;
            let task = r["dataset"]["task_id"].as_str()?;
            let score = r["value"].as_f64()?;
            Some(json!({
                "benchmark":dataset, "task":task, "score":score, "source":url,
                "attribution":r["source"]["url"].as_str(), "date":r["date"].as_str()
            }))
        })
        .collect())
}

fn hub_scores(id: &str, rev: &str, d: &Value) -> Value {
    let mut scores = vec![];
    let mut skipped = 0;
    let mut count = 0;
    for row in d["siblings"].as_array().into_iter().flatten() {
        let Some(file) = row["rfilename"]
            .as_str()
            .and_then(|f| f.strip_prefix(".eval_results/"))
        else {
            continue;
        };
        if count >= 8
            || !file.ends_with(".yaml")
            || file.contains('/')
            || repo(file).is_err()
            || !positive(&row["size"]).is_some_and(|n| n <= 262144)
        {
            skipped += 1;
            continue;
        }
        count += 1;
        let path = format!("{id}/raw/{rev}/.eval_results/{file}");
        match bytes(&path).and_then(|raw| extract_scores(&raw, &format!("{HUB}{path}"))) {
            Ok(rows) => scores.extend(rows),
            Err(_) => skipped += 1,
        }
    }
    json!({"scores":scores,"skipped_files":skipped,"verification":"not_independently_verified"})
}
fn online(id: &str, card: &mut Value) -> io::Result<()> {
    let d = metadata(id)?;
    let rev = d["sha"].as_str().unwrap();
    if card.is_null() {
        *card = json!({})
    }
    if card["revision"].is_string() && card["revision"] != rev {
        return Err(invalid(
            "La revisión cambió. Revisa la ficha antes de combinar datos de versiones distintas.",
        ));
    }
    card["revision"] = json!(rev);
    let cfg = fetch(&format!("{id}/raw/{rev}/config.json")).unwrap_or_default();
    if cfg.is_object() {
        card["config"] = cfg
    }
    card["weights_bytes"] = d["safetensors"]["totalFileSize"].clone();
    card["parameters"] = d["safetensors"]["total"].clone();
    if let Some(types) = d["safetensors"]["parameters"].as_object() {
        card["dtype"] = json!(types.keys().cloned().collect::<Vec<_>>().join("+"));
    }
    card["hub_results"] = hub_scores(id, rev, &d);
    let scores = published(&d);
    if !scores.is_empty() {
        card["publisher_scores"] = json!(scores)
    }
    if let Some(other) = card["gguf_repo"].as_str() {
        let quant = metadata(repo(other)?)?;
        if quant["sha"] != card["gguf_revision"] || quant["cardData"]["base_model"] != id {
            return Err(invalid(
                "Revisión o procedencia GGUF distinta de la referencia",
            ));
        }
        for key in ["files", "auxiliary"] {
            for (file, size) in card[key].as_object().unwrap() {
                if !quant["siblings"].as_array().is_some_and(|rows| {
                    rows.iter()
                        .any(|r| r["rfilename"] == *file && r["size"] == *size)
                }) {
                    return Err(invalid("Cambió el inventario de archivos GGUF"));
                }
            }
        }
    } else {
        // Single-file GGUF is a lower bound if projectors or other assets are required.
        let mut files = json!({});
        for r in d["siblings"].as_array().into_iter().flatten() {
            if let Some(name) = r["rfilename"].as_str().filter(|s| {
                s.ends_with(".gguf")
                    && !s.contains('/')
                    && !s.contains("-of-")
                    && !s.to_lowercase().contains("mmproj")
            }) {
                files[name] = r["size"].clone()
            }
        }
        card["files"] = files;
    }
    Ok(())
}

fn positive(v: &Value) -> Option<u64> {
    v.as_u64().filter(|n| *n > 0)
}
fn kv_bytes(cfg: &Value) -> Option<u64> {
    let layers = positive(&cfg["num_hidden_layers"])?;
    let full = if let Some(types) = cfg["layer_types"].as_array() {
        if types.len() as u64 != layers
            || !types
                .iter()
                .all(|v| matches!(v.as_str(), Some("linear_attention" | "full_attention")))
        {
            return None;
        }
        types.iter().filter(|v| **v == "full_attention").count() as u64
    } else {
        positive(&cfg["full_attention_layers"]).unwrap_or(layers)
    };
    if full == 0 || full > layers || !cfg["kv_lora_rank"].is_null() {
        return None;
    }
    let dim = positive(&cfg["head_dim"]).or_else(|| {
        let size = positive(&cfg["hidden_size"])?;
        let heads = positive(&cfg["num_attention_heads"])?;
        (size % heads == 0).then_some(size / heads)
    })?;
    full.checked_mul(positive(&cfg["num_key_value_heads"])?)?
        .checked_mul(dim)?
        .checked_mul(4)
}

struct Budget {
    requested: Option<u64>,
    kv_bits: u64,
    streamed: u64,
    limit: Option<f64>,
    ram: Option<f64>,
    available: Option<f64>,
    gpu: Option<f64>,
    reserve: Option<f64>,
    kv: Option<u64>,
    sessions: u64,
    declared: Option<u64>,
}
fn classify(budget: Option<f64>, low: f64, high: Option<f64>) -> &'static str {
    match budget {
        None => "unknown",
        Some(n) if low > n => "exceeds_budget",
        Some(n) if high.is_some_and(|h| h <= n) => "candidate",
        Some(_) if high.is_none() => "unknown",
        _ => "tight",
    }
}
impl Budget {
    fn scenario(&self, name: &str, bytes: u64, aux: Option<u64>) -> Value {
        let weights = bytes as f64 / GIB;
        let aux_gib = aux.map(|n| n as f64 / GIB);
        let resident = (bytes - self.streamed) as f64 / GIB;
        let base = resident + aux_gib.unwrap_or_default();
        let usable = self.ram.zip(self.reserve).map(|(r, s)| r - s);
        let current = self.available.zip(usable).map(|(a, b)| a.min(b));
        // Scale the FP16 payload for full attention only. Hybrid recurrent state,
        // workspaces and media buffers are not described by the KV slope.
        let contexts: Vec<_> = [2048, 4096, 8192, 16384, 32768, 65536, 131072, 262144]
            .into_iter()
            .chain(self.requested)
            .collect::<BTreeSet<_>>()
            .into_iter()
            .filter(|&n| self.declared.is_none_or(|max| n <= max))
            .map(|n| {
                let kv = self
                    .kv
                    .map(|b| b as f64 * self.kv_bits as f64 / 16. * n as f64 * self.sessions as f64 / GIB);
                let low = base + kv.unwrap_or_default() + 2.;
                let high = kv.filter(|_| aux.is_some()).map(|k| base + k + 5.);
                json!({
                    "tokens_per_session": n, "kv_gib": kv,
                    "process_low_gib": low, "process_high_gib": high,
                    "process_limit":classify(self.limit,low,high),
                    "ram": classify(usable,low,high),
                    "available_now": classify(current,low,high),
                    "gpu_resident": if self.streamed>0 {"unknown"}else{classify(self.gpu.map(|v| v-1.5),low,high)}
                })
            })
            .collect();
        json!({
            "artifact":name,"weight_bytes":bytes,"weights_gib":weights,
            "resident_weights_gib":resident,"streamed_gib":self.streamed as f64/GIB,"auxiliary_gib":aux_gib,"contexts":contexts
        })
    }
}

fn matches_local(id: &str, card: &Value) -> io::Result<BTreeSet<String>> {
    let mut names = BTreeSet::from([id.to_owned()]);
    if Path::new("config/models.yaml").exists() {
        let registry: Value = serde_yaml_ng::from_reader(fs::File::open("config/models.yaml")?)
            .map_err(io::Error::other)?;
        for (name, m) in registry["models"].as_object().into_iter().flatten() {
            if name == id
                || m["alias"] == id
                || m["source"] == id
                || card["gguf_repo"].is_string() && m["source"] == card["gguf_repo"]
            {
                names.insert(name.clone());
                if let Some(alias) = m["alias"].as_str() {
                    names.insert(alias.to_owned());
                }
            }
        }
    }
    Ok(names)
}
fn lesson_lines(path: &str, id: &str) -> io::Result<Vec<usize>> {
    let normalize = |s: &str| {
        s.chars()
            .filter(|c| c.is_ascii_alphanumeric())
            .map(|c| c.to_ascii_lowercase())
            .collect::<String>()
    };
    let needle = normalize(id.rsplit('/').next().unwrap_or(id));
    if needle.len() < 3 {
        return Err(invalid("ID demasiado corto para buscar notas"));
    }
    Ok(fs::read_to_string(path)?
        .lines()
        .enumerate()
        .filter(|(_, l)| normalize(l).contains(&needle))
        .map(|(i, _)| i + 1)
        .take(50)
        .collect())
}

fn profile(
    id: &str,
    net: bool,
    lessons: Option<&str>,
    sessions: u64,
    request: Option<Request>,
    bundle: Option<Bundle>,
) -> io::Result<Value> {
    let data: Value = serde_json::from_str(include_str!("../../../../profiles/evidence.json"))?;
    let mut card = data["models"][id].clone();
    if let Some(b) = &bundle {
        card = json!({"config":b.config});
    } else if net {
        online(id, &mut card)?
    }
    let aliases = if bundle.is_some() {
        BTreeSet::new()
    } else {
        matches_local(id, &card)?
    };
    let history = reports(20, false, false, |r| {
        super::evaluation_engine(&r.identity.engine).is_ok() && aliases.contains(&r.identity.model)
    })?;
    let local: Vec<_> = history
        .iter()
        .map(|r| {
            let max_input = r
                .samples
                .iter()
                .filter(|s| s.passed)
                .filter_map(|s| s.prompt_tokens)
                .max();
            let truncated = r
                .samples
                .iter()
                .filter(|s| s.error.as_deref() == Some("truncated"))
                .count();
            json!({
                "started_unix_ms":r.started_unix_ms,
                "identity":r.identity,"settings":r.settings,"summary":r.summary,
                "memory":r.memory,"hardware":r.hardware,
                "max_passed_prompt_tokens":max_input,"truncated_requests":truncated
            })
        })
        .collect();
    let lines = lessons.map(|p| lesson_lines(p, id)).transpose()?;
    let config = &card["config"];
    let cfg = if config["text_config"].is_object() {
        &config["text_config"]
    } else {
        config
    };
    let hw = llm_lan_server_recommend::detect();
    let (_, cpu, available) = local::system_memory();
    let catalog: Value = serde_json::from_str(include_str!("../../../../profiles/hardware.json"))?;
    let reserve = hw.memory_gib.and_then(|n| {
        catalog["profiles"]
            .as_array()?
            .iter()
            .rev()
            .find(|p| n >= p["min_memory_gib"].as_f64().unwrap_or_default())
            .or_else(|| catalog["profiles"].as_array()?.first())?["system_reserve_gib"]
            .as_f64()
    });
    let budget = Budget {
        requested: request.as_ref().map(|q| q.context),
        ram: hw.memory_gib,
        available,
        gpu: hw.gpu_free_gib,
        reserve,
        kv: positive(&cfg["kv_payload_fp16"]).or_else(|| kv_bytes(cfg)),
        kv_bits: bundle.as_ref().map_or(16, |b| b.kv_bits),
        streamed: bundle.as_ref().map_or(0, |b| b.streamed),
        limit: bundle.as_ref().and_then(|b| b.limit),
        sessions,
        declared: positive(&cfg["max_position_embeddings"]),
    };
    let mut variants = vec![];
    // Registry names are hints. File length cannot establish an artifact digest.
    let registry = Path::new("config/models.yaml");
    let mut local_files = Vec::new();
    if let Some(b) = &bundle {
        let a = &b.artifact;
        let mut row = budget.scenario(
            a["name"].as_str().unwrap(),
            a["weight_bytes"].as_u64().unwrap(),
            Some(b.resident),
        );
        row["source"] = json!("inventory");
        row["format"] = a["format"].clone();
        variants.push(row);
    } else if registry.exists() {
        for m in local::inventory(registry)?
            .into_iter()
            .filter(|m| aliases.contains(&m.name))
        {
            if let Some(bytes) = m.bytes {
                local_files.push(
                    json!({"name":m.name, "runtime":m.runtime, "weight_bytes":bytes,
                    "format":m.format,"missing_components":m.missing, "digest_verified":false}),
                );
                if card.is_null() {
                    let mut scenario = budget.scenario(&m.name, bytes, None);
                    scenario["source"] = json!("registry");
                    variants.push(scenario)
                }
            }
        }
    }
    if let Some(bytes) = positive(&card["weights_bytes"]) {
        variants.push(budget.scenario("safetensors", bytes, Some(0)));
    }
    let aux = card["auxiliary"].as_object().and_then(|files| {
        files
            .values()
            .try_fold(0u64, |sum, v| sum.checked_add(positive(v)?))
    });
    for (name, file) in card["files"].as_object().into_iter().flatten() {
        if let Some(bytes) = positive(file) {
            variants.push(budget.scenario(name, bytes, aux))
        }
    }
    let revision = card["revision"].as_str();
    let source = revision.map(|sha| format!("{HUB}{id}/tree/{sha}"));
    let quant_source = card["gguf_repo"]
        .as_str()
        .zip(card["gguf_revision"].as_str())
        .map(|(repo, sha)| format!("{HUB}{repo}/tree/{sha}"));
    let engine = card["reference"]["executable"].as_str();
    let found = engine.map(|exe| {
        std::env::var_os("PATH")
            .is_some_and(|path| std::env::split_paths(&path).any(|dir| dir.join(exe).is_file()))
    });
    let next_step = if bundle.is_some() {
        "verify_artifact_and_runtime"
    } else if revision.is_none() && id.contains('/') {
        "request_public_metadata"
    } else if card["reference"]["integration"] == "not_integrated" {
        "verify_runtime_and_protocol"
    } else {
        "verify_artifact_and_runtime"
    };
    let mut result = json!({
        "schema_version":1,"kind":"preflight","model":id,"inference_performed":false,
        "metadata":{
            "source":source,"gguf_source":quant_source,"online":net,"parameters":card["parameters"],
            "dtype":card["dtype"],"architecture":config["model_type"],"declared_context":budget.declared
        },
        "hardware":{"detected":hw,"cpu":cpu,"available_gib":available,"unified":super::unified::snapshot()},
        "assumptions":{
            "sessions":sessions,"system_reserve_gib":reserve,"runtime_range_gib":[2,5],
            "device_reserve_gib":1.5,"attention_kv_fp16_bytes_per_token":budget.kv,
            "kv_bits":budget.kv_bits,"process_limit_gib":budget.limit,
            "attention_layers":cfg["attention_layers"],
            "limitations":[if budget.streamed>0 {"ssd_streaming_assumed"}else{"resident_weights"},"kv_payload_only","linear_state_and_multimodal_buffers_unverified",
                           "no_ram_vram_pooling","declared_context_not_tested"]
        },
        "scenarios":variants,
        "runtime":{"reference":card["reference"],"binary_on_path":found,"compatibility":"unverified"},
        "local_files":local_files,"local_reports":local,"lesson_line_matches":lines,
        "external":{
            "publisher_scores":card["publisher_scores"],"hub_results":card["hub_results"],
            "independent_scores":null,"comparable_to_local_suite":false
        },
        "next_step":next_step
    });
    if let Some(mut b) = bundle {
        let host_gib = b.host as f64 / GIB;
        let available_ram = budget
            .ram
            .zip(reserve)
            .zip(available)
            .map(|((n, r), a)| (n - r).min(a));
        b.artifact["host_auxiliary_gib"] = json!(host_gib);
        b.artifact["host_budget_gib"] = json!(available_ram);
        b.artifact["host_status"] = json!(if b.host == 0 {
            "unused"
        } else {
            classify(available_ram, host_gib, Some(host_gib))
        });
        b.artifact["device_budget_gib"] = if b.artifact["device"] == "cuda" {
            json!(budget.gpu.map(|g| g - 1.5))
        } else {
            json!(available_ram)
        };
        result["metadata"]["local_source"] = if b.config.is_null() {
            Value::Null
        } else if b.artifact["format"] == "gguf" {
            json!("gguf_header")
        } else {
            json!("config.json")
        };
        if let Some(limit) = budget.limit {
            b.artifact["device_budget_gib"] = json!(available_ram.map(|ram| ram.min(limit)));
        }
        result["inventory"] = b.artifact;
    }
    if let Some(mut q) = request {
        if q.long {
            let low = q.evaluate(&result)?;
            q.context = 131_072;
            let high = q.evaluate(&result)?;
            result["viability_targets"] = json!([low, high]);
            result["next_step"] = json!("review_context_targets");
        } else {
            result["viability"] = q.evaluate(&result)?;
            result["next_step"] = result["viability"]["next_step"].clone();
        }
    }
    Ok(result)
}
fn show(v: &Value) {
    if let Ok(snapshot) =
        serde_json::from_value::<super::unified::Snapshot>(v["hardware"]["unified"].clone())
    {
        snapshot.show();
    }
    println!(
        "{} · estimación sin inferencia",
        v["model"].as_str().unwrap_or_default()
    );
    println!(
        "{} · RAM {} GiB · disponible {} GiB",
        v["hardware"]["cpu"].as_str().unwrap_or("CPU desconocida"),
        super::num(v["hardware"]["detected"]["memory_gib"].as_f64()),
        super::num(v["hardware"]["available_gib"].as_f64())
    );
    println!(
        "Pesos residentes + auxiliares + KV de {} bits + 2–5 GiB de ejecución. Reserva del sistema {} GiB.",
        v["assumptions"]["kv_bits"],v["assumptions"]["system_reserve_gib"]
    );
    if let Some(limit) = v["assumptions"]["process_limit_gib"].as_f64() {
        println!("Límite de proceso propuesto · {limit:.2} GiB");
    }
    if let Some(parts) = v["inventory"]["components"].as_array() {
        println!(
            "Arquitectura {} · contexto declarado {} · presupuesto {} GiB en {}",
            v["metadata"]["architecture"]
                .as_str()
                .unwrap_or("desconocida")
                .escape_debug(),
            v["metadata"]["declared_context"]
                .as_u64()
                .map(|n| n.to_string())
                .unwrap_or_else(|| "desconocido".into()),
            super::num(v["inventory"]["device_budget_gib"].as_f64()),
            v["inventory"]["device"].as_str().unwrap_or("—")
        );
        for p in parts {
            println!(
                "  {} · {} · {:.2} GiB · {}",
                p["role"].as_str().unwrap_or("—"),
                p["placement"].as_str().unwrap_or("—"),
                p["bytes"].as_f64().unwrap() / GIB,
                p["file"].as_str().unwrap().escape_debug()
            );
        }
        if v["inventory"]["host_status"] != "unused" {
            println!(
                "Auxiliares en RAM · {:.2} GiB de {} GiB · {}",
                v["inventory"]["host_auxiliary_gib"].as_f64().unwrap(),
                super::num(v["inventory"]["host_budget_gib"].as_f64()),
                v["inventory"]["host_status"].as_str().unwrap_or("—")
            );
        }
    }
    if let Some(targets) = v["viability_targets"].as_array() {
        println!("Escenarios estimados. Verifica la residencia real y la caché KV en el motor.");
        for target in targets {
            super::viability::show(target);
        }
    }
    if v["viability"].is_object() {
        super::viability::show(&v["viability"]);
    }
    for row in v["scenarios"].as_array().into_iter().flatten() {
        println!(
            "\n{} · {:.2} GiB de pesos · auxiliares {} GiB",
            row["artifact"].as_str().unwrap_or_default().escape_debug(),
            row["weights_gib"].as_f64().unwrap(),
            super::num(row["auxiliary_gib"].as_f64())
        );
        if row["streamed_gib"].as_f64().is_some_and(|v| v > 0.) {
            println!(
                "Hipótesis · {:.2} GiB de pesos residentes · {:.2} GiB desde SSD",
                row["resident_weights_gib"].as_f64().unwrap(),
                row["streamed_gib"].as_f64().unwrap()
            );
        }
        println!(
            "{:>8} {:>14} {:>14} {:>14} {:>14} {:>14} {:>14}",
            "Contexto", "KV GiB", "Proceso GiB", "RAM total", "Ahora", "GPU libre", "Límite"
        );
        for c in row["contexts"].as_array().into_iter().flatten() {
            let label = |k: &str| match c[k].as_str() {
                Some("candidate") => "candidato",
                Some("tight") => "ajustado",
                Some("exceeds_budget") => "excede",
                _ => "—",
            };
            println!(
                "{:>8} {:>14} {:>14} {:>14} {:>14} {:>14} {:>14}",
                c["tokens_per_session"].to_string(),
                c["kv_gib"]
                    .as_f64()
                    .map(|v| format!("{v:.3}"))
                    .unwrap_or_else(|| "—".into()),
                format!(
                    "{}–{}",
                    super::num(c["process_low_gib"].as_f64()),
                    super::num(c["process_high_gib"].as_f64())
                ),
                label("ram"),
                label("available_now"),
                label("gpu_resident"),
                label("process_limit")
            );
        }
    }
    if v["scenarios"] == json!([]) {
        println!("Sin presupuesto verificable. Para consultar una ficha pública usa --profile autor/modelo --online.")
    }
    if let Some(engine) = v["runtime"]["reference"]["engine"].as_str() {
        println!("Ruta publicada: {engine}. Sin integración verificada para este modelo.")
    }
    println!(
        "Informes locales coincidentes: {}",
        v["local_reports"].as_array().unwrap().len()
    );
    for r in v["local_reports"].as_array().unwrap() {
        println!(
            "{} · {} · {}",
            r["started_unix_ms"], r["identity"]["engine"], r["identity"]["model"]
        );
    }
    if let Some(lines) = v["lesson_line_matches"].as_array() {
        println!(
            "Líneas de notas relacionadas: {}",
            Value::Array(lines.clone())
        )
    }
    for s in v["external"]["publisher_scores"]
        .as_array()
        .into_iter()
        .flatten()
    {
        println!("Referencia del autor · {} · {}", s["benchmark"], s["score"])
    }
    for s in v["external"]["hub_results"]["scores"]
        .as_array()
        .into_iter()
        .flatten()
    {
        println!(
            "Referencia en Hub · {} · {} · {}",
            s["benchmark"], s["task"], s["score"]
        )
    }
    if let Some(url) = v["metadata"]["source"].as_str() {
        println!("{url}")
    }
    println!(
        "Los límites son estimaciones. La compatibilidad y el contexto real requieren validación."
    );
}
pub fn run(args: Vec<String>) -> io::Result<()> {
    let (mut target, mut lessons, mut sessions) = (None, None, 1);
    let (mut list, mut net, mut json_out) = (false, false, false);
    let mut sources = Vec::new();
    let mut options = std::collections::BTreeMap::new();
    let mut args = args.into_iter();
    while let Some(arg) = args.next() {
        let mut value = || args.next().ok_or_else(|| invalid(HELP));
        match arg.as_str() {
            "--profile" if target.is_none() => target = Some(value()?),
            "--path" => {
                sources.push("--path".into());
                sources.push(value()?);
            }
            "--hf-cache" => sources.push(arg),
            "--lessons" => lessons = Some(value()?),
            "--concurrency" => sessions = value()?.parse().map_err(|_| invalid(HELP))?,
            "--expert-memory-mib"
            | "--embedding-cache-mib"
            | "--memory-limit-gib"
            | "--kv-type"
            | "--aux"
            | "--ram-aux"
            | "--engine"
            | "--variant"
            | "--task"
            | "--context"
            | "--device" => {
                let v = value()?;
                if v.starts_with("--") || options.insert(arg, v).is_some() {
                    return Err(invalid(HELP));
                }
            }
            "--online" => net = true,
            "--json" => json_out = true,
            "--list" => list = true,
            _ => return Err(invalid(HELP)),
        }
    }
    if !matches!(sessions, 1 | 2 | 4) {
        return Err(invalid(HELP));
    }
    if list {
        if !sources.is_empty()
            || !options.is_empty()
            || target.is_some()
            || net
            || lessons.is_some()
            || sessions != 1
        {
            return Err(invalid(HELP));
        }
        let inventory: Vec<_> = tasks::suite()
            .iter()
            .map(|t| json!({"role":t.role,"id":t.id,"prompt":t.prompt}))
            .collect();
        if json_out {
            println!(
                "{}",
                json!({
                    "schema_version":1,"suite_version":tasks::VERSION,"usage":HELP,
                    "long_context":{"windows":[65536,131072],"calibration_requests":2,"phases":["fresh","replay","middle","end","recall"],"transport":"sse","min_input_fraction":0.95,"default_rounds":1},
                    "tasks":inventory,"grading":"exact_json","executes_model_code":false,
                    "history_dir":super::DIR,"external_access":"only_with_--online",
                    "read_only":["--profile","--list","--history","--compare"],
                    "measurement_requires":"running_proxy_and_model",
                    "bundled_profiles":serde_json::from_str::<Value>(
                        include_str!("../../../../profiles/evidence.json")
                    )?["models"].as_object().unwrap().keys().collect::<Vec<_>>()
                })
            )
        } else {
            println!("{HELP}");
            for task in tasks::suite() {
                println!("{} · {} · {}", task.role, task.id, task.prompt)
            }
        }
        return Ok(());
    }
    let target = target.ok_or_else(|| invalid(HELP))?;
    if !sources.is_empty() && net {
        return Err(invalid("El inventario local no admite --online."));
    }
    let id = if sources.is_empty() {
        repo(&target)?
    } else {
        target.as_str()
    };
    let bundle = Bundle::resolve(sources, id, &mut options)?;
    let result = profile(
        id,
        net,
        lessons.as_deref(),
        sessions,
        Request::parse(options)?,
        bundle,
    )?;
    if json_out {
        println!("{result}")
    } else {
        show(&result)
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn only_model_cards() {
        for bad in [
            "https://example.org/x",
            "../x",
            "a/b/resolve/main/model.gguf",
            "a?secret=x",
            "a/%2f",
            "a/..",
            "-o",
            "https://huggingface.co/",
        ] {
            assert!(repo(bad).is_err())
        }
        assert_eq!(repo("https://huggingface.co/a/model/").unwrap(), "a/model")
    }
    #[test]
    fn extract_only_public_metrics() {
        let scores = extract_scores(
            b"- dataset: {id: org/test, task_id: default}\n  value: 0.5\n  verifyToken: private\n",
            "fixture",
        )
        .unwrap();
        assert_eq!(scores[0]["score"], 0.5);
        assert!(!serde_json::to_string(&scores).unwrap().contains("private"));
    }
    #[test]
    fn attention_only() {
        let cfg = json!({"num_hidden_layers":2,"layer_types":["full_attention","linear_attention"],"num_key_value_heads":2,"head_dim":256});
        assert_eq!(kv_bytes(&cfg), Some(2048));
        assert_eq!(kv_bytes(&json!({})), None);
        assert_eq!(classify(Some(10.), 5., None), "unknown");
        assert_eq!(classify(Some(6.), 5., Some(7.)), "tight");
    }
}
