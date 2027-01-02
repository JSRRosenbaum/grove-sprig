//! Pressure-tiered OMP session reaper and focus-triggered rehydration.
//!
//! Safety checks are ported from Nix's `omp-restart-idle`: a session is only
//! put to sleep when it is plain `omp`, idle/done with an empty composer and no
//! overlay, unchanged across a quiet window, free of busy child processes,
//! running under a shell parent, not excluded, and matched to exactly one
//! verified session transcript file. Termination uses `SIGTERM` only (never
//! `SIGKILL`). Sleeping panes keep their shell and carry a `herdr.dormant`
//! label; focusing them automatically types the exact resume command.

use regex::Regex;
use serde::{Deserialize, Serialize};
use serde_json::{Value, json};
use sha2::{Digest, Sha256};
use std::collections::{BTreeMap, HashMap, HashSet};
use std::fs::{self, OpenOptions};
use std::io::{BufRead, BufReader, Write};
use std::path::{Path, PathBuf};
use std::sync::OnceLock;
use std::time::{SystemTime, UNIX_EPOCH};

pub const DORMANT_LABEL: &str = "herdr.dormant";
pub const OMP_LABEL: &str = "rowan.omp";
pub const MAX_AUDIT_BYTES: u64 = 5 * 1024 * 1024;
pub const SHELLS: &[&str] = &["bash", "zsh", "fish", "sh"];

pub fn now_ms() -> u64 {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .unwrap_or_default()
        .as_millis() as u64
}

pub fn data_dir(app_dir: &Path) -> PathBuf {
    app_dir.join("data").join("reaper")
}

pub fn activity_path(app_dir: &Path) -> PathBuf {
    data_dir(app_dir).join("activity.json")
}

pub fn audit_path(app_dir: &Path) -> PathBuf {
    data_dir(app_dir).join("decisions.jsonl")
}

pub fn default_sessions_root() -> PathBuf {
    let home = std::env::var_os("HOME")
        .or_else(|| std::env::var_os("USERPROFILE"))
        .map(PathBuf::from)
        .unwrap_or_default();
    home.join(".omp").join("agent").join("sessions")
}

pub fn default_omp_bin() -> PathBuf {
    if let Some(home) = std::env::var_os("HOME") {
        let candidate = PathBuf::from(home).join(".local").join("bin").join("omp");
        if candidate.is_file() {
            return candidate;
        }
    }
    PathBuf::from("omp")
}

#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
#[serde(default)]
pub struct ReaperSettings {
    /// Master switch for automatic pressure/quiet-hours sweeps. Off by default.
    pub enabled: bool,
    /// When true, sweeps log what would be reaped without sending SIGTERM.
    pub dry_run: bool,
    /// Seconds between automatic governor checks.
    pub check_interval_secs: u64,
    /// Required unchanged-screen quiet window before reaping.
    pub quiet_window_secs: u64,
    /// Minimum seconds between reaps during automatic sweeps.
    pub cooldown_secs: u64,
    /// Maximum sessions reaped per sweep.
    pub max_reaps_per_sweep: usize,
    /// Sessions active within this many hours are Hot (protected except severe).
    pub hot_hours: f64,
    /// Sessions active within this many hours are Warm (protected except real/severe).
    /// Older sessions are Cold.
    pub warm_hours: f64,
    /// Local hour (0..23) when daily quiet-hours cold sweep begins.
    pub quiet_hours_start: u8,
    /// Local hour (0..23) when daily quiet-hours cold sweep ends.
    pub quiet_hours_end: u8,
    /// Mild pressure threshold: memory `some avg60` (%).
    pub mild_mem_some_avg60: f64,
    /// Mild pressure threshold: free swap (% of total swap, when swap exists).
    pub mild_swap_free_pct: f64,
    /// Real pressure threshold: memory `full avg10` (%).
    pub real_mem_full_avg10: f64,
    /// Real pressure threshold: free swap (%).
    pub real_swap_free_pct: f64,
    /// Severe pressure threshold: memory `full avg10` (%).
    pub severe_mem_full_avg10: f64,
    /// Severe pressure threshold: free swap (%).
    pub severe_swap_free_pct: f64,
    /// Session UUIDs that must never be reaped automatically.
    pub excluded_sessions: Vec<String>,
}

impl Default for ReaperSettings {
    fn default() -> Self {
        Self {
            enabled: false,
            dry_run: true,
            check_interval_secs: 30,
            quiet_window_secs: 60,
            cooldown_secs: 120,
            max_reaps_per_sweep: 2,
            hot_hours: 4.0,
            warm_hours: 8.0,
            quiet_hours_start: 3,
            quiet_hours_end: 9,
            mild_mem_some_avg60: 10.0,
            mild_swap_free_pct: 25.0,
            real_mem_full_avg10: 5.0,
            real_swap_free_pct: 10.0,
            severe_mem_full_avg10: 15.0,
            severe_swap_free_pct: 3.0,
            excluded_sessions: Vec::new(),
        }
    }
}

impl ReaperSettings {
    pub fn is_default(&self) -> bool {
        *self == Self::default()
    }

    pub fn validate(&self) -> Result<(), String> {
        if self.hot_hours < 0.0 || !self.hot_hours.is_finite() {
            return Err("reaper.hot_hours must be non-negative".into());
        }
        if self.warm_hours < self.hot_hours || !self.warm_hours.is_finite() {
            return Err("reaper.warm_hours must be >= reaper.hot_hours".into());
        }
        if self.quiet_hours_start > 23 || self.quiet_hours_end > 23 {
            return Err("reaper quiet_hours must be in 0..=23".into());
        }
        if self.check_interval_secs < 5 {
            return Err("reaper.check_interval_secs must be >= 5".into());
        }
        Ok(())
    }
}

#[derive(Clone, Copy, Debug, Default, PartialEq, Eq, PartialOrd, Ord, Serialize, Deserialize)]
#[serde(rename_all = "lowercase")]
pub enum PressureLevel {
    #[default]
    None,
    Mild,
    Real,
    Severe,
}

impl PressureLevel {
    pub fn as_str(self) -> &'static str {
        match self {
            Self::None => "none",
            Self::Mild => "mild",
            Self::Real => "real",
            Self::Severe => "severe",
        }
    }
}

#[derive(Clone, Copy, Debug, Default, PartialEq, Serialize, Deserialize)]
pub struct PressureSnapshot {
    pub cpu_some_avg10: f64,
    pub cpu_some_avg60: f64,
    pub mem_some_avg10: f64,
    pub mem_some_avg60: f64,
    pub mem_full_avg10: f64,
    pub mem_full_avg60: f64,
    pub io_some_avg10: f64,
    pub io_full_avg10: f64,
    pub mem_total_kb: u64,
    pub mem_available_kb: u64,
    pub swap_total_kb: u64,
    pub swap_free_kb: u64,
}

impl PressureSnapshot {
    pub fn swap_free_pct(&self) -> Option<f64> {
        (self.swap_total_kb > 0).then(|| (self.swap_free_kb as f64 / self.swap_total_kb as f64) * 100.0)
    }

