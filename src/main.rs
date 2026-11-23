use curl::easy::Easy;
use liberty_converter::{convert_profiles, encode_links, Format, ProfileEvent};
use serde_json::Value;
use std::cell::Cell;
use std::collections::HashMap;
use std::env;
use std::fs::{self, OpenOptions};
use std::io::Write;
#[cfg(unix)]
use std::os::unix::fs::OpenOptionsExt;
use std::path::{Path, PathBuf};
use std::process::ExitCode;
use std::time::{Duration, Instant};

const LIMIT: usize = 10 * 1024 * 1024;
const USAGE: &str = "usage: liberty-converter [-h] [--version] (--url URL | --input INPUT)\n                         [--output OUTPUT] [--format {plain,base64}]\n                         [--user-agent USER_AGENT] [--strict]";
const HELP: &str = "Convert Liberty Xray JSON to Shadowrocket-compatible URI lists\n\noptions:\n  -h, --help            show this help message and exit\n  --version             show program's version number and exit\n  --url URL             HTTPS subscription endpoint\n  --input INPUT         Local Xray JSON file\n  --output, -o OUTPUT   Output file (default: liberty.txt)\n  --format {plain,base64}\n                        Output encoding (default: plain)\n  --user-agent USER_AGENT\n                        HTTP User-Agent\n  --strict              Fail if any profile is skipped";

struct Options {
    input: Option<String>,
    url: Option<String>,
    output: String,
    format: Format,
    user_agent: String,
    strict: bool,
}

fn parse_args() -> Result<Option<Options>, String> {
    let mut opts = Options {
        input: None,
        url: None,
        output: "liberty.txt".into(),
        format: Format::Plain,
        user_agent: "Happ/1.0".into(),
        strict: false,
    };
    let mut args = env::args().skip(1);
    while let Some(arg) = args.next() {
        let (flag, inline) = if arg.starts_with("-o") && arg.len() > 2 {
            ("-o", Some(arg[2..].strip_prefix('=').unwrap_or(&arg[2..])))
        } else {
            arg.split_once('=')
                .map_or((arg.as_str(), None), |(k, v)| (k, Some(v)))
        };
        if let Some(value) = inline {
            if matches!(flag, "-h" | "--help" | "--version" | "--strict") {
                let display = if flag == "-h" || flag == "--help" {
                    "-h/--help"
                } else {
                    flag
                };
                return Err(format!(
                    "argument {display}: ignored explicit argument '{value}'"
                ));
            }
        }
        match flag {
            "-h" | "--help" => {
                println!("{USAGE}\n\n{HELP}");
                return Ok(None);
            }
            "--version" => {
                println!("liberty-converter {}", env!("CARGO_PKG_VERSION"));
                return Ok(None);
            }
            "--strict" if inline.is_none() => opts.strict = true,
            "--input" | "--url" | "--output" | "-o" | "--format" | "--user-agent" => {
                let value = match inline {
                    Some(v) => v.to_owned(),
                    None => args
                        .next()
                        .filter(|value| {
                            !value.starts_with('-') || value == "-" || value.parse::<f64>().is_ok()
                        })
                        .ok_or_else(|| format!("argument {flag}: expected one argument"))?,
                };
                match flag {
                    "--input" => { if opts.url.is_some() { return Err("argument --input: not allowed with argument --url".into()); } opts.input = Some(value); },
                    "--url" => { if opts.input.is_some() { return Err("argument --url: not allowed with argument --input".into()); } opts.url = Some(value); },
                    "--output" | "-o" => opts.output = value,
                    "--format" => opts.format = match value.as_str() { "plain" => Format::Plain, "base64" => Format::Base64, _ => return Err(format!("argument --format: invalid choice: '{value}' (choose from plain, base64)")) },
                    "--user-agent" => opts.user_agent = value,
                    _ => {}
                }
            }
            _ => return Err(format!("unrecognized arguments: {arg}")),
        }
    }
    if opts.input.is_none() && opts.url.is_none() {
        return Err("one of the arguments --url --input is required".into());
    }
    Ok(Some(opts))
}

