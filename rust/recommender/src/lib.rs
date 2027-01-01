use serde::{Deserialize, Serialize};
use std::{env, fs, process::Command};

#[derive(Deserialize)]
struct Catalog {
    schema_version: u32,
    profiles: Vec<Profile>,
}
#[derive(Deserialize)]
struct Profile {
    id: String,
    label: String,
    min_memory_gib: f64,
    max_memory_gib: f64,
    system_reserve_gib: f64,
    candidates: Vec<Candidate>,
}
#[derive(Deserialize)]
struct Candidate {
    model_key: String,
    label: String,
    weights_gib: f64,
    runtime_overhead_gib: f64,
    kv_cache_gib: f64,
    context_tokens: u64,
    runtime: String,
}
#[derive(Serialize)]
pub struct Hardware {
    pub platform: String,
    pub architecture: String,
    pub memory_gib: Option<f64>,
    pub gpu_free_gib: Option<f64>,
}

// Per-profile reference view (--all-profiles): every tier with its memory
// requirements, system reserve and candidate estimates/commands. Additive to
// output schema v1; see docs/recommender-schema.md.
#[derive(Serialize)]
struct CandidateView {
    model_key: String,
    label: String,
    runtime: String,
    context_tokens: u64,
    weights_gib: f64,
    runtime_overhead_gib: f64,
    kv_cache_gib: f64,
    estimated_total_gib: f64,
    command: String,
}
#[derive(Serialize)]
struct ProfileView {
    id: String,
    label: String,
    min_memory_gib: f64,
    max_memory_gib: f64,
    system_reserve_gib: f64,
    matched: bool,
    candidates: Vec<CandidateView>,
}

fn candidate_view(c: &Candidate) -> CandidateView {
    CandidateView {
        model_key: c.model_key.clone(),
        label: c.label.clone(),
        runtime: c.runtime.clone(),
        context_tokens: c.context_tokens,
        weights_gib: c.weights_gib,
        runtime_overhead_gib: c.runtime_overhead_gib,
        kv_cache_gib: c.kv_cache_gib,
        estimated_total_gib: c.weights_gib + c.runtime_overhead_gib + c.kv_cache_gib,
        command: format!("make up MODEL={}", c.model_key),
    }
}

fn profile_views(profiles: &[Profile], matched_id: &str) -> Vec<ProfileView> {
    profiles
        .iter()
        .map(|p| ProfileView {
            id: p.id.clone(),
            label: p.label.clone(),
            min_memory_gib: p.min_memory_gib,
            max_memory_gib: p.max_memory_gib,
            system_reserve_gib: p.system_reserve_gib,
            matched: p.id == matched_id,
            candidates: p.candidates.iter().map(candidate_view).collect(),
        })
        .collect()
}

// Which output values are measured versus derived/assumed (ADR-001: report
// unknown hardware fields instead of guessing; estimates stay labeled).
fn provenance() -> serde_json::Value {
    serde_json::json!({
        "detected": [
            "hardware.platform", "hardware.architecture",
            "hardware.memory_gib", "hardware.gpu_free_gib"
        ],
        "assumed": [
            "profile.id: nearest-range selection from detected memory (hardware.json v1 ranges)",
            "profile.system_reserve_gib: schema value from profiles/hardware.json",
            "profile.usable_memory_gib: detected memory minus the system reserve",
            "profile.device_budget_gib: detected free VRAM minus a 1.5 GiB device reserve (NVIDIA mode)",
            "recommendations[].estimated_total_gib: weights + runtime overhead + KV cache estimate"
        ]
    })
}

fn command(args: &[&str]) -> Option<String> {
    let (program, rest) = args.split_first()?;
    let output = Command::new(program).args(rest).output().ok()?;
    if !output.status.success() {
        return None;
    }
    String::from_utf8(output.stdout)
        .ok()
        .map(|s| s.trim().to_string())
        .filter(|s| !s.is_empty())
}

pub fn detect() -> Hardware {
    let os = env::consts::OS;
    let arch = env::consts::ARCH;
    let memory_bytes = match os {
        "macos" => command(&["sysctl", "-n", "hw.memsize"]).and_then(|s| s.parse::<u64>().ok()),
        "linux" => fs::read_to_string("/proc/meminfo")
            .ok()
            .and_then(|contents| {
                contents
                    .lines()
                    .find(|line| line.starts_with("MemTotal:"))
                    .and_then(|line| line.split_whitespace().nth(1))
                    .and_then(|kb| kb.parse::<u64>().ok())
                    .map(|kb| kb * 1024)
            }),
        _ => None,
    };
    let gpu_free_gib = command(&[
        "nvidia-smi",
        "--query-gpu=memory.free",
        "--format=csv,noheader,nounits",
    ])
    .and_then(|s| s.lines().next()?.trim().parse::<f64>().ok())
    .map(|mib| mib / 1024.0);
    Hardware {
        platform: match (os, arch) {
            ("macos", "aarch64") => "macos-apple-silicon",
            ("macos", _) => "macos",
            ("linux", _) => "linux",
            _ => os,
        }
        .to_string(),
        architecture: arch.to_string(),
        memory_gib: memory_bytes.map(|b| b as f64 / 1_073_741_824.0),
        gpu_free_gib,
    }
}

