use serde::{Deserialize, Serialize};
use std::{env, fs, process::Command};

#[derive(Deserialize)]
struct Catalog { schema_version: u32, profiles: Vec<Profile> }
#[derive(Deserialize)]
struct Profile {
    id: String, label: String, min_memory_gib: f64, max_memory_gib: f64,
    system_reserve_gib: f64, candidates: Vec<Candidate>,
}
#[derive(Deserialize)]
struct Candidate {
    model_key: String, label: String, weights_gib: f64,
    runtime_overhead_gib: f64, kv_cache_gib: f64, context_tokens: u64,
    runtime: String,
}
#[derive(Serialize)]
struct Hardware { platform: String, architecture: String, memory_gib: Option<f64>, gpu_free_gib: Option<f64> }

fn command(args: &[&str]) -> Option<String> {
    let (program, rest) = args.split_first()?;
    let output = Command::new(program).args(rest).output().ok()?;
    if !output.status.success() { return None; }
    String::from_utf8(output.stdout).ok().map(|s| s.trim().to_string()).filter(|s| !s.is_empty())
}

fn detect() -> Hardware {
    let os = env::consts::OS;
    let arch = env::consts::ARCH;
    let memory_bytes = match os {
        "macos" => command(&["sysctl", "-n", "hw.memsize"]).and_then(|s| s.parse::<u64>().ok()),
        "linux" => fs::read_to_string("/proc/meminfo").ok().and_then(|contents| {
            contents.lines().find(|line| line.starts_with("MemTotal:"))
                .and_then(|line| line.split_whitespace().nth(1))
                .and_then(|kb| kb.parse::<u64>().ok()).map(|kb| kb * 1024)
        }),
        _ => None,
    };
    let gpu_free_gib = command(&["nvidia-smi", "--query-gpu=memory.free", "--format=csv,noheader,nounits"])
        .and_then(|s| s.lines().next()?.trim().parse::<f64>().ok())
        .map(|mib| mib / 1024.0);
    Hardware {
        platform: match (os, arch) { ("macos", "aarch64") => "macos-apple-silicon", ("macos", _) => "macos", ("linux", _) => "linux", _ => os }.to_string(),
        architecture: arch.to_string(),
        memory_gib: memory_bytes.map(|b| b as f64 / 1_073_741_824.0),
        gpu_free_gib,
    }
}

