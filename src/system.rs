//! The Pi's own readings. The dashboard's container sees the whole machine's /proc.

use std::fs::read_to_string;
use std::sync::Mutex;

use serde::Serialize;

use crate::docker::round;

#[derive(Serialize)]
pub struct Readings {
    cpu_percent: Option<f64>,
    memory_percent: Option<f64>,
    /// In MB; the disk in GB.
    memory_used: Option<f64>,
    memory_total: Option<f64>,
    disk_percent: Option<f64>,
    disk_used: Option<f64>,
    disk_total: Option<f64>,
    cpu_temp_c: Option<f64>,
}

/// The processor's (busy, total) ticks at the last reading: the next one is measured from it.
#[derive(Default)]
pub struct System(Mutex<(u64, u64)>);

impl System {
    pub fn read(&self) -> Readings {
        let memory = read_to_string("/proc/meminfo").ok().and_then(|t| memory(&t));
        let disk = disk();
        Readings {
            cpu_percent: read_to_string("/proc/stat").ok().and_then(|t| ticks(&t)).map(|now| self.busy(now)),
            memory_percent: memory.map(|(used, total)| round(100.0 * used / total, 1)),
            memory_used: memory.map(|m| m.0),
            memory_total: memory.map(|m| m.1),
            disk_percent: disk.map(|(used, free, _)| round(100.0 * used / (used + free), 1)),
            disk_used: disk.map(|d| round(d.0, 1)),
            disk_total: disk.map(|d| round(d.2, 1)),
            cpu_temp_c: read_to_string("/sys/class/thermal/thermal_zone0/temp")
                .ok()
                .and_then(|t| t.trim().parse::<f64>().ok())
                .map(|t| round(t / 1000.0, 1)),
        }
    }

    fn busy(&self, now: (u64, u64)) -> f64 {
        let last = std::mem::replace(&mut *self.0.lock().unwrap_or_else(|p| p.into_inner()), now);
        let (busy, total) = (now.0.saturating_sub(last.0), now.1.saturating_sub(last.1));
        if total == 0 { 0.0 } else { round(100.0 * busy as f64 / total as f64, 1) }
    }
}

/// From /proc/stat's first line: user nice system idle iowait irq softirq steal.
fn ticks(stat: &str) -> Option<(u64, u64)> {
    let all: Vec<u64> = stat.lines().next()?.split_whitespace().skip(1).take(8).filter_map(|n| n.parse().ok()).collect();
    let total: u64 = all.iter().sum();
    Some((total - all.get(3)? - all.get(4)?, total))
}

fn memory(info: &str) -> Option<(f64, f64)> {
    let mb = |key: &str| {
        let line = info.lines().find_map(|l| l.strip_prefix(key)?.strip_prefix(':'))?;
        Some(line.split_whitespace().next()?.parse::<f64>().ok()? / 1024.0)
    };
    let total = mb("MemTotal")?;
    Some((total - mb("MemAvailable")?, total))
}

/// The root disk in GB: used, free to use, and in all.
fn disk() -> Option<(f64, f64, f64)> {
    let mut s = std::mem::MaybeUninit::<libc::statvfs>::uninit();
    // SAFETY: the path ends in a zero, and `s` is read only once the call has filled it.
    let s = unsafe {
        if libc::statvfs(c"/".as_ptr(), s.as_mut_ptr()) != 0 {
            return None;
        }
        s.assume_init()
    };
    let gb = |blocks: u64| blocks as f64 * s.f_frsize as f64 / f64::from(1 << 30);
    #[allow(clippy::unnecessary_cast)]
    let (all, free, usable) = (s.f_blocks as u64, s.f_bfree as u64, s.f_bavail as u64);
    Some((gb(all - free), gb(usable), gb(all)))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn the_processor_is_measured_between_readings() {
        assert_eq!(ticks("cpu  10 0 10 70 10 0 0 0 5 5\ncpu0 1"), Some((20, 100)));
        let system = System::default();
        system.busy((20, 100));
        assert_eq!(system.busy((70, 200)), 50.0);
        assert_eq!(system.busy((70, 200)), 0.0);
    }

    #[test]
    fn memory_in_use_leaves_out_what_can_be_freed() {
        assert_eq!(memory("MemTotal: 2048 kB\nMemFree: 10 kB\nMemAvailable:  512 kB\n"), Some((1.5, 2.0)));
    }

    #[test]
    fn the_disk_adds_up() {
        let (used, free, total) = disk().unwrap();
        assert!(used > 0.0 && free > 0.0 && used + free <= total + 0.1);
    }
}
