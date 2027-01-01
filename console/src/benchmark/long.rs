//! Near-window retrieval, exact replay and a controlled conversation continuation.
use super::{
    client::{Identity, Proxy},
    invalid,
    tasks::Task,
};
use serde_json::json;
use std::io;

const BLOCK:&str="The city archive lists ordinary maintenance records. The west bridge was inspected in May. The north garden opened in April. No changes were requested.\n";

fn task(seed: u128, blocks: usize) -> (Task, Vec<String>) {
    let mut prompt=format!("Archive session {seed}. Read the entire archive. Keep the three station codes for later.\n");
    let mut codes = vec![];
    for (i, name) in ["ALPHA", "BRAVO", "CHARLIE"].iter().enumerate() {
        prompt.push_str(&BLOCK.repeat(if i == 0 { blocks / 10 } else { blocks * 4 / 10 }));
        let code = format!(
            "{:06}",
            (seed.wrapping_mul(7919 + 6812 * i as u128) + i as u128 * 97171) % 900000 + 100000
        );
        prompt.push_str(&format!("Station {name} code is {code}.\n"));
        codes.push(code);
    }
    prompt.push_str(&BLOCK.repeat(blocks - blocks / 10 - 2 * (blocks * 4 / 10)));
    prompt.push_str("Return the code for ALPHA as a JSON array of one string.");
    (
        Task {
            role: "retrieval",
            id: "fresh",
            prompt,
            turns: vec![],
            expected: json!([codes[0]]),
        },
        codes,
    )
}

pub fn suite(seed: u128, blocks: usize) -> Vec<Task> {
    let (first, codes) = task(seed, blocks);
    let mut next = first.clone();
    next.id = "replay";
    let mut result = vec![first, next.clone()];
    for (id, question, answer) in [
        (
            "middle",
            "Now return the code for BRAVO as a JSON array of one string.",
            json!([codes[1]]),
        ),
        (
            "end",
            "Now return the code for CHARLIE as a JSON array of one string.",
            json!([codes[2]]),
        ),
        (
            "recall",
            "Return the three codes in reverse station order as a JSON array of strings.",
            json!([codes[2], codes[1], codes[0]]),
        ),
    ] {
        next.turns
            .push(json!({"role":"assistant","content":next.expected.to_string()}));
        next.turns.push(json!({"role":"user","content":question}));
        next.expected = answer;
        next.id = id;
        result.push(next.clone());
    }
    result
}

pub async fn calibrate(
    proxy: &Proxy,
    id: &Identity,
    target: u64,
    output: u32,
) -> io::Result<usize> {
    if id.context.is_none_or(|n| n < target) || id.slots.is_some_and(|n| n > 1) {
        return Err(invalid("Se requiere una ventana efectiva suficiente y una sola ranura si el motor informa su número."));
    }
    let mut counts = vec![];
    for blocks in [10, 50] {
        if proxy.identify().await? != *id {
            return Err(invalid("Identidad distinta durante la calibración."));
        }
        counts.push(
            proxy
                .count_probe(id, &task(1000000000000, blocks).0)
                .await?,
        );
    }
    let delta = counts[1]
        .checked_sub(counts[0])
        .filter(|d| (200..=10000).contains(d))
        .ok_or_else(|| invalid("No se pudo calibrar el tokenizador."))?;
    let budget = (target - u64::from(output)) * 98 / 100;
    let blocks = budget
        .checked_sub(counts[0])
        .ok_or_else(|| invalid("Plantilla demasiado larga."))?
        * 40
        / delta
        + 10;
    Ok(blocks as usize)
}

pub fn validate(sample: &mut super::Sample, target: u64, output: u32) {
    if sample.error.is_none() {
        let usable = target - u64::from(output);
        let issue = match sample.prompt_tokens {
            None => Some("missing_usage"),
            Some(n) if n < (usable * 95).div_ceil(100) || n > usable => {
                Some("context_out_of_range")
            }
            Some(n) if sample.cached_prompt_tokens.is_some_and(|c| c > n) => {
                Some("invalid_cache_count")
            }
            _ => None,
        };
        if let Some(reason) = issue {
            sample.error = Some(reason.into());
            sample.passed = false;
        }
    }
}

#[cfg(target_os = "linux")]
pub fn reads(pid: u32) -> Option<u64> {
    std::fs::read_to_string(format!("/proc/{pid}/io"))
        .ok()?
        .lines()
        .find_map(|l| l.strip_prefix("read_bytes: ")?.trim().parse().ok())
}
#[cfg(target_os = "macos")]
pub fn reads(pid: u32) -> Option<u64> {
    let mut info = std::mem::MaybeUninit::<libc::rusage_info_v2>::uninit();
    // V2 writes this exact structure on success. Never inspect a failed call.
    unsafe {
        if libc::proc_pid_rusage(pid as i32, libc::RUSAGE_INFO_V2, info.as_mut_ptr().cast()) != 0 {
            return None;
        }
        Some(info.assume_init().ri_diskio_bytesread)
    }
}
#[cfg(not(any(target_os = "linux", target_os = "macos")))]
pub fn reads(_: u32) -> Option<u64> {
    None
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn fixed_prefix_with_new_round_and_controlled_turns() {
        let tasks = suite(123, 100);
        assert_eq!(tasks[0].prompt, tasks[1].prompt);
        assert_ne!(tasks[0].prompt, suite(124, 100)[0].prompt);
        assert_eq!(tasks[4].turns.len(), 6);
        assert_eq!(tasks[0].prompt.matches(BLOCK).count(), 100);
        assert_eq!(tasks[4].expected[0], tasks[3].expected[0]);
        assert_eq!(tasks[4].expected[2], tasks[0].expected[0]);
    }

    #[test]
    #[cfg(any(target_os = "linux", target_os = "macos"))]
    fn process_io_counter_is_monotonic_when_available() {
        let pid = std::process::id();
        if let Some(before) = reads(pid) {
            assert!(reads(pid).is_some_and(|after| after >= before));
        }
    }
}