    pub fn level(&self, cfg: &ReaperSettings) -> PressureLevel {
        let swap_pct = self.swap_free_pct();
        if self.mem_full_avg10 >= cfg.severe_mem_full_avg10
            || swap_pct.is_some_and(|p| p <= cfg.severe_swap_free_pct)
        {
            PressureLevel::Severe
        } else if self.mem_full_avg10 >= cfg.real_mem_full_avg10
            || swap_pct.is_some_and(|p| p <= cfg.real_swap_free_pct)
        {
            PressureLevel::Real
        } else if self.mem_some_avg60 >= cfg.mild_mem_some_avg60
            || swap_pct.is_some_and(|p| p <= cfg.mild_swap_free_pct)
        {
            PressureLevel::Mild
        } else {
            PressureLevel::None
        }
    }
}

fn parse_psi_pair(text: &str) -> ((f64, f64), (f64, f64)) {
    let parse_line = |line: &str| {
        let mut avg10 = 0.0;
        let mut avg60 = 0.0;
        for part in line.split_whitespace() {
            if let Some(v) = part.strip_prefix("avg10=") {
                avg10 = v.parse().unwrap_or(0.0);
            } else if let Some(v) = part.strip_prefix("avg60=") {
                avg60 = v.parse().unwrap_or(0.0);
            }
        }
        (avg10, avg60)
    };
    let mut some = (0.0, 0.0);
    let mut full = (0.0, 0.0);
    for line in text.lines() {
        if line.starts_with("some ") {
            some = parse_line(line);
        } else if line.starts_with("full ") {
            full = parse_line(line);
        }
    }
    (some, full)
}

pub fn parse_pressure(cpu_psi: &str, mem_psi: &str, io_psi: &str, meminfo: &str) -> PressureSnapshot {
    let ((cpu_some_avg10, cpu_some_avg60), _) = parse_psi_pair(cpu_psi);
    let ((mem_some_avg10, mem_some_avg60), (mem_full_avg10, mem_full_avg60)) = parse_psi_pair(mem_psi);
    let ((io_some_avg10, _), (io_full_avg10, _)) = parse_psi_pair(io_psi);
    let mut mem_total_kb = 0;
    let mut mem_available_kb = 0;
    let mut swap_total_kb = 0;
    let mut swap_free_kb = 0;
    for line in meminfo.lines() {
        let mut it = line.split_whitespace();
        let Some(key) = it.next() else { continue };
        let val: u64 = it.next().and_then(|v| v.parse().ok()).unwrap_or(0);
        match key {
            "MemTotal:" => mem_total_kb = val,
            "MemAvailable:" => mem_available_kb = val,
            "SwapTotal:" => swap_total_kb = val,
            "SwapFree:" => swap_free_kb = val,
            _ => {}
        }
    }
    PressureSnapshot {
        cpu_some_avg10,
        cpu_some_avg60,
        mem_some_avg10,
        mem_some_avg60,
        mem_full_avg10,
        mem_full_avg60,
        io_some_avg10,
        io_full_avg10,
        mem_total_kb,
        mem_available_kb,
        swap_total_kb,
        swap_free_kb,
    }
}

pub fn read_pressure() -> PressureSnapshot {
    #[cfg(target_os = "linux")]
    {
        let rd = |p: &str| fs::read_to_string(p).unwrap_or_default();
        parse_pressure(
            &rd("/proc/pressure/cpu"),
            &rd("/proc/pressure/memory"),
            &rd("/proc/pressure/io"),
            &rd("/proc/meminfo"),
        )
    }
    #[cfg(not(target_os = "linux"))]
    {
        PressureSnapshot::default()
    }
}

#[derive(Clone, Copy, Debug, PartialEq, Eq, PartialOrd, Ord, Serialize, Deserialize)]
#[serde(rename_all = "lowercase")]
pub enum Tier {
    Cold,
    Warm,
    Hot,
}

impl Tier {
    pub fn as_str(self) -> &'static str {
        match self {
            Self::Cold => "cold",
            Self::Warm => "warm",
            Self::Hot => "hot",
        }
    }
}

pub fn classify_tier(last_active_ms: u64, now_ms: u64, cfg: &ReaperSettings) -> Tier {
    let age_hours = now_ms.saturating_sub(last_active_ms) as f64 / 3_600_000.0;
    if age_hours < cfg.hot_hours {
        Tier::Hot
    } else if age_hours < cfg.warm_hours {
        Tier::Warm
    } else {
        Tier::Cold
    }
}

/// True if `hour` (0..23) falls inside `[start, end)` (supports midnight wraparound).
/// Equal `start` and `end` means disabled.
pub fn in_quiet_hours(hour: u8, start: u8, end: u8) -> bool {
    if start == end {
        return false;
    }
    if start < end {
        hour >= start && hour < end
    } else {
        hour >= start || hour < end
    }
}

pub fn local_hour() -> u8 {
    #[cfg(unix)]
    {
        let now = SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .unwrap_or_default()
            .as_secs() as libc::time_t;
        let mut tm: libc::tm = unsafe { std::mem::zeroed() };
        if !unsafe { libc::localtime_r(&now, &mut tm) }.is_null() {
            return tm.tm_hour.clamp(0, 23) as u8;
        }
    }
    let secs = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .unwrap_or_default()
        .as_secs();
    ((secs / 3600) % 24) as u8
}

pub fn tier_eligible(tier: Tier, level: PressureLevel, quiet_hours: bool) -> bool {
    match level {
        PressureLevel::Severe => true,
        PressureLevel::Real => matches!(tier, Tier::Cold | Tier::Warm),
        PressureLevel::Mild => tier == Tier::Cold,
        PressureLevel::None => quiet_hours && tier == Tier::Cold,
    }
}

#[derive(Clone, Debug, Default, PartialEq, Serialize, Deserialize)]
pub struct ActivityRecord {
    pub last_active_ms: u64,
    #[serde(default)]
    pub status: String,
    #[serde(default)]
    pub turn: u64,
    #[serde(default)]
    pub screen_hash: String,
    #[serde(default)]
    pub screen_unchanged_since_ms: u64,
    #[serde(default)]
    pub child_busy: bool,
    #[serde(default)]
    pub last_seen_ms: u64,
}

#[derive(Clone, Debug, Default, PartialEq, Serialize, Deserialize)]
pub struct ActivityStore {
    #[serde(default = "schema_v1")]
    pub schema: u32,
    #[serde(default)]
    pub terminals: BTreeMap<String, ActivityRecord>,
}

fn schema_v1() -> u32 {
    1
}

impl ActivityStore {
    pub fn load(path: &Path) -> Self {
        fs::read_to_string(path)
            .ok()
            .and_then(|s| serde_json::from_str(&s).ok())
            .unwrap_or_default()
    }

    pub fn save(&self, path: &Path) -> std::io::Result<()> {
        if let Some(parent) = path.parent() {
            fs::create_dir_all(parent)?;
        }
        let body = serde_json::to_string_pretty(self).unwrap_or_else(|_| "{}".into()) + "\n";
        crate::persist::write_atomic(path, body)
    }