pub fn run(args: Vec<String>, summary: bool) -> Result<(), String> {
    let mut memory_override = None;
    let mut platform_override = None;
    let mut catalog_path = "profiles/hardware.json".to_string();
    let mut json = false;
    let mut all_profiles = false;
    let mut i = 0;
    while i < args.len() {
        match args[i].as_str() {
            "--memory-gib" if i + 1 < args.len() => {
                memory_override = args[i + 1].parse::<f64>().ok();
                i += 1;
            }
            "--platform" if i + 1 < args.len() => {
                platform_override = Some(args[i + 1].clone());
                i += 1;
            }
            "--profiles" if i + 1 < args.len() => {
                catalog_path = args[i + 1].clone();
                i += 1;
            }
            "--json" => json = true,
            "--all-profiles" => all_profiles = true,
            "--help" | "-h" => {
                println!("Usage: llm-lan-server-recommend [--memory-gib N] [--platform macos-apple-silicon|linux] [--profiles FILE] [--json] [--all-profiles]");
                return Ok(());
            }
            other => return Err(format!("Unknown option: {other}")),
        }
        i += 1;
    }
    let mut hardware = detect();
    if let Some(memory) = memory_override {
        hardware.memory_gib = Some(memory);
    }
    if let Some(platform) = platform_override {
        hardware.platform = platform;
    }
    let raw = fs::read_to_string(&catalog_path)
        .map_err(|e| format!("Cannot read {catalog_path}: {e}"))?;
    let catalog: Catalog =
        serde_json::from_str(&raw).map_err(|e| format!("Invalid profile catalog: {e}"))?;
    if catalog.schema_version != 1 {
        return Err(format!(
            "Unsupported profile schema {}",
            catalog.schema_version
        ));
    }
    let Some(memory) = hardware.memory_gib else {
        return Err("Could not detect system memory. Pass --memory-gib N.".into());
    };
    if catalog.profiles.is_empty() {
        return Err("Empty profile catalog".into());
    }
    let profile = select_profile(&catalog.profiles, memory);
    let available = (memory - profile.system_reserve_gib).max(0.0);
    let gpu_mode = hardware.platform == "linux" && hardware.gpu_free_gib.is_some();
    let gpu_budget = hardware.gpu_free_gib.map(|v| (v - 1.5).max(0.0));
    let candidate_pool: Vec<&Candidate> = if gpu_mode {
        catalog
            .profiles
            .iter()
            .flat_map(|p| p.candidates.iter())
            .collect()
    } else {
        profile.candidates.iter().collect()
    };
    let mut candidates: Vec<&Candidate> = Vec::new();
    for c in candidate_pool {
        let fits = if gpu_mode {
            c.weights_gib + c.kv_cache_gib <= gpu_budget.unwrap_or(0.0)
                && c.runtime_overhead_gib + 1.0 <= available
        } else {
            c.weights_gib + c.runtime_overhead_gib + c.kv_cache_gib <= available
        };
        if fits
            && !candidates
                .iter()
                .any(|existing| existing.model_key == c.model_key)
        {
            candidates.push(c);
        }
    }
    candidates.sort_by(|a, b| {
        (a.weights_gib + a.kv_cache_gib).total_cmp(&(b.weights_gib + b.kv_cache_gib))
    });
    if summary {
        println!(
            "{} · reserva del sistema {:.1} GiB",
            profile.label, profile.system_reserve_gib
        );
        if let Some(budget) = gpu_budget {
            println!("Presupuesto de VRAM estimado: {budget:.1} GiB");
        }
        println!("Estimaciones del catálogo con pesos, motor y caché KV. No verifican los archivos locales.");
        for c in &candidates {
            println!(
                "  {} · {} · {} tokens · {:.2} GiB",
                c.model_key,
                c.runtime,
                c.context_tokens,
                c.weights_gib + c.runtime_overhead_gib + c.kv_cache_gib
            );
        }
        if candidates.is_empty() {
            println!("Ningún candidato cabe en el presupuesto estimado.");
        }
        return Ok(());
    }
    if json {
        let mut result = serde_json::json!({"schema_version":1,"hardware":hardware,"profile":{"id":profile.id,"label":profile.label,"system_reserve_gib":profile.system_reserve_gib,"usable_memory_gib":available,"recommendation_device":if gpu_mode {"nvidia-vram"} else {"system-memory"},"device_budget_gib":gpu_budget},"recommendations":candidates.iter().map(|c| serde_json::json!({"model_key":c.model_key,"label":c.label,"runtime":c.runtime,"context_tokens":c.context_tokens,"estimated_total_gib":c.weights_gib+c.runtime_overhead_gib+c.kv_cache_gib,"command":format!("make up MODEL={}",c.model_key)})).collect::<Vec<_>>(),"provenance":provenance(),"note":"Estimates only: actual memory use depends on model architecture, runtime, KV cache settings, and other active apps."});
        if all_profiles {
            result["profiles"] =
                serde_json::to_value(profile_views(&catalog.profiles, &profile.id)).unwrap();
        }
        println!("{}", serde_json::to_string_pretty(&result).unwrap());
        return Ok(());
    }
    println!(
        "Hardware: {} / {} · {:.1} GiB RAM",
        hardware.platform, hardware.architecture, memory
    );
    if let Some(vram) = hardware.gpu_free_gib {
        if gpu_mode {
            println!("NVIDIA VRAM free: {:.1} GiB · recommendation budget {:.1} GiB after 1.5 GiB device reserve", vram, gpu_budget.unwrap_or(0.0));
        }
    }
    println!(
        "Profile: {} · reserve {:.1} GiB for OS · estimated host budget {:.1} GiB",
        profile.label, profile.system_reserve_gib, available
    );
    if candidates.is_empty() {
        println!("No catalog candidate fits the estimated budget. Try a smaller model or close memory-heavy apps.");
    }
    for c in candidates {
        println!(
            "\n{} · {} · {} · {}K context · estimated {:.1} GiB",
            c.model_key,
            c.label,
            c.runtime,
            c.context_tokens / 1024,
            c.weights_gib + c.runtime_overhead_gib + c.kv_cache_gib
        );
        println!("  make up MODEL={}", c.model_key);
    }
    println!(
        "\nEstimates only; actual memory depends on model, runtime, KV cache, and other apps."
    );
    Ok(())
}

