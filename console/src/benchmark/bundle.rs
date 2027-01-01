//! Map an observed artifact to an explicit placement hypothesis.
use super::{invalid, HELP};
use serde_json::{json, Value};
use std::{
    collections::{BTreeMap, BTreeSet},
    io,
};

pub(super) struct Bundle {
    pub artifact: Value,
    pub config: Value,
    pub resident: u64,
    pub host: u64,
}
fn roles<'a>(
    value: Option<&'a String>,
    allowed: &BTreeSet<&'a str>,
    all: bool,
) -> io::Result<BTreeSet<&'a str>> {
    match value.map(String::as_str) {
        Some("all") => Ok(allowed.clone()),
        None if all => Ok(allowed.clone()),
        None | Some("none") => Ok(BTreeSet::new()),
        Some(list) => {
            let mut names = BTreeSet::new();
            for s in list.split(',') {
                if !allowed.contains(s) || !names.insert(s) {
                    return Err(invalid(
                        "Rol auxiliar desconocido, duplicado o excluido. Consulta models inspect.",
                    ));
                }
            }
            Ok(names)
        }
    }
}
impl Bundle {
    pub fn resolve(
        sources: Vec<String>,
        query: &str,
        opts: &mut BTreeMap<String, String>,
    ) -> io::Result<Option<Self>> {
        let aux = opts.remove("--aux");
        let ram = opts.remove("--ram-aux");
        if sources.is_empty() {
            if aux.is_some() || ram.is_some() {
                return Err(invalid(HELP));
            }
            return Ok(None);
        }
        let cuda = opts.get("--device").is_some_and(|s| s == "cuda");
        if ram.is_some() && !cuda {
            return Err(invalid("--ram-aux requiere --device cuda"));
        }
        let (mut artifact, config) =
            crate::artifacts::select(sources, query, opts.get("--variant").map(String::as_str))?;
        if opts.contains_key("--engine") {
            opts.insert(
                "--variant".into(),
                artifact["name"].as_str().unwrap().into(),
            );
        } else {
            opts.remove("--variant");
        }
        let mut resident = 0;
        let mut host = 0;
        let mut parts = artifact["components"].take();
        let available: BTreeSet<_> = parts
            .as_array()
            .unwrap()
            .iter()
            .filter_map(|p| p["role"].as_str().map(str::to_owned))
            .filter(|s| s != "weights")
            .collect();
        let selected = roles(
            aux.as_ref(),
            &available.iter().map(String::as_str).collect(),
            true,
        )?;
        let on_host = roles(ram.as_ref(), &selected, false)?;
        for p in parts.as_array_mut().unwrap() {
            let role = p["role"].as_str().unwrap();
            let size = p["bytes"].as_u64().unwrap();
            let placement = if role != "weights" && !selected.contains(role) {
                "excluded"
            } else if on_host.contains(role) {
                host += size;
                "ram"
            } else {
                if role != "weights" {
                    resident += size
                }
                if cuda {
                    "cuda"
                } else {
                    "ram"
                }
            };
            if role == "weights" {
                artifact["format"] = p["format"].clone()
            }
            p["placement"] = json!(placement);
        }
        artifact["components"] = parts;
        artifact["schema_version"] = json!(1);
        artifact["device"] = json!(if cuda { "cuda" } else { "ram" });
        artifact["architecture"] = config["model_type"].clone();
        Ok(Some(Self {
            artifact,
            config,
            resident,
            host,
        }))
    }
}
