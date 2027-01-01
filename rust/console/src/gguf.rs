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
    let tensors = number(&mut r, 8)?;
    let mut layer_heads = None;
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
            if key == "nemochonk.attention.head_count_kv" && matches!(kind, 4 | 5) && n <= 4096 {
                layer_heads = Some(
                    (0..n)
                        .map(|_| number(&mut r, 4))
                        .collect::<Option<Vec<_>>>()?,
                );
            } else {
                skip(&mut r, kind, n)?;
            }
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
    if arch == "nemochonk" {
        if let (Some(heads), Some(k), Some(v)) = (
            layer_heads,
            get("attention.key_length"),
            get("attention.value_length"),
        ) {
            if heads.iter().all(|h| *h <= i32::MAX as u64)
                && Some(heads.len() as u64) == get("block_count")
                && k > 0
                && v > 0
            {
                let sum = heads.iter().sum::<u64>();
                cfg["attention_layers"] = json!(heads.iter().filter(|h| **h > 0).count());
                cfg["kv_payload_fp16"] = json!(k
                    .checked_add(v)
                    .and_then(|width| sum.checked_mul(width))
                    .and_then(|x| x.checked_mul(2)));
            }
        }
    }
    if get("expert_count").is_some() && tensors > 0 && tensors <= 100_000 {
        let end = path.metadata().ok()?.len();
        if let Some(layout) =
            tensor_layout(&mut r, tensors, end, get("general.alignment").unwrap_or(32))
        {
            cfg["tensor_layout"] = layout;
        }
    }
    Some(cfg)
}

// Tensor offsets are relative to the aligned data section. Count spans including
// padding, never subtract shared experts, and reject inconsistent directories.
fn tensor_layout(
    r: &mut BufReader<io::Take<File>>,
    count: u64,
    file_len: u64,
    align: u64,
) -> Option<Value> {
    if !align.is_power_of_two() || align > 65536 {
        return None;
    }
    let mut rows = BTreeMap::new();
    let mut blocks = std::collections::BTreeSet::new();
    let mut names = std::collections::BTreeSet::new();
    for _ in 0..count {
        let name = text(r)?;
        let dims = number(r, 4)?;
        if !(1..=4).contains(&dims) {
            return None;
        }
        for _ in 0..dims {
            if number(r, 8)? == 0 {
                return None;
            }
        }
        number(r, 4)?;
        let offset = number(r, 8)?;
        if offset % align != 0 || !names.insert(name.clone()) {
            return None;
        }
        let role = if name == "token_embd.weight" {
            1
        } else if name.starts_with("blk.") && name.ends_with("_exps.weight") {
            blocks.insert(name.split('.').nth(1)?.parse::<u32>().ok()?);
            2
        } else {
            0
        };
        if rows.insert(offset, role).is_some() {
            return None;
        }
    }
    let pos = 32 * 1024 * 1024 - r.get_ref().limit() - r.buffer().len() as u64;
    let start = pos.next_multiple_of(align);
    let mut last = file_len.checked_sub(start)?;
    let mut sizes = [0u64; 3];
    for (offset, role) in rows.into_iter().rev() {
        if offset >= last {
            return None;
        }
        sizes[role] += last - offset;
        last = offset;
    }
    if last != 0 || sizes[2] == 0 {
        return None;
    }
    Some(
        json!({"expert_bytes":sizes[2],"embedding_bytes":sizes[1],"expert_blocks":blocks.len(),"other_bytes":sizes[0]+start}),
    )
}