fn select_profile(profiles: &[Profile], memory_gib: f64) -> &Profile {
    if let Some(profile) = profiles
        .iter()
        .find(|p| memory_gib >= p.min_memory_gib && memory_gib < p.max_memory_gib)
    {
        return profile;
    }
    if memory_gib
        < profiles
            .iter()
            .map(|p| p.min_memory_gib)
            .fold(f64::INFINITY, f64::min)
    {
        profiles
            .iter()
            .min_by(|a, b| a.min_memory_gib.total_cmp(&b.min_memory_gib))
            .unwrap()
    } else {
        profiles
            .iter()
            .max_by(|a, b| a.min_memory_gib.total_cmp(&b.min_memory_gib))
            .unwrap()
    }
}

#[cfg(test)]
mod tests {
    use super::{profile_views, provenance, select_profile, Catalog, ProfileView};

    fn profiles() -> Catalog {
        serde_json::from_str(include_str!("../../../profiles/hardware.json")).unwrap()
    }

    #[test]
    fn below_lowest_memory_uses_smallest_profile() {
        let catalog = profiles();
        assert_eq!(select_profile(&catalog.profiles, 4.0).id, "8gb");
    }

    #[test]
    fn memory_in_range_uses_matching_profile() {
        let catalog = profiles();
        assert_eq!(select_profile(&catalog.profiles, 12.0).id, "12gb");
    }

    #[test]
    fn above_highest_memory_uses_largest_profile() {
        let catalog = profiles();
        assert_eq!(select_profile(&catalog.profiles, 36.0).id, "32gb-plus");
    }

    #[test]
    fn profile_views_cover_every_tier_and_mark_the_match() {
        let catalog = profiles();
        let views = profile_views(&catalog.profiles, "12gb");
        let ids: Vec<&str> = views.iter().map(|v| v.id.as_str()).collect();
        assert_eq!(ids, vec!["8gb", "12gb", "16gb", "32gb-plus"]);
        let matched: Vec<&ProfileView> = views.iter().filter(|v| v.matched).collect();
        assert_eq!(matched.len(), 1);
        assert_eq!(matched[0].id, "12gb");
        for view in &views {
            assert!(!view.candidates.is_empty());
            for candidate in &view.candidates {
                assert_eq!(
                    candidate.command,
                    format!("make up MODEL={}", candidate.model_key)
                );
                let expected =
                    candidate.weights_gib + candidate.runtime_overhead_gib + candidate.kv_cache_gib;
                assert!((candidate.estimated_total_gib - expected).abs() < 1e-9);
            }
        }
    }

    #[test]
    fn provenance_separates_detected_from_assumed() {
        let value = provenance();
        let detected = value["detected"].as_array().unwrap();
        let assumed = value["assumed"].as_array().unwrap();
        assert!(detected.iter().any(|item| item == "hardware.memory_gib"));
        assert!(assumed
            .iter()
            .any(|item| item.as_str().unwrap().contains("estimated_total_gib")));
        assert!(!assumed.iter().any(|item| item == "hardware.memory_gib"));
    }
}
