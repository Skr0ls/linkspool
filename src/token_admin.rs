//! Token administration compatible with the Python client state format.

use crate::state::{read_state, write_state, StateLock};
use base64::{engine::general_purpose::URL_SAFE_NO_PAD, Engine};
use serde_json::{json, Map, Value};
use sha2::{Digest, Sha256};
use std::path::Path;
use std::time::{SystemTime, UNIX_EPOCH};

enum Command {
    Issue { format: String, auth: String },
    Rotate,
    Revoke,
}

struct Request {
    command: Command,
    client: String,
    expires_in: Option<u64>,
}

enum Error {
    Operator(&'static str),
    State,
}

fn parse(args: &[String]) -> Result<Request, String> {
    let command = args
        .first()
        .ok_or("the following arguments are required: command")?;
    if !["issue", "rotate", "revoke"].contains(&command.as_str()) {
        return Err(format!("invalid command: {command}"));
    }
    let mut client = None;
    let mut format = None;
    let mut auth = "path".to_owned();
    let mut expires_in = None;
    let mut iter = args.iter().skip(1);
    while let Some(argument) = iter.next() {
        let (flag, inline) = argument
            .split_once('=')
            .map_or((argument.as_str(), None), |(a, b)| (a, Some(b)));
        match flag {
            "--format" if command == "issue" => {
                let value = match inline {
                    Some(value) => value,
                    None => iter
                        .next()
                        .ok_or("argument --format: expected one argument")?,
                };
                if !["plain", "base64"].contains(&value) {
                    return Err("argument --format: invalid choice".into());
                }
                format = Some(value.to_owned());
            }
            "--auth" if command == "issue" => {
                let value = match inline {
                    Some(value) => value,
                    None => iter
                        .next()
                        .ok_or("argument --auth: expected one argument")?,
                };
                if !["path", "bearer"].contains(&value) {
                    return Err("argument --auth: invalid choice".into());
                }
                auth = value.to_owned();
            }
            "--expires-in" if command != "revoke" => {
                let value = match inline {
                    Some(value) => value,
                    None => iter
                        .next()
                        .ok_or("argument --expires-in: expected one argument")?,
                };
                let value = value
                    .parse::<u64>()
                    .ok()
                    .filter(|value| *value > 0)
                    .ok_or("argument --expires-in: Expected a positive number of seconds.")?;
                expires_in = Some(value);
            }
            _ if argument.starts_with('-') => {
                return Err(format!("unrecognized arguments: {argument}"))
            }
            _ if client.is_none() => client = Some(argument.clone()),
            _ => return Err(format!("unrecognized arguments: {argument}")),
        }
    }
    let client = client.ok_or("the following arguments are required: client")?;
    let mut bytes = client.bytes();
    if client.len() > 64
        || !bytes.next().is_some_and(|b| b.is_ascii_alphanumeric())
        || !bytes.all(|b| b.is_ascii_alphanumeric() || b == b'-' || b == b'_')
    {
        return Err("Client name must be 1–64 letters, digits, dashes or underscores.".into());
    }
    let command = match command.as_str() {
        "issue" => Command::Issue {
            format: format.ok_or("the following arguments are required: --format")?,
            auth,
        },
        "rotate" => Command::Rotate,
        "revoke" => Command::Revoke,
        _ => return Err("invalid command".into()),
    };
    Ok(Request {
        command,
        client,
        expires_in,
    })
}

fn update(path: &Path, request: Request) -> Result<Option<(String, String)>, Error> {
    let _lock = StateLock::acquire(path, true).map_err(|_| Error::State)?;
    let mut clients = read_state(path).map_err(|_| Error::State)?;
    let mut record = match request.command {
        Command::Revoke => {
            if clients
                .shift_remove(&request.client)
                .is_some_and(|value| !value.is_null())
            {
                write_state(path, &clients).map_err(|_| Error::State)?;
            }
            return Ok(None);
        }
        Command::Issue { format, auth } => {
            if clients.contains_key(&request.client) {
                return Err(Error::Operator(
                    "Client already exists. Use rotate to replace its credential.",
                ));
            }
            let mut record = Map::new();
            record.insert("format".into(), json!(format));
            record.insert("auth".into(), json!(auth));
            record.insert("expires_at".into(), Value::Null);
            record
        }
        Command::Rotate => clients
            .get(&request.client)
            .ok_or(Error::Operator("Client does not exist."))?
            .as_object()
            .cloned()
            .ok_or(Error::State)?,
    };
    let now = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map_err(|_| Error::State)?
        .as_secs();
    if let Some(seconds) = request.expires_in {
        let expiry = now.checked_add(seconds).ok_or(Error::State)?;
        record.insert("expires_at".into(), json!(expiry));
    }
    let expiry = record.get("expires_at").ok_or(Error::State)?;
    if !expiry.is_null() {
        let expires = expiry
            .as_f64()
            .or_else(|| expiry.as_bool().map(|v| if v { 1.0 } else { 0.0 }))
            .ok_or(Error::State)?;
        if expires <= now as f64 {
            return Err(Error::Operator(
                "Credential has expired. Set a new lifetime with --expires-in.",
            ));
        }
    }
    let auth = record.get("auth").cloned();
    let mut random = [0u8; 32];
    getrandom::fill(&mut random).map_err(|_| Error::State)?;
    let token = URL_SAFE_NO_PAD.encode(random);
    let digest = Sha256::digest(token.as_bytes());
    let digest = digest
        .iter()
        .map(|byte| format!("{byte:02x}"))
        .collect::<String>();
    record.insert("digest".into(), json!(digest));
    clients.insert(request.client, Value::Object(record));
    write_state(path, &clients).map_err(|_| Error::State)?;
    let auth = if auth.ok_or(Error::State)? == "bearer" {
        "bearer"
    } else {
        "path"
    };
    Ok(Some((token, auth.to_owned())))
}

/// Run token administration with an explicit state path and public domain.
pub fn run(args: &[String], path: &Path, domain: &str) -> u8 {
    if args.iter().any(|arg| arg == "--help" || arg == "-h") {
        match args.first().map(String::as_str) {
            Some("issue") => println!("usage: token-admin issue [-h] [--expires-in SECONDS] --format {{plain,base64}} [--auth {{path,bearer}}] client"),
            Some("rotate") => println!("usage: token-admin rotate [-h] [--expires-in SECONDS] client"),
            Some("revoke") => println!("usage: token-admin revoke [-h] client"),
            _ => println!("usage: token-admin [-h] {{issue,rotate,revoke}} ..."),
        }
        return 0;
    }
    let request = match parse(args) {
        Ok(request) => request,
        Err(error) => {
            eprintln!("token-admin: error: {error}");
            return 2;
        }
    };
    if !matches!(request.command, Command::Revoke)
        && (domain.is_empty()
            || !domain
                .bytes()
                .all(|b| b.is_ascii_alphanumeric() || b == b'.' || b == b'-'))
    {
        eprintln!("token-admin: error: Set SUBSCRIPTION_DOMAIN to the public hostname.");
        return 2;
    }
    match update(path, request) {
        Ok(Some((token, auth))) => {
            if auth == "bearer" {
                println!("https://{domain}/sub\nAuthorization: Bearer {token}");
            } else {
                println!("https://{domain}/sub/{token}");
            }
            0
        }
        Ok(None) => 0,
        Err(Error::Operator(message)) => {
            eprintln!("{message}");
            1
        }
        Err(Error::State) => {
            eprintln!("Could not update client credentials.");
            1
        }
    }
}