fn download(url: &str, user_agent: &str) -> Result<Vec<u8>, String> {
    let mut current = url.to_owned();
    let deadline = Instant::now() + Duration::from_secs(30);
    let mut visited = HashMap::<String, usize>::new();
    loop {
        if !current.starts_with("https://") {
            return Err("Only HTTPS subscription URLs are accepted".into());
        }
        let remaining = deadline.saturating_duration_since(Instant::now());
        if remaining.is_zero() {
            return Err("Subscription request timed out".into());
        }
        let mut easy = Easy::new();
        easy.url(&current).map_err(|e| e.to_string())?;
        easy.useragent(user_agent).map_err(|e| e.to_string())?;
        easy.timeout(remaining).map_err(|e| e.to_string())?;
        if let Ok(cert) = env::var("SSL_CERT_FILE") {
            easy.cainfo(Path::new(&cert)).map_err(|e| e.to_string())?;
        }
        let mut headers = curl::easy::List::new();
        headers
            .append("Accept: application/json")
            .map_err(|e| e.to_string())?;
        easy.http_headers(headers).map_err(|e| e.to_string())?;
        let mut bytes = Vec::new();
        let mut oversized = false;
        let status = Cell::new(0u32);
        let outcome = {
            let mut transfer = easy.transfer();
            transfer
                .header_function(|header| {
                    if header.starts_with(b"HTTP/") {
                        if let Some(code) = header
                            .split(|b| b.is_ascii_whitespace())
                            .nth(1)
                            .and_then(|value| std::str::from_utf8(value).ok())
                            .and_then(|value| value.parse().ok())
                        {
                            status.set(code);
                        }
                    }
                    true
                })
                .map_err(|e| e.to_string())?;
            transfer
                .write_function(|chunk| {
                    if !(200..300).contains(&status.get()) {
                        return Ok(0);
                    }
                    if bytes.len() + chunk.len() > LIMIT {
                        oversized = true;
                        return Ok(0);
                    }
                    bytes.extend_from_slice(chunk);
                    Ok(chunk.len())
                })
                .map_err(|e| e.to_string())?;
            transfer.perform()
        };
        let status = easy.response_code().map_err(|e| e.to_string())?;
        if [301, 302, 303, 307, 308].contains(&status) {
            if let Some(next) = easy.redirect_url().map_err(|e| e.to_string())? {
                if visited.get(next).copied().unwrap_or(0) >= 4 || visited.len() >= 10 {
                    return Err("Subscription redirect limit exceeded".into());
                }
                *visited.entry(next.to_owned()).or_default() += 1;
                current = next.to_owned();
                continue;
            }
        }
        if status != 0 && !(200..300).contains(&status) {
            return Err(format!("Subscription request failed: HTTP {status}"));
        }
        if oversized {
            return Err("Subscription exceeds 10 MiB".into());
        }
        outcome.map_err(|e| format!("Subscription request failed: {e}"))?;
        return Ok(bytes);
    }
}

fn write_atomic(path: &Path, content: &[u8]) -> Result<PathBuf, String> {
    let parent = path
        .parent()
        .filter(|p| !p.as_os_str().is_empty())
        .unwrap_or_else(|| Path::new("."));
    fs::create_dir_all(parent).map_err(|e| e.to_string())?;
    for counter in 0..1000 {
        let temporary = parent.join(format!(".liberty-{}-{counter}.tmp", std::process::id()));
        let mut options = OpenOptions::new();
        options.write(true).create_new(true);
        #[cfg(unix)]
        options.mode(0o600);
        match options.open(&temporary) {
            Ok(mut file) => {
                let result = file
                    .write_all(content)
                    .and_then(|()| fs::rename(&temporary, path));
                if result.is_err() {
                    let _ = fs::remove_file(&temporary);
                }
                result.map_err(|e| e.to_string())?;
                return fs::canonicalize(path).map_err(|e| e.to_string());
            }
            Err(e) if e.kind() == std::io::ErrorKind::AlreadyExists => continue,
            Err(e) => return Err(e.to_string()),
        }
    }
    Err("Could not create temporary output".into())
}

