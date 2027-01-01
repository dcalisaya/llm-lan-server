//! Conservative screening of one deployment. Never launch a candidate.
use super::{invalid, tasks::ROLES, HELP};
use serde_json::{json, Value};
use std::{collections::BTreeMap, io};

pub(super) struct Request {
    engine: String,
    variant: String,
    task: String,
    device: String,
    pub context: u64,
    pub long: bool,
}

impl Request {
    pub fn parse(mut args: BTreeMap<String, String>) -> io::Result<Option<Self>> {
        if args.is_empty() {
            return Ok(None);
        }
        let mut take = |key: &str| {
            args.remove(key)
                .filter(|v| !v.is_empty() && v.len() <= 255 && !v.chars().any(char::is_control))
                .ok_or_else(|| invalid(HELP))
        };
        let engine = take("--engine")?;
        super::evaluation_engine(&engine)?;
        let variant = take("--variant")?;
        let task = take("--task")?;
        let device = args.remove("--device").unwrap_or_else(|| "ram".into());
        let raw = args
            .get("--context")
            .map_or("4096", String::as_str)
            .to_ascii_lowercase();
        let long = raw == "long";
        let context = match raw.as_str() {
            "long" | "64k" => 65_536,
            "128k" => 131_072,
            _ => raw.parse::<u64>().map_err(|_| invalid(HELP))?,
        };
        if !engine
            .bytes()
            .all(|b| b.is_ascii_alphanumeric() || b"._-".contains(&b))
            || !engine.as_bytes()[0].is_ascii_alphanumeric()
            || !(ROLES.contains(&task.as_str()) || matches!(task.as_str(), "voice" | "vision"))
            || !matches!(device.as_str(), "ram" | "cuda")
            || context == 0
        {
            return Err(invalid(HELP));
        }
        Ok(Some(Self {
            engine,
            variant,
            task,
            device,
            context,
            long,
        }))
    }

    pub fn evaluate(&self, p: &Value) -> io::Result<Value> {
        let row=p["scenarios"].as_array().unwrap().iter().find(|r|r["artifact"]==self.variant)
            .ok_or_else(||invalid("Variante sin presupuesto. Consulta los nombres exactos en scenarios[].artifact con --profile --json."))?;
        let local = p["local_files"]
            .as_array()
            .unwrap()
            .iter()
            .find(|r| row["source"] == "registry" && r["name"] == self.variant);
        let format = match local {
            Some(file) => file["format"].as_str(),
            None if row["source"] == "inventory" => row["format"].as_str(),
            None if self.variant == "safetensors" => Some("safetensors"),
            None if self.variant.ends_with(".gguf") => Some("gguf"),
            _ => None,
        };
        let binary = match self.engine.as_str() {
            "llama.cpp" => "llama-server",
            "llama.cpp-omni" => "llama-omni-server",
            other => other,
        };
        let detected = crate::discovery::binaries(&[binary])
            .iter()
            .any(|b| b["binary"] == binary && b["state"] == "detected");
        self.assess(p, row, local, format, binary, detected)
    }

