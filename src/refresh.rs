//! Refresh the subscription independently of the HTTP serving process.

use crate::convert_profiles;
use crate::fetch::{decode_json_bytes, download_classified, FailureKind, DEFAULT_USER_AGENT};
use crate::state::{read_state, write_state, StateLock, SNAPSHOT, STATUS};
use serde_json::{json, Map, Value};
use std::collections::HashSet;
use std::env;
use std::fs;
use std::io::{self, Read, Write};
use std::path::{Path, PathBuf};
use std::process::{Command, ExitCode, Stdio};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::Arc;
use std::thread;
use std::time::{Duration, Instant, SystemTime, UNIX_EPOCH};
use unicode_normalization::UnicodeNormalization;

pub struct Paths {
    pub url: PathBuf,
    pub snapshot: PathBuf,
    pub status: PathBuf,
}

impl Default for Paths {
    fn default() -> Self {
        Self {
            url: "/run/secrets/liberty_url".into(),
            snapshot: SNAPSHOT.into(),
            status: STATUS.into(),
        }
    }
}

struct Settings {
    interval: u64,
    stale_after: u64,
    max_errors: usize,
    max_drop_percent: u64,
    required: HashSet<String>,
}

fn env_int(name: &str, default: u64, min: u64, max: u64) -> Result<u64, ()> {
    let value = match env::var(name) {
        Ok(value) => value.trim().parse().map_err(|_| ())?,
        Err(env::VarError::NotPresent) => default,
        Err(_) => return Err(()),
    };
    if value < min || value > max {
        return Err(());
    }
    Ok(value)
}

impl Settings {
    fn from_env() -> Result<Self, ()> {
        let mut required = HashSet::new();
        for protocol in env::var("REQUIRED_PROTOCOLS")
            .unwrap_or_default()
            .split(',')
            .map(str::trim)
            .filter(|v| !v.is_empty())
        {
            required.insert(
                match protocol {
                    "vless" => "vless",
                    "shadowsocks" => "ss",
                    "hysteria2" => "hysteria2",
                    _ => return Err(()),
                }
                .to_owned(),
            );
        }
        Ok(Self {
            interval: env_int("REFRESH_INTERVAL_SECONDS", 1800, 1, u64::MAX)?,
            stale_after: env_int("STALE_AFTER_SECONDS", 7200, 1, u64::MAX)?,
            max_errors: usize::try_from(env_int("MAX_CONVERSION_ERRORS", 0, 0, u64::MAX)?)
                .map_err(|_| ())?,
            max_drop_percent: env_int("MAX_NODE_DROP_PERCENT", 30, 0, 100)?,
            required,
        })
    }
}

fn now() -> io::Result<u64> {
    Ok(SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map_err(io::Error::other)?
        .as_secs())
}

fn wait(stop: &AtomicBool, duration: Duration) -> bool {
    let start = Instant::now();
    while !stop.load(Ordering::Relaxed) && start.elapsed() < duration {
        thread::sleep(
            duration
                .saturating_sub(start.elapsed())
                .min(Duration::from_millis(50)),
        );
    }
    stop.load(Ordering::Relaxed)
}

/// Fetch child entry point. The parent can kill this process during any network operation.
pub fn fetch_child(url_path: &Path) -> u8 {
    let Ok(url) = fs::read_to_string(url_path) else {
        return 1;
    };
    let url = url.trim();
    if url.is_empty() {
        return 1;
    }
    let mut failure = FailureKind::Permanent;
    let agent = env::var("UPSTREAM_USER_AGENT").unwrap_or_else(|_| DEFAULT_USER_AGENT.to_owned());
    let bytes = match download_classified(url, &agent, &mut failure) {
        Ok(bytes) => bytes,
        Err(_) => {
            return match failure {
                FailureKind::Permanent => 1,
                FailureKind::Transient => 2,
                FailureKind::Timeout => 3,
            }
        }
    };
    let Ok(decoded) = decode_json_bytes(&bytes) else {
        return 1;
    };
    let Ok(Value::Array(_)) = serde_json::from_str::<Value>(&decoded) else {
        return 1;
    };
    if io::stdout().write_all(&bytes).is_err() {
        return 1;
    }
    0
}

