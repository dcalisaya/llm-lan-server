//! System-wide Apple Silicon signals, independent of engine ownership.
use serde::{Deserialize, Serialize};

#[derive(Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
enum Pressure {
    Normal,
    Warning,
    Critical,
}

#[derive(Serialize, Deserialize)]
pub(super) struct Snapshot {
    pressure: Option<Pressure>,
    swap_used_mib: Option<f64>,
}

#[cfg(all(target_os = "macos", target_arch = "aarch64"))]
pub(super) fn snapshot() -> Option<Snapshot> {
    let mut level: libc::c_int = 0;
    // Both destinations contain only integer fields. Accept exact ABI sizes only.
    let mut swap: libc::xsw_usage = unsafe { std::mem::zeroed() };
    let mut n = std::mem::size_of_val(&level);
    let mut m = std::mem::size_of_val(&swap);
    let (p, s) = unsafe {
        (
            libc::sysctlbyname(
                c"kern.memorystatus_vm_pressure_level".as_ptr(),
                (&raw mut level).cast(),
                &mut n,
                std::ptr::null_mut(),
                0,
            ),
            libc::sysctlbyname(
                c"vm.swapusage".as_ptr(),
                (&raw mut swap).cast(),
                &mut m,
                std::ptr::null_mut(),
                0,
            ),
        )
    };
    Some(Snapshot {
        pressure: match (p, n == std::mem::size_of_val(&level), level) {
            (0, true, 1) => Some(Pressure::Normal),
            (0, true, 2) => Some(Pressure::Warning),
            (0, true, 4) => Some(Pressure::Critical),
            _ => None,
        },
        swap_used_mib: (s == 0 && m == std::mem::size_of_val(&swap))
            .then_some(swap.xsu_used as f64 / 1048576.),
    })
}

#[cfg(not(all(target_os = "macos", target_arch = "aarch64")))]
pub(super) fn snapshot() -> Option<Snapshot> {
    None
}

#[derive(Default, Serialize, Deserialize)]
pub(super) struct Monitoring {
    samples: u64,
    unknown_pressure_samples: u64,
    peak_pressure: Option<Pressure>,
    swap_start_mib: Option<f64>,
    swap_peak_mib: Option<f64>,
    swap_delta_mib: Option<f64>,
}
impl Monitoring {
    pub fn sample(&mut self) {
        if let Some(s) = snapshot() {
            self.record(s)
        }
    }
    fn record(&mut self, s: Snapshot) {
        if self.samples == 0 {
            self.swap_start_mib = s.swap_used_mib;
        }
        self.samples += 1;
        self.unknown_pressure_samples += u64::from(s.pressure.is_none());
        self.peak_pressure = self.peak_pressure.max(s.pressure);
        if let Some(v) = s.swap_used_mib {
            self.swap_peak_mib = Some(self.swap_peak_mib.unwrap_or_default().max(v));
        }
        self.swap_delta_mib = s
            .swap_used_mib
            .zip(self.swap_start_mib)
            .map(|(end, start)| end - start);
    }
    pub fn show(&self) {
        println!(
            "Sistema · {} muestras · presión máxima {} · swap pico {} MiB · variación {} MiB",
            self.samples,
            label(self.peak_pressure),
            super::num(self.swap_peak_mib),
            super::num(self.swap_delta_mib)
        );
    }
}
fn label(p: Option<Pressure>) -> &'static str {
    match p {
        Some(Pressure::Normal) => "normal",
        Some(Pressure::Warning) => "elevada",
        Some(Pressure::Critical) => "crítica",
        None => "desconocida",
    }
}
impl Snapshot {
    pub fn show(&self) {
        println!(
            "Memoria unificada · presión {} · swap usado {} MiB",
            label(self.pressure),
            super::num(self.swap_used_mib)
        );
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn preserves_peak_and_signed_change() {
        let mut m = Monitoring::default();
        for (pressure, swap_used_mib) in [
            (Some(Pressure::Normal), Some(500.)),
            (Some(Pressure::Warning), Some(700.)),
            (None, Some(400.)),
        ] {
            m.record(Snapshot {
                pressure,
                swap_used_mib,
            });
        }
        assert!(m.peak_pressure == Some(Pressure::Warning));
        assert_eq!(m.unknown_pressure_samples, 1);
        assert_eq!(m.swap_peak_mib, Some(700.));
        assert_eq!(m.swap_delta_mib, Some(-100.));
    }
}