    fn assess(
        &self,
        p: &Value,
        row: &Value,
        local: Option<&Value>,
        format: Option<&str>,
        binary: &str,
        detected: bool,
    ) -> io::Result<Value> {
        let mut blockers = vec![];
        let mut checks = vec![];
        let streaming = row["streamed_gib"].as_f64().is_some_and(|n| n > 0.);
        if streaming {
            checks.push("ssd_streaming_unverified");
        }
        if p["assumptions"]["kv_bits"].as_u64().is_some_and(|n| n < 16) {
            checks.push("kv_precision_unverified");
        }
        if p["inventory"].is_object() {
            checks.push("placement_unverified");
            match p["inventory"]["host_status"].as_str() {
                Some("exceeds_budget") => blockers.push("host_budget_exceeded"),
                Some("unknown") => checks.push("host_memory_unknown"),
                _ => {}
            }
        }
        if !detected {
            checks.push("binary_not_detected");
        }
        if local.is_some_and(|f| {
            f["missing_components"]
                .as_array()
                .is_some_and(|a| !a.is_empty())
        }) {
            blockers.push("missing_components");
        }
        match (self.engine.as_str(), format) {
            ("llama.cpp" | "llama.cpp-omni", Some("safetensors" | "fitq" | "strata")) => {
                blockers.push("requires_gguf")
            }
            ("llama.cpp" | "llama.cpp-omni", Some("gguf")) => {}
            _ => checks.push("format_unverified"),
        }
        if self.engine != "llama.cpp" {
            checks.push("runtime_integration_unverified");
        }
        if !ROLES.contains(&self.task.as_str()) {
            checks.push("modality_unverified");
        }
        if p["metadata"]["architecture"].is_null()
            || p["runtime"]["reference"]["engine"]
                .as_str()
                .is_some_and(|s| s != self.engine)
        {
            checks.push("architecture_unverified");
        }
        match p["metadata"]["declared_context"].as_u64() {
            Some(n) if self.context > n => blockers.push("above_declared_context"),
            None => checks.push("context_limit_unknown"),
            _ => {}
        }
        let platform = &p["hardware"]["detected"]["platform"];
        if (self.device == "cuda" && platform.as_str().is_some_and(|v| v.starts_with("macos")))
            || (self.engine == "splash"
                && (self.device == "cuda"
                    || platform
                        .as_str()
                        .is_some_and(|v| v.starts_with("linux") || v == "macos")))
        {
            blockers.push("platform_device_mismatch");
        }
        let estimate = row["contexts"]
            .as_array()
            .unwrap()
            .iter()
            .find(|c| c["tokens_per_session"] == self.context);
        let key = if self.device == "cuda" {
            "gpu_resident"
        } else {
            "available_now"
        };
        let memory = estimate.and_then(|c| c[key].as_str()).unwrap_or("unknown");
        match estimate.and_then(|c| c["process_limit"].as_str()) {
            Some("exceeds_budget") => blockers.push("process_limit_exceeded"),
            Some("tight") => checks.push("process_limit_tight"),
            _ => {}
        }
        let apple = platform == "macos-apple-silicon" && self.device == "ram";
        let pressure = p["hardware"]["unified"]["pressure"].as_str();
        let ram = estimate.and_then(|c| c["ram"].as_str());
        let probe = apple
            && memory == "exceeds_budget"
            && pressure == Some("normal")
            && matches!(ram, Some("candidate" | "tight"));
        if apple {
            match pressure {
                Some("warning" | "critical") => blockers.push("memory_pressure_high"),
                Some("normal") => {}
                _ => checks.push("memory_pressure_unknown"),
            }
        }
        match memory {
            "exceeds_budget" if probe => checks.push("reclaimable_memory_unverified"),
            "exceeds_budget" => blockers.push("resident_budget_exceeded"),
            "tight" => checks.push("memory_tight"),
            "candidate" => {}
            _ => checks.push("memory_unknown"),
        }
        let (decision, next) = if !blockers.is_empty() {
            ("blocked", "revise_configuration")
        } else if probe {
            ("needs_evidence", "monitor_unified_memory")
        } else if !checks.is_empty() {
            ("needs_evidence", "verify_requirements")
        } else {
            ("candidate", "verify_artifact_and_runtime")
        };
        Ok(json!({
            "schema_version":1,"memory_scope":if streaming{"partial_ssd"}else{"resident_selected_weights"},"engine":self.engine,"binary":binary,"binary_detected":detected,
            "variant":self.variant,"format":format,"task":self.task,"device":self.device,
            "tokens_per_session":self.context,"sessions":p["assumptions"]["sessions"],
            "memory":memory,"estimate":estimate,"decision":decision,"blockers":blockers,
            "checks":checks,"next_step":next,"compatibility":"unverified"
        }))
    }
}