// Match json.loads(bytes): detect a BOM or the zero-byte pattern in the first
// four bytes, then decode UTF-8, UTF-16, or UTF-32 before parsing JSON.
fn decode_json_bytes(bytes: &[u8]) -> Result<String, String> {
    let (data, width, little) = if bytes.starts_with(&[0, 0, 0xfe, 0xff]) {
        (&bytes[4..], 4, false)
    } else if bytes.starts_with(&[0xff, 0xfe, 0, 0]) {
        (&bytes[4..], 4, true)
    } else if bytes.starts_with(&[0xef, 0xbb, 0xbf]) {
        (&bytes[3..], 1, false)
    } else if bytes.starts_with(&[0xfe, 0xff]) {
        (&bytes[2..], 2, false)
    } else if bytes.starts_with(&[0xff, 0xfe]) {
        (&bytes[2..], 2, true)
    } else if bytes.len() >= 4 && bytes[..3] == [0, 0, 0] {
        (bytes, 4, false)
    } else if bytes.len() >= 4 && bytes[1..4] == [0, 0, 0] {
        (bytes, 4, true)
    } else if bytes.len() >= 2 && bytes[0] == 0 {
        (bytes, 2, false)
    } else if bytes.len() >= 2 && bytes[1] == 0 {
        (bytes, 2, true)
    } else {
        (bytes, 1, false)
    };
    match width {
        1 => String::from_utf8(data.to_vec()).map_err(|e| e.to_string()),
        2 => {
            let chunks = data.chunks_exact(2);
            if !chunks.remainder().is_empty() {
                return Err("Invalid UTF-16 input".into());
            }
            let words: Vec<u16> = chunks
                .map(|c| {
                    if little {
                        u16::from_le_bytes([c[0], c[1]])
                    } else {
                        u16::from_be_bytes([c[0], c[1]])
                    }
                })
                .collect();
            String::from_utf16(&words).map_err(|e| e.to_string())
        }
        4 => {
            let chunks = data.chunks_exact(4);
            if !chunks.remainder().is_empty() {
                return Err("Invalid UTF-32 input".into());
            }
            chunks
                .map(|c| {
                    let raw = [c[0], c[1], c[2], c[3]];
                    let code = if little {
                        u32::from_le_bytes(raw)
                    } else {
                        u32::from_be_bytes(raw)
                    };
                    char::from_u32(code).ok_or_else(|| "Invalid UTF-32 input".to_owned())
                })
                .collect()
        }
        _ => Err("Unsupported JSON encoding".into()),
    }
}

fn run(opts: Options) -> Result<(), String> {
    let bytes = if let Some(url) = opts.url {
        download(&url, &opts.user_agent)?
    } else if let Some(path) = opts.input {
        fs::read(&path).map_err(|error| {
            if let Some(number) = error.raw_os_error() {
                let description = error.to_string();
                let suffix = format!(" (os error {number})");
                let message = description.strip_suffix(&suffix).unwrap_or(&description);
                format!("[Errno {number}] {message}: '{path}'")
            } else {
                format!("{error}: '{path}'")
            }
        })?
    } else {
        return Err("Missing subscription source".into());
    };
    let decoded = decode_json_bytes(&bytes)?;
    let parsed: Value = serde_json::from_str(&decoded).map_err(|e| e.to_string())?;
    let profiles = parsed
        .as_array()
        .ok_or("Expected a JSON array of Xray profiles")?;
    eprintln!("Loaded {} profiles", profiles.len());
    let converted = convert_profiles(profiles);
    for event in &converted.events {
        match event {
            ProfileEvent::Converted(name) => eprintln!("[OK] {name}"),
            ProfileEvent::Skipped(name, reason) => eprintln!("[SKIP] {name}: {reason}"),
        }
    }
    if converted.links.is_empty() {
        return Err("No compatible nodes found".into());
    }
    if opts.strict && !converted.skipped.is_empty() {
        return Err(format!(
            "Strict mode: {} profiles were skipped",
            converted.skipped.len()
        ));
    }
    let content = encode_links(&converted.links, opts.format);
    let output = write_atomic(Path::new(&opts.output), content.as_bytes())?;
    println!(
        "\nExported {} nodes; skipped {} profiles",
        converted.links.len(),
        converted.skipped.len()
    );
    println!("Output: {}", output.display());
    Ok(())
}

fn main() -> ExitCode {
    if env::args().nth(1).as_deref() == Some("token-admin") {
        let args: Vec<_> = env::args().skip(2).collect();
        return ExitCode::from(liberty_converter::token_admin::run(
            &args,
            Path::new(liberty_converter::state::TOKENS),
            &env::var("SUBSCRIPTION_DOMAIN").unwrap_or_default(),
        ));
    }
    match parse_args() {
        Ok(None) => ExitCode::SUCCESS,
        Ok(Some(opts)) => match run(opts) {
            Ok(()) => ExitCode::SUCCESS,
            Err(error) => {
                eprintln!("ERROR: {error}");
                ExitCode::from(1)
            }
        },
        Err(error) => {
            eprintln!("{USAGE}\nliberty-converter: error: {error}");
            ExitCode::from(2)
        }
    }
}