    /// Update terminal metadata from a listing tick; returns true if anything changed meaningfully.
    pub fn observe(
        &mut self,
        address: &str,
        status: &str,
        turn: u64,
        child_busy: bool,
        now: u64,
    ) -> bool {
        let entry = self.terminals.entry(address.to_owned()).or_insert_with(|| ActivityRecord {
            last_active_ms: now,
            status: status.to_owned(),
            turn,
            screen_hash: String::new(),
            screen_unchanged_since_ms: now,
            child_busy,
            last_seen_ms: now,
        });
        let mut bumped = false;
        if entry.status != status {
            entry.status = status.to_owned();
            bumped = true;
        }
        if turn > entry.turn {
            entry.turn = turn;
            bumped = true;
        }
        if child_busy {
            bumped = true;
        }
        entry.child_busy = child_busy;
        if bumped || entry.last_active_ms == 0 {
            entry.last_active_ms = now;
        }
        entry.last_seen_ms = now;
        bumped
    }

    /// Bump `last_active_ms` on user focus / interaction.
    pub fn touch(&mut self, address: &str, now: u64) {
        let entry = self.terminals.entry(address.to_owned()).or_insert_with(|| ActivityRecord {
            last_active_ms: now,
            screen_unchanged_since_ms: now,
            last_seen_ms: now,
            ..Default::default()
        });
        entry.last_active_ms = now;
        entry.last_seen_ms = now;
    }

    /// Record a masked screen hash; bumps `last_active_ms` when the hash changes.
    pub fn observe_screen(&mut self, address: &str, hash: &str, now: u64) -> bool {
        let entry = self.terminals.entry(address.to_owned()).or_insert_with(|| ActivityRecord {
            last_active_ms: now,
            screen_hash: hash.to_owned(),
            screen_unchanged_since_ms: now,
            last_seen_ms: now,
            ..Default::default()
        });
        if entry.screen_hash != hash {
            entry.screen_hash = hash.to_owned();
            entry.screen_unchanged_since_ms = now;
            entry.last_active_ms = now;
            entry.last_seen_ms = now;
            true
        } else {
            if entry.screen_unchanged_since_ms == 0 {
                entry.screen_unchanged_since_ms = now;
            }
            entry.last_seen_ms = now;
            false
        }
    }

    pub fn last_active(&self, address: &str) -> Option<u64> {
        self.terminals.get(address).map(|r| r.last_active_ms)
    }

    pub fn quiet_for_secs(&self, address: &str, now: u64) -> Option<u64> {
        let r = self.terminals.get(address)?;
        if r.screen_hash.is_empty() || r.screen_unchanged_since_ms == 0 {
            return None;
        }
        Some(now.saturating_sub(r.screen_unchanged_since_ms) / 1000)
    }

    pub fn retain_live(&mut self, live: &HashSet<String>) {
        self.terminals.retain(|k, _| live.contains(k));
    }
}

#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
pub struct DormantState {
    pub v: u32,
    pub agent: String,
    pub sid: String,
    pub cwd: String,
    pub resume: String,
    pub command: String,
    pub slept_at: u64,
    pub reason: String,
    pub prev_pid: u64,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub title: Option<String>,
}

impl DormantState {
    pub fn from_label(raw: &str) -> Option<Self> {
        serde_json::from_str(raw).ok()
    }

    pub fn from_record(record: &Value) -> Option<Self> {
        record
            .pointer(&format!("/labels/{DORMANT_LABEL}"))
            .and_then(Value::as_str)
            .filter(|s| !s.is_empty())
            .and_then(Self::from_label)
    }

    pub fn to_label(&self) -> String {
        serde_json::to_string(self).unwrap_or_default()
    }
}

pub fn is_dormant_record(record: &Value) -> bool {
    record
        .pointer(&format!("/labels/{DORMANT_LABEL}"))
        .and_then(Value::as_str)
        .is_some_and(|s| !s.trim().is_empty())
}