fn main() {
    let mut memory_override = None;
    let mut platform_override = None;
    let mut catalog_path = "profiles/hardware.json".to_string();
    let mut json = false;
    let args: Vec<String> = env::args().skip(1).collect();
    let mut i = 0;
    while i < args.len() {
        match args[i].as_str() {
            "--memory-gib" if i + 1 < args.len() => { memory_override = args[i + 1].parse::<f64>().ok(); i += 1; },
            "--platform" if i + 1 < args.len() => { platform_override = Some(args[i + 1].clone()); i += 1; },
            "--profiles" if i + 1 < args.len() => { catalog_path = args[i + 1].clone(); i += 1; },
            "--json" => json = true,
            "--help" | "-h" => { println!("Usage: llm-lan-server-recommend [--memory-gib N] [--platform macos-apple-silicon|linux] [--profiles FILE] [--json]"); return; },
            other => { eprintln!("Unknown option: {other}"); std::process::exit(2); }
        }
        i += 1;
    }
    let mut hardware = detect();
    if let Some(memory) = memory_override { hardware.memory_gib = Some(memory); }
    if let Some(platform) = platform_override { hardware.platform = platform; }
    let raw = fs::read_to_string(&catalog_path).unwrap_or_else(|e| { eprintln!("Cannot read {catalog_path}: {e}"); std::process::exit(1); });
    let catalog: Catalog = serde_json::from_str(&raw).unwrap_or_else(|e| { eprintln!("Invalid profile catalog: {e}"); std::process::exit(1); });
    if catalog.schema_version != 1 { eprintln!("Unsupported profile schema {}", catalog.schema_version); std::process::exit(1); }
    let Some(memory) = hardware.memory_gib else { eprintln!("Could not detect system memory. Pass --memory-gib N."); std::process::exit(1); };
    let profile = select_profile(&catalog.profiles, memory);
    let available = (memory - profile.system_reserve_gib).max(0.0);
    let gpu_mode = hardware.platform == "linux" && hardware.gpu_free_gib.is_some();
    let gpu_budget = hardware.gpu_free_gib.map(|v| (v - 1.5).max(0.0));
    let candidate_pool: Vec<&Candidate> = if gpu_mode {
        catalog.profiles.iter().flat_map(|p| p.candidates.iter()).collect()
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
        if fits && !candidates.iter().any(|existing| existing.model_key == c.model_key) {
            candidates.push(c);
        }
    }
    candidates.sort_by(|a, b| {
        (a.weights_gib + a.kv_cache_gib).total_cmp(&(b.weights_gib + b.kv_cache_gib))
    });
    if json {
        let result = serde_json::json!({"schema_version":1,"hardware":hardware,"profile":{"id":profile.id,"label":profile.label,"system_reserve_gib":profile.system_reserve_gib,"usable_memory_gib":available,"recommendation_device":if gpu_mode {"nvidia-vram"} else {"system-memory"},"device_budget_gib":gpu_budget},"recommendations":candidates.iter().map(|c| serde_json::json!({"model_key":c.model_key,"label":c.label,"runtime":c.runtime,"context_tokens":c.context_tokens,"estimated_total_gib":c.weights_gib+c.runtime_overhead_gib+c.kv_cache_gib,"command":format!("make up MODEL={}",c.model_key)})).collect::<Vec<_>>(),"note":"Estimates only: actual memory use depends on model architecture, runtime, KV cache settings, and other active apps."});
        println!("{}", serde_json::to_string_pretty(&result).unwrap());
        return;
    }
    println!("Hardware: {} / {} · {:.1} GiB RAM", hardware.platform, hardware.architecture, memory);
    if let Some(vram) = hardware.gpu_free_gib {
        if gpu_mode { println!("NVIDIA VRAM free: {:.1} GiB · recommendation budget {:.1} GiB after 1.5 GiB device reserve", vram, gpu_budget.unwrap_or(0.0)); }
    }
    println!("Profile: {} · reserve {:.1} GiB for OS · estimated host budget {:.1} GiB", profile.label, profile.system_reserve_gib, available);
    if candidates.is_empty() { println!("No catalog candidate fits the estimated budget. Try a smaller model or close memory-heavy apps."); }
    for c in candidates {
        println!("\n{} · {} · {} · {}K context · estimated {:.1} GiB", c.model_key, c.label, c.runtime, c.context_tokens / 1024, c.weights_gib + c.runtime_overhead_gib + c.kv_cache_gib);
        println!("  make up MODEL={}", c.model_key);
    }
    println!("\nEstimates only; actual memory depends on model, runtime, KV cache, and other apps.");
}

fn select_profile(profiles: &[Profile], memory_gib: f64) -> &Profile {
    if let Some(profile) = profiles.iter().find(|p| {
        memory_gib >= p.min_memory_gib && memory_gib < p.max_memory_gib
    }) {
        return profile;
    }
    if memory_gib < profiles.iter().map(|p| p.min_memory_gib).fold(f64::INFINITY, f64::min) {
        profiles.iter().min_by(|a, b| a.min_memory_gib.total_cmp(&b.min_memory_gib)).unwrap()
    } else {
        profiles.iter().max_by(|a, b| a.min_memory_gib.total_cmp(&b.min_memory_gib)).unwrap()
    }
}

#[cfg(test)]
mod tests {
    use super::{select_profile, Catalog};

    fn profiles() -> Catalog {
        serde_json::from_str(include_str!("../../profiles/hardware.json")).unwrap()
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
}