fn fetch_once(url: &Path, stop: &AtomicBool) -> io::Result<(u8, Vec<u8>)> {
    let mut child = Command::new(env::current_exe()?)
        .arg("__refresh-fetch")
        .arg(url)
        .stdout(Stdio::piped())
        .stderr(Stdio::null())
        .spawn()?;
    let mut stdout = child
        .stdout
        .take()
        .ok_or_else(|| io::Error::other("Missing fetch output"))?;
    let reader = thread::spawn(move || {
        let mut bytes = Vec::new();
        stdout.read_to_end(&mut bytes).map(|_| bytes)
    });
    let started = Instant::now();
    let code = loop {
        if stop.load(Ordering::Relaxed) || started.elapsed() >= Duration::from_secs(30) {
            let _ = child.kill();
            child.wait()?;
            break if stop.load(Ordering::Relaxed) { 4 } else { 3 };
        }
        if let Some(status) = child.try_wait()? {
            break status.code().unwrap_or(1) as u8;
        }
        thread::sleep(Duration::from_millis(50));
    };
    let bytes = reader
        .join()
        .map_err(|_| io::Error::other("Fetch reader failed"))??;
    Ok((code, bytes))
}

fn fetch_with_retries(url: &Path, stop: &AtomicBool) -> io::Result<Option<Vec<Value>>> {
    for delay in [0, 5, 15] {
        if wait(stop, Duration::from_secs(delay)) {
            return Ok(None);
        }
        let (code, bytes) = fetch_once(url, stop)?;
        match code {
            0 => {
                let decoded = decode_json_bytes(&bytes).map_err(io::Error::other)?;
                let value: Value = serde_json::from_str(&decoded).map_err(io::Error::other)?;
                return Ok(value.as_array().cloned());
            }
            2 => println!("refresh_download_retryable_failure"),
            3 => println!("refresh_download_timeout"),
            _ => break,
        }
    }
    Ok(None)
}

fn counts(links: &[String]) -> Option<Map<String, Value>> {
    let mut counts = Map::new();
    for link in links {
        if link.bytes().any(|b| b <= 32 || b == 127) {
            return None;
        }
        let (scheme, rest) = link.split_once("://")?;
        if !["vless", "ss", "hysteria2"].contains(&scheme) {
            return None;
        }
        let authority = rest.split(['/', '?', '#']).next()?.rsplit('@').next()?;
        let netloc = authority.replace(['@', ':', '#', '?'], "");
        let normalized: String = netloc.nfkc().collect();
        if netloc != normalized && normalized.contains(['/', '?', '#', '@', ':']) {
            return None;
        }
        let (host, port) = authority.rsplit_once(':')?;
        if host.is_empty() || host == "[]" || port.parse::<u16>().ok().filter(|p| *p > 0).is_none()
        {
            return None;
        }
        if let Some(bracketed) = host.strip_prefix('[') {
            let address = bracketed.strip_suffix(']')?;
            let (base, zone) = address
                .split_once('%')
                .map_or((address, None), |(base, zone)| (base, Some(zone)));
            let ipv6 = !zone.is_some_and(|zone| zone.is_empty() || zone.contains('%'))
                && base.parse::<std::net::Ipv6Addr>().is_ok();
            let future = address
                .strip_prefix('v')
                .and_then(|value| value.split_once('.'))
                .is_some_and(|(version, rest)| {
                    !version.is_empty()
                        && version.bytes().all(|b| b.is_ascii_hexdigit())
                        && !rest.is_empty()
                });
            if !ipv6 && !future {
                return None;
            }
        } else if host.contains(['[', ']']) {
            return None;
        }
        let old = counts.get(scheme).and_then(Value::as_u64).unwrap_or(0);
        counts.insert(scheme.to_owned(), json!(old + 1));
    }
    Some(counts)
}