pub fn is_uuid(s: &str) -> bool {
    static RE: OnceLock<Regex> = OnceLock::new();
    RE.get_or_init(|| {
        Regex::new(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$").unwrap()
    })
    .is_match(s)
}

pub fn is_shell_name(name: &str) -> bool {
    let base = Path::new(name)
        .file_name()
        .and_then(|s| s.to_str())
        .unwrap_or(name);
    SHELLS.contains(&base)
}

/// Ported from `omp-restart-idle::plain_launch`.
/// Returns `Ok(())` when `argv` invokes plain `omp` with only resumable flags.
pub fn plain_launch(argv: &[String], omp_bin: &Path) -> Result<(), String> {
    let Some(first) = argv.first() else {
        return Err("custom binary ?".into());
    };
    let is_omp = if first == "omp" {
        true
    } else {
        let p0 = fs::canonicalize(first).unwrap_or_else(|_| PathBuf::from(first));
        let p_omp = fs::canonicalize(omp_bin).unwrap_or_else(|_| omp_bin.to_path_buf());
        let name_ok = Path::new(first).file_name().and_then(|n| n.to_str()) == Some("omp");
        p0 == p_omp || (name_ok && (first == "/usr/bin/omp" || first.ends_with("/.local/bin/omp")))
    };
    if !is_omp {
        return Err(format!("custom binary {first}"));
    }
    let mut i = 1usize;
    while i < argv.len() {
        let arg = &argv[i];
        if arg == "--allow-home"
            || arg.starts_with("--resume=")
            || arg.starts_with("--cwd=")
            || arg.starts_with("--goal=")
        {
            i += 1;
        } else if matches!(arg.as_str(), "--resume" | "--cwd" | "--goal") {
            let has_value = i + 1 < argv.len() && !argv[i + 1].starts_with('-');
            i += if has_value { 2 } else { 1 };
        } else if !arg.starts_with('-') {
            // Initial prompt passed to a fresh session; dropped on resume.
            i += 1;
        } else {
            let flag = arg.split('=').next().unwrap_or(arg);
            return Err(format!("custom launch flag {flag}"));
        }
    }
    Ok(())
}

/// Ported from `omp-restart-idle::stable_screen`.
/// Masks live metrics (throughput, ttfb, token count, idle duration).
pub fn stable_screen(text: &str) -> String {
    static RE_THROUGHPUT: OnceLock<Regex> = OnceLock::new();
    static RE_TTFB: OnceLock<Regex> = OnceLock::new();
    static RE_TOK: OnceLock<Regex> = OnceLock::new();
    static RE_IDLE: OnceLock<Regex> = OnceLock::new();

    let re_tp = RE_THROUGHPUT
        .get_or_init(|| Regex::new(r"(Throughput )[▁▂▃▄▅▆▇█ ]+[0-9.]+ tps").unwrap());
    let re_ttfb = RE_TTFB
        .get_or_init(|| Regex::new(r"\bttfb (?:[0-9.]+(?:ms|s)|—)").unwrap());
    let re_tok = RE_TOK.get_or_init(|| Regex::new(r"\b[0-9.]+[kKMGT]? tok\b").unwrap());
    let re_idle = RE_IDLE
        .get_or_init(|| Regex::new(r"\bidle(?: [0-9.]+(?:ms|s|m|h))?\b").unwrap());

    let mut out = Vec::new();
    for line in text.lines() {
        if line.contains("| Throughput ") {
            let l = re_tp.replace_all(line, "${1}<m>");
            let l = re_ttfb.replace_all(&l, "ttfb <m>");
            let l = re_tok.replace_all(&l, "<m> tok");
            let l = re_idle.replace_all(&l, "idle <m>");
            out.push(l.into_owned());
        } else {
            out.push(line.to_owned());
        }
    }
    out.join("\n")
}

pub fn screen_hash(text: &str) -> String {
    let stable = stable_screen(text);
    let digest = Sha256::digest(stable.as_bytes());
    format!("{digest:x}")
}

/// Ported from `omp-restart-idle::quiet`.
/// Returns `Ok(hash)` if the screen proves OMP is idle, has no overlay,
/// reports `0 active · 0 streaming`, and has an empty composer.
pub fn check_screen_quiet(text: &str) -> Result<String, String> {
    static RE_IDLE_COUNTS: OnceLock<Regex> = OnceLock::new();
    static RE_EMPTY_GUTTER: OnceLock<Regex> = OnceLock::new();
    static RE_CONT_ROW: OnceLock<Regex> = OnceLock::new();

    if text.contains("╭─ /") {
        return Err("an overlay or command menu is open".into());
    }
    let re_counts = RE_IDLE_COUNTS
        .get_or_init(|| Regex::new(r"(?m)· 0 active · 0 streaming(?: ·|$)").unwrap());
    if !re_counts.is_match(text) {
        return Err("status line does not show 0 active / 0 streaming".into());
    }
    let lines: Vec<&str> = text.lines().collect();
    let last_gutter = lines
        .iter()
        .enumerate()
        .filter(|(_, line)| line.starts_with('╰') && !line.starts_with("╰─"))
        .map(|(i, _)| i)
        .last();
    let Some(gi) = last_gutter else {
        return Err("composer is not proven empty".into());
    };
    let re_gutter = RE_EMPTY_GUTTER.get_or_init(|| Regex::new(r"^╰[IN]$").unwrap());
    if !re_gutter.is_match(lines[gi].trim_end()) {
        return Err("composer is not proven empty".into());
    }
    let re_cont = RE_CONT_ROW.get_or_init(|| Regex::new(r"^\s+\S").unwrap());
    if lines[gi + 1..].iter().any(|l| re_cont.is_match(l)) {
        return Err("composer has continuation rows (a multiline draft)".into());
    }
    Ok(screen_hash(text))
}

/// Ported from `omp-restart-idle::session_file`.
/// Must match exactly one transcript file under `<sessions_root>/*/*_<sid>.jsonl`,
/// whose header names the same `sid` and canonical `cwd`.
pub fn resolve_session_file(sessions_root: &Path, sid: &str, cwd: &str) -> Result<PathBuf, String> {
    if !is_uuid(sid) {
        return Err("invalid session UUID".into());
    }
    let suffix = format!("_{sid}.jsonl");
    let mut matches = Vec::new();
    let dirs = fs::read_dir(sessions_root)
        .map_err(|e| format!("cannot read sessions dir: {e}"))?;
    for entry in dirs.flatten() {
        let p = entry.path();
        if !p.is_dir() {
            continue;
        }
        let Ok(files) = fs::read_dir(&p) else { continue };
        for f in files.flatten() {
            let fp = f.path();
            if fp.file_name().and_then(|n| n.to_str()).is_some_and(|n| n.ends_with(&suffix)) {
                matches.push(fp);
            }
        }
    }
    if matches.len() != 1 {
        return Err(format!("expected one session file; found {}", matches.len()));
    }
    let path = fs::canonicalize(&matches[0]).unwrap_or_else(|_| matches[0].clone());
    let file = fs::File::open(&path)
        .map_err(|e| format!("unreadable session header: {e}"))?;
    let mut reader = BufReader::new(file);
    let want_cwd = fs::canonicalize(cwd).unwrap_or_else(|_| PathBuf::from(cwd));
    for _ in 0..8 {
        let mut line = String::new();
        let n = reader
            .read_line(&mut line)
            .map_err(|e| format!("unreadable session header: {e}"))?;
        if n == 0 || line.len() > 65_536 {
            break;
        }
        let record: Value = serde_json::from_str(&line)
            .map_err(|e| format!("unreadable session header: {e}"))?;
        let Some(obj) = record.as_object() else {
            break;
        };
        match obj.get("type").and_then(Value::as_str) {
            Some("session") => {
                let id_ok = obj.get("id").and_then(Value::as_str) == Some(sid);
                let header_cwd = obj.get("cwd").and_then(Value::as_str);
                let cwd_ok = header_cwd.is_some_and(|hc| {
                    fs::canonicalize(hc).unwrap_or_else(|_| PathBuf::from(hc)) == want_cwd
                });
                if id_ok && cwd_ok {
                    return Ok(path);
                }
                return Err("session header identity/cwd mismatch".into());
            }
            Some("title") => continue,
            _ => break,
        }
    }
    Err("no valid session header".into())
}

pub fn shell_quote(s: &str) -> String {
    if !s.is_empty()
        && s.bytes()
            .all(|b| b.is_ascii_alphanumeric() || b"-_./:@+=".contains(&b))
    {
        s.to_owned()
    } else {
        format!("'{}'", s.replace('\'', "'\\''"))
    }
}

pub fn build_resume_command(omp_bin: &Path, cwd: &str, session_file: &Path) -> String {
    let bin = omp_bin.to_string_lossy();
    let file = session_file.to_string_lossy();
    [
        shell_quote(&bin),
        "--allow-home".to_owned(),
        "--cwd".to_owned(),
        shell_quote(cwd),
        "--resume".to_owned(),
        shell_quote(&file),
    ]
    .join(" ")
}

#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub struct OmpLabel {
    pub pid: Option<u64>,
    pub session: Option<String>,
    pub title: Option<String>,
    pub at_ms: Option<u64>,
}

pub fn parse_omp_label(record: &Value) -> Option<OmpLabel> {
    let raw = record
        .pointer(&format!("/labels/{OMP_LABEL}"))
        .and_then(Value::as_str)?;
    let v: Value = serde_json::from_str(raw).ok()?;
    let obj = v.as_object()?;
    Some(OmpLabel {
        pid: obj.get("pid").and_then(Value::as_u64),
        session: obj.get("session").and_then(Value::as_str).map(str::to_owned),
        title: obj.get("title").and_then(Value::as_str).map(str::to_owned),
        at_ms: obj.get("at").and_then(Value::as_u64),
    })
}