pub(super) fn show(v: &Value) {
    println!(
        "{} · {} · {} · {} × {} tokens · {}",
        v["engine"], v["variant"], v["task"], v["sessions"], v["tokens_per_session"], v["device"]
    );
    println!(
        "Viabilidad estimada · {}",
        match v["decision"].as_str() {
            Some("blocked") => "configuración bloqueada",
            Some("candidate") => "candidata a prueba",
            _ => "faltan datos",
        }
    );
    for code in ["blockers", "checks"]
        .iter()
        .flat_map(|k| v[*k].as_array().unwrap())
    {
        println!(
            "  - {}",
            match code.as_str().unwrap() {
                "memory_pressure_high" => "Presión elevada o crítica. Espera o reduce la residencia antes de medir.",
                "memory_pressure_unknown" => "Falta comprobar la presión de memoria del sistema.",
                "reclaimable_memory_unverified" => "El mínimo supera la disponibilidad actual. Verifica los requisitos y prueba con presión y swap monitorizados. Reduce la residencia si sube la presión.",
                "ssd_streaming_unverified" =>
                    "Comprueba la lectura desde SSD, los búferes y la latencia.",
                "kv_precision_unverified" =>
                    "Verifica la precisión KV y el coste de escalas y alineación.",
                "process_limit_exceeded" =>
                    "El mínimo estimado supera el límite de proceso propuesto.",
                "process_limit_tight" => "El intervalo estimado cruza el límite del proceso.",
                "placement_unverified" =>
                    "Verifica la selección y ubicación de los componentes con el motor.",
                "host_budget_exceeded" =>
                    "Los auxiliares en RAM exceden el presupuesto del sistema.",
                "host_memory_unknown" => "Falta verificar el presupuesto de RAM para auxiliares.",
                "binary_not_detected" => "Ejecutable sin detectar en las rutas consultadas.",
                "missing_components" => "Faltan componentes locales.",
                "requires_gguf" => "La carga directa requiere GGUF.",
                "format_unverified" => "Verifica el formato admitido por el motor.",
                "runtime_integration_unverified" => "Verifica la integración del motor.",
                "modality_unverified" =>
                    "Verifica la modalidad y el protocolo fuera de la batería de texto.",
                "architecture_unverified" => "Verifica la arquitectura del modelo con este motor.",
                "above_declared_context" => "El contexto supera el máximo declarado.",
                "context_limit_unknown" => "Se desconoce el máximo de contexto.",
                "platform_device_mismatch" =>
                    "Revisa la combinación de plataforma, motor y dispositivo.",
                "resident_budget_exceeded" =>
                    "La estimación mínima excede la memoria disponible para carga residente.",
                "memory_tight" => "El margen depende del consumo real del motor.",
                _ => "Presupuesto de memoria incompleto.",
            }
        );
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    fn assessment(task: &str, format: &str, device: &str) -> Value {
        let request = Request {
            task: task.into(),
            engine: "llama.cpp".into(),
            variant: "demo".into(),
            device: device.into(),
            context: 4096,
            long: false,
        };
        let p = json!({"hardware":{"detected":{"platform":"linux"}},"metadata":{"architecture":"llama","declared_context":8192}});
        let row = json!({"contexts":[{"tokens_per_session":4096,"available_now":"candidate","gpu_resident":"exceeds_budget"}]});
        request
            .assess(&p, &row, None, Some(format), "llama-server", true)
            .unwrap()
    }

    #[test]
    fn apple_pressure_only_relaxes_the_current_snapshot() {
        let request = Request {
            task: "coding".into(),
            engine: "llama.cpp".into(),
            variant: "demo".into(),
            device: "ram".into(),
            context: 4096,
            long: false,
        };
        let mut p = json!({"hardware":{"detected":{"platform":"macos-apple-silicon"},
            "unified":{"pressure":"normal","swap_used_mib":6000}},
            "metadata":{"architecture":"llama","declared_context":8192}});
        let mut row = json!({"contexts":[{"tokens_per_session":4096,"ram":"candidate",
            "available_now":"exceeds_budget","process_limit":"candidate"}]});
        let check = |p: &Value, row: &Value| {
            request
                .assess(p, row, None, Some("gguf"), "llama-server", true)
                .unwrap()
        };
        let result = check(&p, &row);
        assert_eq!(result["decision"], "needs_evidence");
        assert_eq!(result["next_step"], "monitor_unified_memory");
        assert_eq!(result["memory"], "exceeds_budget");
        for key in ["ram", "process_limit"] {
            row["contexts"][0][key] = json!("exceeds_budget");
            assert_eq!(check(&p, &row)["decision"], "blocked");
            row["contexts"][0][key] = json!("candidate");
        }
        p["hardware"]["detected"]["platform"] = json!("linux-x86_64");
        assert_eq!(check(&p, &row)["decision"], "blocked");
        p["hardware"]["detected"]["platform"] = json!("macos-apple-silicon");
        p["hardware"]["unified"] = Value::Null;
        assert_eq!(check(&p, &row)["decision"], "blocked");
        row["contexts"][0]["available_now"] = json!("candidate");
        assert_eq!(check(&p, &row)["decision"], "needs_evidence");
        for pressure in ["warning", "critical"] {
            p["hardware"]["unified"] = json!({"pressure":pressure});
            assert_eq!(check(&p, &row)["blockers"], json!(["memory_pressure_high"]));
        }
    }

    #[test]
    fn memory_does_not_override_format_or_modality() {
        let bad = assessment("coding", "safetensors", "ram");
        assert_eq!(bad["decision"], "blocked");
        assert_eq!(bad["blockers"], json!(["requires_gguf"]));
        let voice = assessment("voice", "gguf", "ram");
        assert_eq!(voice["decision"], "needs_evidence");
        assert_eq!(voice["checks"], json!(["modality_unverified"]));
        let text = assessment("coding", "gguf", "ram");
        assert_eq!(text["decision"], "candidate");
        assert_eq!(text["compatibility"], "unverified");
    }
    #[test]
    fn gpu_residency_cannot_use_spare_ram() {
        let gpu = assessment("coding", "gguf", "cuda");
        assert_eq!(gpu["blockers"], json!(["resident_budget_exceeded"]));
    }
}