fn refresh_once(settings: &Settings, paths: &Paths, stop: &AtomicBool) -> io::Result<()> {
    let _guard = match StateLock::acquire(&paths.snapshot, false) {
        Ok(guard) => guard,
        Err(error) if error.kind() == io::ErrorKind::WouldBlock => {
            println!("refresh_already_running");
            return Ok(());
        }
        Err(error) => return Err(error),
    };
    let mut previous = read_state(&paths.snapshot)?;
    let started = now()?;
    let previous_status = read_state(&paths.status)?;
    let started_at = previous_status
        .get("started_at")
        .and_then(Value::as_u64)
        .unwrap_or(started);
    if previous_status.is_empty() {
        write_state(
            &paths.status,
            &Map::from_iter([("started_at".into(), json!(started_at))]),
        )?;
    }
    let mut status = Map::from_iter([
        ("started_at".into(), json!(started_at)),
        ("last_attempt".into(), json!(started)),
        ("successful".into(), json!(0)),
        ("intentional_skips".into(), json!(0)),
        ("conversion_errors".into(), json!(0)),
    ]);
    let configs = fetch_with_retries(&paths.url, stop)?;
    if stop.load(Ordering::Relaxed) {
        return Ok(());
    }
    let mut outcome = "refresh_download_failed";
    if let Some(configs) = configs {
        let converted = convert_profiles(&configs);
        let intentional = converted
            .skipped
            .iter()
            .filter(|(_, reason)| reason == "Section header" || reason == "Balancer profile")
            .count();
        let errors = converted.skipped.len() - intentional;
        status.insert("intentional_skips".into(), json!(intentional));
        status.insert("conversion_errors".into(), json!(errors));
        let counts = counts(&converted.links).unwrap_or_default();
        let old_count = match previous.get("links") {
            None => 0,
            Some(Value::Array(links)) => links.len(),
            _ => return Err(io::Error::other("Invalid snapshot links")),
        };
        let drop = old_count.saturating_sub(converted.links.len());
        if !counts.is_empty()
            && settings.required.iter().all(|key| counts.contains_key(key))
            && errors <= settings.max_errors
            && 100u128 * drop as u128 <= settings.max_drop_percent as u128 * old_count as u128
        {
            if stop.load(Ordering::Relaxed) {
                return Ok(());
            }
            previous = Map::from_iter([
                ("links".into(), json!(converted.links)),
                ("counts".into(), Value::Object(counts)),
                ("published_at".into(), json!(now()?)),
            ]);
            write_state(&paths.snapshot, &previous)?;
            status.insert("successful".into(), json!(1));
            outcome = "refresh_published";
        } else {
            outcome = "refresh_candidate_rejected";
        }
    }
    if stop.load(Ordering::Relaxed) && outcome != "refresh_published" {
        return Ok(());
    }
    write_state(&paths.status, &status)?;
    println!("{outcome}");
    let last = previous
        .get("published_at")
        .and_then(Value::as_u64)
        .unwrap_or(started_at);
    if now()?.saturating_sub(last) >= settings.stale_after {
        println!("WARNING subscription_stale");
    }
    Ok(())
}

/// Run the worker with deployment paths or isolated paths in integration tests.
pub fn run(paths: Paths) -> ExitCode {
    let settings = match Settings::from_env() {
        Ok(value) => value,
        Err(()) => {
            eprintln!("invalid_refresh_settings");
            return ExitCode::from(1);
        }
    };
    let stop = Arc::new(AtomicBool::new(false));
    #[cfg(unix)]
    {
        use signal_hook::consts::signal::{SIGINT, SIGTERM};
        if signal_hook::flag::register(SIGTERM, Arc::clone(&stop)).is_err()
            || signal_hook::flag::register(SIGINT, Arc::clone(&stop)).is_err()
        {
            eprintln!("refresh_failed");
            return ExitCode::from(1);
        }
    }
    while !stop.load(Ordering::Relaxed) {
        if refresh_once(&settings, &paths, &stop).is_err() {
            eprintln!("refresh_failed");
        }
        if wait(&stop, Duration::from_secs(settings.interval)) {
            break;
        }
    }
    ExitCode::SUCCESS
}

#[cfg(test)]
mod tests {
    use super::counts;

    #[test]
    fn validates_bracketed_addresses_before_publication() {
        assert!(counts(&["vless://id@[2001:db8::1]:443?x=y".into()]).is_some());
        assert!(counts(&["vless://id@[broken]:443?x=y".into()]).is_none());
        assert!(counts(&["vless://id@[broken:443?x=y".into()]).is_none());
        assert!(counts(&["vless://id@[2001:db8::1%]:443?x=y".into()]).is_none());
        assert!(counts(&["vless://id@node／name:443?x=y".into()]).is_none());
        assert!(counts(&["vless://id@[v1.foo%]:443?x=y".into()]).is_some());
    }
}
