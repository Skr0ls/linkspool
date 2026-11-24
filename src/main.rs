use liberty_converter::fetch::{decode_json_bytes, download};
use liberty_converter::{convert_profiles, encode_links, Format, ProfileEvent};
use serde_json::Value;
use std::env;
use std::fs::{self, OpenOptions};
use std::io::Write;
#[cfg(unix)]
use std::os::unix::fs::OpenOptionsExt;
use std::path::{Path, PathBuf};
use std::process::ExitCode;

const USAGE: &str = "usage: liberty-converter [-h] [--version] (--url URL | --input INPUT)\n                         [--output OUTPUT] [--format {plain,base64}]\n                         [--user-agent USER_AGENT] [--strict]";
const HELP: &str = "Convert Xray outbound JSON to VLESS, Shadowsocks, and Hysteria 2 URI lists in plain text or Base64\n\noptions:\n  -h, --help            show this help message and exit\n  --version             show program's version number and exit\n  --url URL             HTTPS subscription endpoint\n  --input INPUT         Local Xray JSON file\n  --output, -o OUTPUT   Output file (default: liberty.txt)\n  --format {plain,base64}\n                        Output encoding (default: plain)\n  --user-agent USER_AGENT\n                        HTTP User-Agent\n  --strict              Fail if any profile is skipped";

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
    if env::args().nth(1).as_deref() == Some("serve") {
        if env::args().count() != 2 {
            eprintln!("unrecognized serve arguments");
            return ExitCode::from(2);
        }
        return match liberty_converter::serve::run(Default::default(), ([0, 0, 0, 0], 8080).into())
        {
            Ok(()) => ExitCode::SUCCESS,
            Err(error) => {
                eprintln!("serve_failed: {error}");
                ExitCode::from(1)
            }
        };
    }
    if env::args().nth(1).as_deref() == Some("__refresh-fetch") {
        return ExitCode::from(env::args().nth(2).map_or(1, |path| {
            liberty_converter::refresh::fetch_child(Path::new(&path))
        }));
    }
    if env::args().nth(1).as_deref() == Some("refresh") {
        if env::args().count() != 2 {
            eprintln!("unrecognized refresh arguments");
            return ExitCode::from(2);
        }
        return liberty_converter::refresh::run(Default::default());
    }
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
