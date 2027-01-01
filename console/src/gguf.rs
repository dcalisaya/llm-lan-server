//! Read bounded GGUF v2/v3 metadata. Never read tensor data to estimate KV.
use serde_json::{json, Value};
use std::{
    collections::BTreeMap,
    fs::File,
    io::{self, BufReader, Read},
    path::Path,
};

fn number(r: &mut impl Read, n: usize) -> Option<u64> {
    let mut b = [0u8; 8];
    r.read_exact(&mut b[..n]).ok()?;
    Some(u64::from_le_bytes(b))
}
fn text(r: &mut impl Read) -> Option<String> {
    let len = number(r, 8)?;
    if len > 1024 {
        return None;
    }
    let mut b = vec![0; len as usize];
    r.read_exact(&mut b).ok()?;
    String::from_utf8(b).ok()
}
fn width(t: u64) -> Option<usize> {
    match t {
        0 | 1 | 7 => Some(1),
        2 | 3 => Some(2),
        4..=6 => Some(4),
        10..=12 => Some(8),
        _ => None,
    }
}
fn skip(r: &mut impl Read, t: u64, count: u64) -> Option<()> {
    if count > 1_000_000 {
        return None;
    }
    if t == 8 {
        for _ in 0..count {
            let len = number(r, 8)?;
            if io::copy(&mut r.take(len), &mut io::sink()).ok()? != len {
                return None;
            }
        }
    } else {
        let len = count * width(t)? as u64;
        if io::copy(&mut r.take(len), &mut io::sink()).ok()? != len {
            return None;
        }
    }
    Some(())
}
pub(crate) fn config(path: &Path) -> Option<Value> {
    let mut r = BufReader::new(File::open(path).ok()?.take(32 * 1024 * 1024));
    if number(&mut r, 4)? != u32::from_le_bytes(*b"GGUF") as u64
        || !matches!(number(&mut r, 4)?, 2 | 3)
    {
        return None;
    }
    number(&mut r, 8)?;
    let count = number(&mut r, 8)?;
    if count > 65536 {
        return None;
    }
    let mut arch = None;
    let mut fields = BTreeMap::new();
    for _ in 0..count {
        let key = text(&mut r)?;
        let t = number(&mut r, 4)?;
        if key == "general.architecture" && t == 8 {
            arch = Some(text(&mut r)?);
        } else if t == 9 {
            let kind = number(&mut r, 4)?;
            let n = number(&mut r, 8)?;
            skip(&mut r, kind, n)?;
        } else if matches!(t, 0 | 2 | 4 | 10) {
            fields.insert(key, number(&mut r, width(t)?)?);
        } else {
            skip(&mut r, t, 1)?
        }
    }
    let arch = arch?;
    let get = |key: &str| fields.get(&format!("{arch}.{key}")).copied();
    let mut cfg = json!({"model_type":arch,"max_position_embeddings":get("context_length")});
    // Only standard, uniform full-attention layouts have a known slope here.
    if matches!(
        arch.as_str(),
        "llama" | "qwen2" | "qwen3" | "qwen3moe" | "mistral"
    ) && get("attention.sliding_window").is_none()
    {
        cfg["num_hidden_layers"] = json!(get("block_count"));
        cfg["num_key_value_heads"] = json!(get("attention.head_count_kv"));
        match (get("attention.key_length"), get("attention.value_length")) {
            (Some(k), Some(v)) if k == v => cfg["head_dim"] = json!(k),
            (None, None) => {
                cfg["num_attention_heads"] = json!(get("attention.head_count"));
                cfg["hidden_size"] = json!(get("embedding_length"));
            }
            _ => {}
        }
    }
    Some(cfg)
}