/// Pure representation of a candidate OMP terminal for planning and testing.
#[derive(Clone, Debug)]
pub struct CandidateInput {
    pub terminal: String,
    pub pid: u64,
    pub sid: String,
    pub title: Option<String>,
    pub argv: Vec<String>,
    pub cwd: String,
    pub status_app: String,
    pub status_state: String,
    pub parent_name: String,
    pub label_pid: Option<u64>,
    pub child_busy: bool,
    pub focused: bool,
    pub last_active_ms: u64,
    pub quiet_for_secs: u64,
    pub screen_text: String,
    pub session_file: Result<PathBuf, String>,
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub enum SafetyVerdict {
    Eligible {
        tier: Tier,
        screen_hash: String,
        resume: PathBuf,
    },
    Skip(String),
}

pub fn evaluate_candidate(
    c: &CandidateInput,
    now_ms: u64,
    cfg: &ReaperSettings,
    omp_bin: &Path,
    pressure: PressureLevel,
    quiet_hours: bool,
    manual: bool,
) -> SafetyVerdict {
    let tier = classify_tier(c.last_active_ms, now_ms, cfg);
    if !manual && !tier_eligible(tier, pressure, quiet_hours) {
        return SafetyVerdict::Skip(format!(
            "tier {} protected under pressure {}",
            tier.as_str(),
            pressure.as_str()
        ));
    }
    if !manual && c.focused {
        return SafetyVerdict::Skip("terminal is currently focused".into());
    }
    if c.status_app != "omp" {
        return SafetyVerdict::Skip(format!("app is {:?}, not omp", c.status_app));
    }
    if !matches!(c.status_state.as_str(), "idle" | "done") {
        return SafetyVerdict::Skip(format!("status is {:?}, not idle/done", c.status_state));
    }
    if !is_uuid(&c.sid) || c.pid == 0 || c.label_pid != Some(c.pid) {
        return SafetyVerdict::Skip("session label does not match foreground omp process".into());
    }
    if cfg.excluded_sessions.iter().any(|id| id == &c.sid) {
        return SafetyVerdict::Skip("excluded session".into());
    }
    if !is_shell_name(&c.parent_name) {
        return SafetyVerdict::Skip(format!(
            "parent {:?} is not a shell; no shell to resume into",
            c.parent_name
        ));
    }
    if let Err(why) = plain_launch(&c.argv, omp_bin) {
        return SafetyVerdict::Skip(why);
    }
    if c.child_busy {
        return SafetyVerdict::Skip("child process is still running".into());
    }
    let resume = match &c.session_file {
        Ok(p) => p.clone(),
        Err(why) => return SafetyVerdict::Skip(why.clone()),
    };
    let hash = match check_screen_quiet(&c.screen_text) {
        Ok(h) => h,
        Err(why) => return SafetyVerdict::Skip(why),
    };
    if !manual && c.quiet_for_secs < cfg.quiet_window_secs {
        return SafetyVerdict::Skip(format!(
            "quiet window {}s < {}s",
            c.quiet_for_secs, cfg.quiet_window_secs
        ));
    }
    SafetyVerdict::Eligible {
        tier,
        screen_hash: hash,
        resume,
    }
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub struct PlannedReap {
    pub terminal: String,
    pub tier: Tier,
    pub last_active_ms: u64,
    pub screen_hash: String,
    pub resume: PathBuf,
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub struct SweepPlan {
    pub to_reap: Vec<PlannedReap>,
    pub skipped: Vec<(String, String)>,
}

/// Evaluates all candidates and returns eligible ones ordered coldest-tier first,
/// then oldest `last_active_ms` first, capped at `max_reaps_per_sweep`.
pub fn plan_sweep(
    candidates: &[CandidateInput],
    now_ms: u64,
    cfg: &ReaperSettings,
    omp_bin: &Path,
    pressure: PressureLevel,
    quiet_hours: bool,
) -> SweepPlan {
    let mut eligible = Vec::new();
    let mut skipped = Vec::new();
    for c in candidates {
        match evaluate_candidate(c, now_ms, cfg, omp_bin, pressure, quiet_hours, false) {
            SafetyVerdict::Eligible {
                tier,
                screen_hash,
                resume,
            } => eligible.push(PlannedReap {
                terminal: c.terminal.clone(),
                tier,
                last_active_ms: c.last_active_ms,
                screen_hash,
                resume,
            }),
            SafetyVerdict::Skip(why) => skipped.push((c.terminal.clone(), why)),
        }
    }
    eligible.sort_by_key(|p| (p.tier, p.last_active_ms));
    eligible.truncate(cfg.max_reaps_per_sweep);
    SweepPlan {
        to_reap: eligible,
        skipped,
    }
}

/// Append one JSONL decision record, rotating at `MAX_AUDIT_BYTES`.
pub fn append_audit(path: &Path, record: &Value) -> std::io::Result<()> {
    if let Some(parent) = path.parent() {
        fs::create_dir_all(parent)?;
    }
    if fs::metadata(path).is_ok_and(|m| m.len() >= MAX_AUDIT_BYTES) {
        let rotated = path.with_extension("jsonl.1");
        let _ = fs::rename(path, rotated);
    }
    let mut f = OpenOptions::new().create(true).append(true).open(path)?;
    writeln!(f, "{record}")
}

/// Process start time in ticks from `/proc/<pid>/stat` (field 22).
#[cfg(target_os = "linux")]
pub fn process_start_ticks(pid: u64) -> Option<u64> {
    let stat = fs::read_to_string(format!("/proc/{pid}/stat")).ok()?;
    let rest = stat.rsplit_once(')')?.1;
    rest.split_whitespace().nth(19)?.parse().ok()
}

#[cfg(not(target_os = "linux"))]
pub fn process_start_ticks(_pid: u64) -> Option<u64> {
    None
}

/// Parent process comm name from `/proc/<pid>/stat` + `/proc/<ppid>/comm`.
#[cfg(target_os = "linux")]
pub fn parent_process_name(pid: u64) -> String {
    let Ok(stat) = fs::read_to_string(format!("/proc/{pid}/stat")) else {
        return String::new();
    };
    let Some((_, rest)) = stat.rsplit_once(')') else {
        return String::new();
    };
    let Some(ppid) = rest.split_whitespace().nth(1) else {
        return String::new();
    };
    fs::read_to_string(format!("/proc/{ppid}/comm"))
        .map(|s| s.trim().to_owned())
        .unwrap_or_default()
}

#[cfg(not(target_os = "linux"))]
pub fn parent_process_name(_pid: u64) -> String {
    String::new()
}

/// True if `pid` has any direct child process on Linux.
#[cfg(target_os = "linux")]
pub fn has_busy_children(pid: u64) -> bool {
    let Ok(tasks) = fs::read_dir(format!("/proc/{pid}/task")) else {
        return false;
    };
    for task in tasks.flatten() {
        let children = task.path().join("children");
        if let Ok(text) = fs::read_to_string(children) {
            if !text.trim().is_empty() {
                return true;
            }
        }
    }
    false
}

#[cfg(not(target_os = "linux"))]
pub fn has_busy_children(_pid: u64) -> bool {
    false
}

pub fn pid_exists(pid: u64) -> bool {
    #[cfg(target_os = "linux")]
    {
        Path::new(&format!("/proc/{pid}")).exists()
    }
    #[cfg(not(target_os = "linux"))]
    {
        let _ = pid;
        false
    }
}

/// Send SIGTERM only — never SIGKILL.
#[cfg(unix)]
pub fn send_sigterm(pid: u64) -> std::io::Result<()> {
    let pid_i32 = i32::try_from(pid)
        .map_err(|_| std::io::Error::new(std::io::ErrorKind::InvalidInput, "pid overflow"))?;
    let rc = unsafe { libc::kill(pid_i32, libc::SIGTERM) };
    if rc == 0 {
        Ok(())
    } else {
        Err(std::io::Error::last_os_error())
    }
}

#[cfg(not(unix))]
pub fn send_sigterm(_pid: u64) -> std::io::Result<()> {
    Err(std::io::Error::new(
        std::io::ErrorKind::Unsupported,
        "SIGTERM unsupported on this platform",
    ))
}

/// Send a shell command into a terminal using herdr-core CLI with
/// `HC_TERMINAL_ID` removed so it is never wrapped in provenance tags.
pub fn send_shell_command(terminal: &str, command: &str) -> Result<(), String> {
    let output = crate::core_bin::command()
        .env_remove("HC_TERMINAL_ID")
        .args(["send", terminal, command, "--json"])
        .output()
        .map_err(|e| format!("failed to run hc send: {e}"))?;
    if output.status.success() {
        Ok(())
    } else {
        Err(format!(
            "hc send failed ({}): {}",
            output.status,
            String::from_utf8_lossy(&output.stderr).trim()
        ))
    }
}

/// Runtime state held on `AppWindow`.
pub struct State {
    pub activity: ActivityStore,
    pub activity_dirty: bool,
    pub last_reap_ms: u64,
    pub last_pressure: PressureSnapshot,
    pub last_level: PressureLevel,
    pub waking: HashSet<String>,
    pub sleeping: HashSet<String>,
    pub last_sweep_ms: u64,
    pub last_status: Value,
    pub wake_attempts: HashMap<String, u64>,
}

impl State {
    pub fn load(app_dir: &Path) -> Self {
        Self {
            activity: ActivityStore::load(&activity_path(app_dir)),
            activity_dirty: false,
            last_reap_ms: 0,
            last_pressure: PressureSnapshot::default(),
            last_level: PressureLevel::None,
            waking: HashSet::new(),
            sleeping: HashSet::new(),
            last_sweep_ms: 0,
            last_status: Value::Null,
            wake_attempts: HashMap::new(),
        }
    }

    pub fn save_activity_if_dirty(&mut self, app_dir: &Path) {
        if !self.activity_dirty {
            return;
        }
        if let Err(e) = self.activity.save(&activity_path(app_dir)) {
            tracing::warn!("reaper: cannot save activity: {e}");
        } else {
            self.activity_dirty = false;
        }
    }

    pub fn status_json(&self, cfg: &ReaperSettings, now: u64) -> Value {
        let qh = in_quiet_hours(local_hour(), cfg.quiet_hours_start, cfg.quiet_hours_end);
        let terminals: Vec<Value> = self
            .activity
            .terminals
            .iter()
            .map(|(addr, r)| {
                let tier = classify_tier(r.last_active_ms, now, cfg);
                json!({
                    "address": addr,
                    "tier": tier.as_str(),
                    "last_active_ms": r.last_active_ms,
                    "age_hours": ((now.saturating_sub(r.last_active_ms) as f64 / 3_600_000.0) * 100.0).round() / 100.0,
                    "status": r.status,
                    "turn": r.turn,
                    "child_busy": r.child_busy,
                    "quiet_for_secs": self.activity.quiet_for_secs(addr, now),
                })
            })
            .collect();
        json!({
            "enabled": cfg.enabled,
            "dry_run": cfg.dry_run,
            "pressure_level": self.last_level.as_str(),
            "pressure": self.last_pressure,
            "quiet_hours": qh,
            "quiet_window": [cfg.quiet_hours_start, cfg.quiet_hours_end],
            "hot_hours": cfg.hot_hours,
            "warm_hours": cfg.warm_hours,
            "waking": self.waking.iter().cloned().collect::<Vec<_>>(),
            "sleeping": self.sleeping.iter().cloned().collect::<Vec<_>>(),
            "terminals": terminals,
            "last_sweep_ms": self.last_sweep_ms,
            "last_reap_ms": self.last_reap_ms,
            "last_sweep": self.last_status,
        })
    }
}

/// Build a `CandidateInput` from a live core `terminal.get` record + screen text.
pub fn candidate_from_live(
    address: &str,
    record: &Value,
    screen_text: &str,
    focused: bool,
    last_active_ms: u64,
    quiet_for_secs: u64,
    sessions_root: &Path,
) -> Option<CandidateInput> {
    if address.contains('/') || is_dormant_record(record) {
        return None;
    }
    let status = record.get("status").or_else(|| record.get("report"))?;
    let status_app = status
        .get("app")
        .and_then(Value::as_str)
        .unwrap_or_default()
        .to_owned();
    if status_app != "omp" {
        return None;
    }
    let status_state = status
        .get("state")
        .and_then(Value::as_str)
        .unwrap_or_default()
        .to_owned();
    let fg = record.get("foreground")?;
    let pid = fg.get("pid").and_then(Value::as_u64).unwrap_or(0);
    let argv: Vec<String> = fg
        .get("argv")
        .and_then(Value::as_array)
        .map(|arr| {
            arr.iter()
                .filter_map(Value::as_str)
                .map(str::to_owned)
                .collect()
        })
        .unwrap_or_default();
    let cwd = fg
        .get("cwd")
        .and_then(Value::as_str)
        .or_else(|| record.get("cwd").and_then(Value::as_str))
        .unwrap_or_default()
        .to_owned();
    let omp = parse_omp_label(record);
    let sid = omp.as_ref().and_then(|l| l.session.clone()).unwrap_or_default();
    let title = omp.as_ref().and_then(|l| l.title.clone());
    let label_pid = omp.as_ref().and_then(|l| l.pid);
    let parent_name = if pid > 0 {
        parent_process_name(pid)
    } else {
        String::new()
    };
    let child_busy = pid > 0 && has_busy_children(pid);
    let session_file = resolve_session_file(sessions_root, &sid, &cwd);
    Some(CandidateInput {
        terminal: address.to_owned(),
        pid,
        sid,
        title,
        argv,
        cwd,
        status_app,
        status_state,
        parent_name,
        label_pid,
        child_busy,
        focused,
        last_active_ms,
        quiet_for_secs,
        screen_text: screen_text.to_owned(),
        session_file,
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    fn test_dir(name: &str) -> PathBuf {
        let dir = crate::test_tmp().join(format!(
            "herdr-reaper-test-{name}-{}-{}",
            std::process::id(),
            now_ms()
        ));
        let _ = fs::remove_dir_all(&dir);
        fs::create_dir_all(&dir).unwrap();
        dir
    }

    fn clean_screen(extra: &str) -> String {
        format!(
            "some output\n\
             nous-portal · deepseek · 0 active · 0 streaming · 42%\n\
             | Throughput ▁▂▃▄ 12.3 tps | ttfb 410ms | 1.2k tok | idle 3m\n\
             {extra}"
        )
    }

    fn base_candidate(resume: PathBuf) -> CandidateInput {
        CandidateInput {
            terminal: "t1".into(),
            pid: 4242,
            sid: "01a1474a-5656-750b-865e-f4e6e0bd74cb".into(),
            title: Some("test".into()),
            argv: vec!["/usr/bin/omp".into(), "--resume".into(), "01a1474a-5656-750b-865e-f4e6e0bd74cb".into()],
            cwd: "/tmp".into(),
            status_app: "omp".into(),
            status_state: "idle".into(),
            parent_name: "bash".into(),
            label_pid: Some(4242),
            child_busy: false,
            focused: false,
            last_active_ms: 0,
            quiet_for_secs: 120,
            screen_text: clean_screen("╰I"),
            session_file: Ok(resume),
        }
    }

    #[test]
    fn pressure_parsing_and_levels() {
        let cfg = ReaperSettings::default();
        let cpu = "some avg10=1.50 avg60=2.00 avg300=3.00 total=100\nfull avg10=0.00 avg60=0.00 avg300=0.00 total=0\n";
        let mem_none = "some avg10=0.10 avg60=1.00 avg300=0.50 total=10\nfull avg10=0.00 avg60=0.00 avg300=0.00 total=0\n";
        let mem_mild = "some avg10=5.00 avg60=12.00 avg300=4.00 total=10\nfull avg10=0.00 avg60=0.00 avg300=0.00 total=0\n";
        let mem_real = "some avg10=20.00 avg60=15.00 avg300=8.00 total=10\nfull avg10=6.50 avg60=3.00 avg300=1.00 total=0\n";
        let mem_severe = "some avg10=30.00 avg60=25.00 avg300=12.00 total=10\nfull avg10=16.00 avg60=8.00 avg300=2.00 total=0\n";
        let io = "some avg10=0.50 avg60=0.20 avg300=0.10 total=1\nfull avg10=0.10 avg60=0.10 avg300=0.05 total=1\n";
        let info_ok = "MemTotal: 64000000 kB\nMemAvailable: 32000000 kB\nSwapTotal: 16000000 kB\nSwapFree: 8000000 kB\n";
        let info_noswap = "MemTotal: 64000000 kB\nMemAvailable: 32000000 kB\nSwapTotal: 0 kB\nSwapFree: 0 kB\n";
        let info_lowswap = "MemTotal: 64000000 kB\nMemAvailable: 32000000 kB\nSwapTotal: 16000000 kB\nSwapFree: 300000 kB\n";

        assert_eq!(parse_pressure(cpu, mem_none, io, info_ok).level(&cfg), PressureLevel::None);
        assert_eq!(parse_pressure(cpu, mem_none, io, info_noswap).level(&cfg), PressureLevel::None);
        assert_eq!(parse_pressure(cpu, mem_mild, io, info_ok).level(&cfg), PressureLevel::Mild);
        assert_eq!(parse_pressure(cpu, mem_real, io, info_ok).level(&cfg), PressureLevel::Real);
        assert_eq!(parse_pressure(cpu, mem_severe, io, info_ok).level(&cfg), PressureLevel::Severe);
        assert_eq!(parse_pressure(cpu, mem_none, io, info_lowswap).level(&cfg), PressureLevel::Severe);
    }

    #[test]
    fn tiers_and_quiet_hours() {
        let cfg = ReaperSettings::default();
        let now = 48 * 3_600_000;
        assert_eq!(classify_tier(now - 2 * 3_600_000, now, &cfg), Tier::Hot);
        assert_eq!(classify_tier(now - 5 * 3_600_000, now, &cfg), Tier::Warm);
        assert_eq!(classify_tier(now - 8 * 3_600_000, now, &cfg), Tier::Cold);
        assert_eq!(classify_tier(now - 24 * 3_600_000, now, &cfg), Tier::Cold);

        assert!(in_quiet_hours(3, 3, 9));
        assert!(in_quiet_hours(8, 3, 9));
        assert!(!in_quiet_hours(9, 3, 9));
        assert!(!in_quiet_hours(2, 3, 9));
        assert!(in_quiet_hours(23, 22, 6));
        assert!(in_quiet_hours(5, 22, 6));
        assert!(!in_quiet_hours(12, 22, 6));
        assert!(!in_quiet_hours(4, 5, 5));

        assert!(!tier_eligible(Tier::Hot, PressureLevel::Mild, true));
        assert!(!tier_eligible(Tier::Hot, PressureLevel::Real, true));
        assert!(tier_eligible(Tier::Hot, PressureLevel::Severe, false));
        assert!(!tier_eligible(Tier::Warm, PressureLevel::Mild, true));
        assert!(tier_eligible(Tier::Warm, PressureLevel::Real, false));
        assert!(!tier_eligible(Tier::Cold, PressureLevel::None, false));
        assert!(tier_eligible(Tier::Cold, PressureLevel::None, true));
        assert!(tier_eligible(Tier::Cold, PressureLevel::Mild, false));
    }

    #[test]
    fn escalation_orders_coldest_and_oldest_first() {
        let cfg = ReaperSettings {
            max_reaps_per_sweep: 3,
            ..Default::default()
        };
        let now = 24 * 3_600_000;
        let omp = Path::new("/usr/bin/omp");
        let mk = |addr: &str, age_h: u64| {
            let mut c = base_candidate(PathBuf::from("/tmp/s.jsonl"));
            c.terminal = addr.into();
            c.last_active_ms = now - age_h * 3_600_000;
            c
        };
        let list = vec![
            mk("hot", 1),
            mk("warm-newer", 5),
            mk("cold-newer", 9),
            mk("cold-older", 16),
            mk("warm-older", 7),
        ];
        let severe = plan_sweep(&list, now, &cfg, omp, PressureLevel::Severe, false);
        let ids: Vec<&str> = severe.to_reap.iter().map(|p| p.terminal.as_str()).collect();
        assert_eq!(ids, vec!["cold-older", "cold-newer", "warm-older"]);

        let mild = plan_sweep(&list, now, &cfg, omp, PressureLevel::Mild, false);
        let mild_ids: Vec<&str> = mild.to_reap.iter().map(|p| p.terminal.as_str()).collect();
        assert_eq!(mild_ids, vec!["cold-older", "cold-newer"]);
    }

    #[test]
    fn plain_launch_table() {
        let omp = Path::new("/home/u/.local/bin/omp");
        let ok: &[&[&str]] = &[
            &["omp"],
            &["/usr/bin/omp", "--allow-home", "--cwd", "/tmp", "--resume", "abc"],
            &["/home/u/.local/bin/omp", "--resume=abc", "--goal=ship it"],
            &["omp", "--resume", "--allow-home", "initial prompt"],
        ];
        for argv in ok {
            let v: Vec<String> = argv.iter().map(|s| s.to_string()).collect();
            assert!(plain_launch(&v, omp).is_ok(), "expected ok for {v:?}");
        }
        let bad: &[&[&str]] = &[
            &[],
            &["custom-omp"],
            &["omp", "--config", "x.json"],
            &["omp", "--trusted-extension=foo"],
        ];
        for argv in bad {
            let v: Vec<String> = argv.iter().map(|s| s.to_string()).collect();
            assert!(plain_launch(&v, omp).is_err(), "expected err for {v:?}");
        }
    }

    #[test]
    fn screen_metrics_mask_and_quiet_checks() {
        let a = clean_screen("╰I");
        let b = a
            .replace("12.3 tps", "45.9 tps")
            .replace("410ms", "120ms")
            .replace("1.2k tok", "9.9k tok")
            .replace("idle 3m", "idle 15m");
        assert_eq!(screen_hash(&a), screen_hash(&b));
        assert!(check_screen_quiet(&a).is_ok());
        assert!(check_screen_quiet(&clean_screen("╰N")).is_ok());
        assert!(check_screen_quiet(&clean_screen("╭─ /help\n╰I")).is_err());
        assert!(check_screen_quiet(&clean_screen("╰I draft text")).is_err());
        assert!(check_screen_quiet(&clean_screen("╰I\n  continued")).is_err());
        assert!(
            check_screen_quiet(&a.replace("0 active · 0 streaming", "1 active · 0 streaming"))
                .is_err()
        );
    }

    #[test]
    fn session_file_resolution_checks_uniqueness_and_header() {
        let root = test_dir("sessions");
        let sid = "01a1474a-5656-750b-865e-f4e6e0bd74cb";
        let bucket = root.join("-tmp");
        fs::create_dir_all(&bucket).unwrap();
        let file = bucket.join(format!("2026-10-17_{sid}.jsonl"));

        // 0 matches
        assert!(resolve_session_file(&root, sid, "/tmp").is_err());

        // valid with leading title record
        fs::write(
            &file,
            format!(
                "{{\"type\":\"title\",\"title\":\"hi\"}}\n{{\"type\":\"session\",\"id\":\"{sid}\",\"cwd\":\"/tmp\"}}\n"
            ),
        )
        .unwrap();
        assert_eq!(
            resolve_session_file(&root, sid, "/tmp").unwrap(),
            fs::canonicalize(&file).unwrap()
        );
        // cwd mismatch
        assert!(resolve_session_file(&root, sid, "/var").is_err());

        // duplicate match
        let dup = root.join("-other");
        fs::create_dir_all(&dup).unwrap();
        fs::write(
            dup.join(format!("dup_{sid}.jsonl")),
            format!("{{\"type\":\"session\",\"id\":\"{sid}\",\"cwd\":\"/tmp\"}}\n"),
        )
        .unwrap();
        assert!(resolve_session_file(&root, sid, "/tmp").is_err());

        let _ = fs::remove_dir_all(&root);
    }

    #[test]
    fn safety_gates_reject_unsafe_candidates() {
        let cfg = ReaperSettings::default();
        let omp = Path::new("/usr/bin/omp");
        let now = 24 * 3_600_000;
        let ok = base_candidate(PathBuf::from("/tmp/s.jsonl"));
        assert!(matches!(
            evaluate_candidate(&ok, now, &cfg, omp, PressureLevel::Mild, false, false),
            SafetyVerdict::Eligible { tier: Tier::Cold, .. }
        ));

        let mut c = ok.clone();
        c.focused = true;
        assert!(matches!(evaluate_candidate(&c, now, &cfg, omp, PressureLevel::Mild, false, false), SafetyVerdict::Skip(_)));

        let mut c = ok.clone();
        c.status_state = "working".into();
        assert!(matches!(evaluate_candidate(&c, now, &cfg, omp, PressureLevel::Mild, false, false), SafetyVerdict::Skip(_)));

        let mut c = ok.clone();
        c.parent_name = "systemd".into();
        assert!(matches!(evaluate_candidate(&c, now, &cfg, omp, PressureLevel::Mild, false, false), SafetyVerdict::Skip(_)));

        let mut c = ok.clone();
        c.child_busy = true;
        assert!(matches!(evaluate_candidate(&c, now, &cfg, omp, PressureLevel::Mild, false, false), SafetyVerdict::Skip(_)));

        let mut c = ok.clone();
        c.quiet_for_secs = 10;
        assert!(matches!(evaluate_candidate(&c, now, &cfg, omp, PressureLevel::Mild, false, false), SafetyVerdict::Skip(_)));

        let mut c = ok.clone();
        c.label_pid = Some(999);
        assert!(matches!(evaluate_candidate(&c, now, &cfg, omp, PressureLevel::Mild, false, false), SafetyVerdict::Skip(_)));

        let mut cfg_ex = cfg.clone();
        cfg_ex.excluded_sessions.push(ok.sid.clone());
        assert!(matches!(evaluate_candidate(&ok, now, &cfg_ex, omp, PressureLevel::Mild, false, false), SafetyVerdict::Skip(_)));
    }

    #[test]
    fn resume_command_quotes_paths_and_settings_round_trip() {
        let cmd = build_resume_command(
            Path::new("/home/u/.local/bin/omp"),
            "/tmp/my dir's",
            Path::new("/home/u/.omp/agent/sessions/-tmp/a.jsonl"),
        );
        assert_eq!(
            cmd,
            "/home/u/.local/bin/omp --allow-home --cwd '/tmp/my dir'\\''s' --resume /home/u/.omp/agent/sessions/-tmp/a.jsonl"
        );

        let def = ReaperSettings::default();
        assert!(def.is_default());
        assert!(def.validate().is_ok());
        let custom = ReaperSettings {
            enabled: true,
            dry_run: false,
            hot_hours: 3.0,
            warm_hours: 6.0,
            excluded_sessions: vec!["abc".into()],
            ..Default::default()
        };
        let encoded = serde_json::to_string(&custom).unwrap();
        let decoded: ReaperSettings = serde_json::from_str(&encoded).unwrap();
        assert_eq!(decoded, custom);
    }

    #[test]
    fn activity_store_and_audit_log_persist() {
        let dir = test_dir("persist");
        let act = dir.join("activity.json");
        let mut store = ActivityStore::default();
        store.observe("t1", "idle", 1, false, 1000);
        store.observe_screen("t1", "hash1", 1000);
        assert_eq!(store.quiet_for_secs("t1", 61_000), Some(60));
        assert!(!store.observe_screen("t1", "hash1", 61_000));
        assert!(store.observe_screen("t1", "hash2", 62_000));
        assert_eq!(store.quiet_for_secs("t1", 62_000), Some(0));
        store.save(&act).unwrap();
        let reloaded = ActivityStore::load(&act);
        assert_eq!(reloaded, store);

        let audit = dir.join("decisions.jsonl");
        append_audit(&audit, &json!({"action": "would_reap", "terminal": "t1"})).unwrap();
        let text = fs::read_to_string(&audit).unwrap();
        assert!(text.contains("would_reap"));

        let _ = fs::remove_dir_all(&dir);
    }
}
