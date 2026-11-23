//! Read-only subscription and metrics HTTP service.

use crate::{encode_links, state, Format};
use axum::{
    body::{Body, Bytes},
    extract::State,
    http::{header, Method, Request, Response, StatusCode},
    Router,
};
use percent_encoding::percent_decode_str;
use serde_json::{Map, Value};
use sha2::{Digest, Sha256};
#[cfg(unix)]
use std::os::unix::fs::MetadataExt;
use std::{
    collections::HashMap,
    fs::{self, File, Metadata},
    future::IntoFuture,
    io::{self, Read},
    net::SocketAddr,
    path::{Path, PathBuf},
    sync::Arc,
    time::{Duration, SystemTime, UNIX_EPOCH},
};
use tokio::sync::Mutex;

/// Deployment paths for the read-only server.
pub struct Paths {
    pub snapshot: PathBuf,
    pub status: PathBuf,
    pub tokens: PathBuf,
}

impl Default for Paths {
    fn default() -> Self {
        Self {
            snapshot: state::SNAPSHOT.into(),
            status: state::STATUS.into(),
            tokens: state::TOKENS.into(),
        }
    }
}

#[derive(Clone, PartialEq, Eq)]
struct Identity {
    length: u64,
    modified: SystemTime,
    #[cfg(unix)]
    device: u64,
    #[cfg(unix)]
    inode: u64,
    #[cfg(unix)]
    changed: (i64, i64),
}

impl Identity {
    fn of(metadata: &Metadata) -> io::Result<Self> {
        Ok(Self {
            length: metadata.len(),
            modified: metadata.modified()?,
            #[cfg(unix)]
            device: metadata.dev(),
            #[cfg(unix)]
            inode: metadata.ino(),
            #[cfg(unix)]
            changed: (metadata.ctime(), metadata.ctime_nsec()),
        })
    }
}

#[derive(Clone)]
struct Entry<T> {
    identity: Identity,
    value: T,
}

struct Cache<T> {
    entry: Mutex<Option<Entry<T>>>,
}

impl<T: Clone + Send + 'static> Cache<T> {
    fn new() -> Self {
        Self {
            entry: Mutex::new(None),
        }
    }

    async fn load(&self, path: &Path, decode: fn(&[u8]) -> io::Result<T>) -> io::Result<Option<T>> {
        let mut guard = self.entry.lock().await;
        let path = path.to_owned();
        let previous = guard.clone();
        let entry = tokio::task::spawn_blocking(move || load_file(&path, previous, decode))
            .await
            .map_err(io::Error::other)??;
        let value = entry.as_ref().map(|entry| entry.value.clone());
        *guard = entry;
        Ok(value)
    }
}

fn load_file<T: Clone>(
    path: &Path,
    previous: Option<Entry<T>>,
    decode: fn(&[u8]) -> io::Result<T>,
) -> io::Result<Option<Entry<T>>> {
    for _ in 0..64 {
        let metadata = match fs::metadata(path) {
            Ok(metadata) => metadata,
            Err(error) if error.kind() == io::ErrorKind::NotFound => return Ok(None),
            Err(error) => return Err(error),
        };
        let identity = Identity::of(&metadata)?;
        if previous
            .as_ref()
            .is_some_and(|entry| entry.identity == identity)
        {
            return Ok(previous);
        }
        let mut file = match File::open(path) {
            Ok(file) => file,
            Err(error) if error.kind() == io::ErrorKind::NotFound => continue,
            Err(error) => return Err(error),
        };
        let opened = Identity::of(&file.metadata()?)?;
        let mut bytes = Vec::new();
        file.read_to_end(&mut bytes)?;
        if opened != Identity::of(&file.metadata()?)? {
            continue;
        }
        let current = match fs::metadata(path) {
            Ok(metadata) => Identity::of(&metadata)?,
            Err(error) if error.kind() == io::ErrorKind::NotFound => continue,
            Err(error) => return Err(error),
        };
        if opened != current {
            continue;
        }
        let value = decode(&bytes)?;
        return Ok(Some(Entry {
            identity: opened,
            value,
        }));
    }
    Err(io::Error::other("State changed repeatedly during read"))
}

#[derive(Clone)]
struct Snapshot {
    plain: Bytes,
    base64: Bytes,
}

fn object(bytes: &[u8]) -> io::Result<Map<String, Value>> {
    let value: Value = serde_json::from_slice(bytes).map_err(io::Error::other)?;
    value
        .as_object()
        .cloned()
        .ok_or_else(|| io::Error::other("Invalid service state"))
}

fn decode_snapshot(bytes: &[u8]) -> io::Result<Option<Snapshot>> {
    let state = object(bytes)?;
    let Some(links) = state.get("links") else {
        return Ok(None);
    };
    if links.is_null()
        || links == &Value::Bool(false)
        || links == ""
        || links == &serde_json::json!([])
    {
        return Ok(None);
    }
    let links = match links {
        Value::Array(links) => links
            .iter()
            .map(|v| {
                v.as_str()
                    .map(str::to_owned)
                    .ok_or_else(|| io::Error::other("Invalid snapshot link"))
            })
            .collect::<io::Result<Vec<_>>>()?,
        Value::String(links) => links.chars().map(|c| c.to_string()).collect(),
        Value::Object(links) => links.keys().cloned().collect(),
        _ => return Err(io::Error::other("Invalid snapshot links")),
    };
    if links.is_empty() {
        return Ok(None);
    }
    Ok(Some(Snapshot {
        plain: Bytes::from(encode_links(&links, Format::Plain)),
        base64: Bytes::from(encode_links(&links, Format::Base64)),
    }))
}

fn decode_tokens(bytes: &[u8]) -> io::Result<Arc<HashMap<String, Map<String, Value>>>> {
    let mut result = HashMap::new();
    for value in object(bytes)?.values() {
        let record = value
            .as_object()
            .ok_or_else(|| io::Error::other("Invalid token record"))?;
        match record
            .get("digest")
            .ok_or_else(|| io::Error::other("Missing token digest"))?
        {
            Value::String(digest) => {
                result.insert(digest.to_owned(), record.clone());
            }
            Value::Null | Value::Bool(_) | Value::Number(_) => {}
            _ => return Err(io::Error::other("Invalid token digest")),
        }
    }
    Ok(Arc::new(result))
}

struct App {
    paths: Paths,
    snapshots: Cache<Option<Snapshot>>,
    tokens: Cache<Arc<HashMap<String, Map<String, Value>>>>,
}

impl App {
    fn new(paths: Paths) -> Self {
        Self {
            paths,
            snapshots: Cache::new(),
            tokens: Cache::new(),
        }
    }

    async fn authorize(&self, path: &str, authorization: &str) -> io::Result<Option<String>> {
        let (auth, token) = if let Some(token) = path.strip_prefix("/sub/") {
            ("path", token)
        } else if path == "/sub" && authorization.starts_with("Bearer ") {
            ("bearer", &authorization[7..])
        } else {
            return Ok(None);
        };
        if token.len() != 43
            || !token
                .bytes()
                .all(|c| c.is_ascii_alphanumeric() || c == b'_' || c == b'-')
        {
            return Ok(None);
        }
        let digest = Sha256::digest(token.as_bytes())
            .iter()
            .map(|byte| format!("{byte:02x}"))
            .collect::<String>();
        let Some(index) = self.tokens.load(&self.paths.tokens, decode_tokens).await? else {
            return Ok(None);
        };
        let Some(record) = index.get(&digest) else {
            return Ok(None);
        };
        if record
            .get("auth")
            .ok_or_else(|| io::Error::other("Missing token auth"))?
            != auth
        {
            return Ok(None);
        }
        let expiry = record
            .get("expires_at")
            .ok_or_else(|| io::Error::other("Missing token expiry"))?;
        if !expiry.is_null() {
            let expiry = expiry
                .as_f64()
                .or_else(|| expiry.as_bool().map(|b| if b { 1.0 } else { 0.0 }))
                .ok_or_else(|| io::Error::other("Invalid token expiry"))?;
            let now = SystemTime::now()
                .duration_since(UNIX_EPOCH)
                .map_err(io::Error::other)?
                .as_secs_f64();
            if expiry <= now {
                return Ok(None);
            }
        }
        let format_value = record
            .get("format")
            .ok_or_else(|| io::Error::other("Invalid token format"))?;
        if format_value.is_null() {
            return Ok(None);
        }
        let format = format_value
            .as_str()
            .ok_or_else(|| io::Error::other("Invalid token format"))?;
        Ok(Some(format.to_owned()))
    }
}

fn python_scalar(value: Option<&Value>) -> io::Result<String> {
    match value {
        None => Ok("0".into()),
        Some(Value::String(s)) if s.is_ascii() => Ok(s.clone()),
        Some(Value::Number(number)) => Ok(number.to_string()),
        Some(Value::Null) => Ok("None".into()),
        Some(Value::Bool(value)) => Ok(if *value { "True" } else { "False" }.into()),
        _ => Err(io::Error::other("Invalid metric value")),
    }
}

fn metrics(snapshot: &Path, status: &Path) -> io::Result<Bytes> {
    let published = state::read_state(snapshot)?;
    let status = state::read_state(status)?;
    let stale = std::env::var("STALE_AFTER_SECONDS")
        .unwrap_or_else(|_| "7200".into())
        .trim()
        .parse::<i64>()
        .map_err(io::Error::other)?;
    let mut output = String::new();
    for (name, value) in [
        (
            "last_success_timestamp_seconds",
            published.get("published_at"),
        ),
        (
            "worker_first_attempt_timestamp_seconds",
            status.get("started_at"),
        ),
        ("last_attempt_timestamp_seconds", status.get("last_attempt")),
        ("last_attempt_successful", status.get("successful")),
        (
            "last_attempt_intentional_skips",
            status.get("intentional_skips"),
        ),
        (
            "last_attempt_conversion_errors",
            status.get("conversion_errors"),
        ),
    ] {
        output.push_str(&format!(
            "liberty_subscription_{name} {}\n",
            python_scalar(value)?
        ));
    }
    output.push_str(&format!(
        "liberty_subscription_stale_after_seconds {stale}\n"
    ));
    let counts = match published.get("counts") {
        None => None,
        Some(value) => Some(
            value
                .as_object()
                .ok_or_else(|| io::Error::other("Invalid node counts"))?,
        ),
    };
    for scheme in ["vless", "ss", "hysteria2"] {
        output.push_str(&format!(
            "liberty_subscription_nodes{{protocol=\"{scheme}\"}} {}\n",
            python_scalar(counts.and_then(|counts| counts.get(scheme)))?
        ));
    }
    Ok(Bytes::from(output))
}

fn response(status: StatusCode, body: Bytes, content_type: &'static str) -> Response<Body> {
    let mut response = Response::new(Body::from(body.clone()));
    *response.status_mut() = status;
    response.headers_mut().insert(
        header::CONTENT_TYPE,
        header::HeaderValue::from_static(content_type),
    );
    response.headers_mut().insert(
        header::CACHE_CONTROL,
        header::HeaderValue::from_static("no-store"),
    );
    if let Ok(length) = header::HeaderValue::from_str(&body.len().to_string()) {
        response
            .headers_mut()
            .insert(header::CONTENT_LENGTH, length);
    }
    response
}

async fn dispatch(State(app): State<Arc<App>>, request: Request<Body>) -> Response<Body> {
    let default_type = "text/plain; charset=utf-8";
    let not_found = || {
        response(
            StatusCode::NOT_FOUND,
            Bytes::from_static(b"Not found\n"),
            default_type,
        )
    };
    if request.method() != Method::GET {
        return not_found();
    }
    let path = percent_decode_str(request.uri().path()).decode_utf8_lossy();
    let result: io::Result<Option<(Bytes, &'static str)>> = if path == "/metrics" {
        let snapshot = app.paths.snapshot.clone();
        let status = app.paths.status.clone();
        match tokio::task::spawn_blocking(move || metrics(&snapshot, &status)).await {
            Ok(value) => {
                value.map(|bytes| Some((bytes, "text/plain; version=0.0.4; charset=utf-8")))
            }
            Err(error) => Err(io::Error::other(error)),
        }
    } else {
        let mut values = request.headers().get_all(header::AUTHORIZATION).iter();
        let first = values
            .next()
            .and_then(|value| value.to_str().ok())
            .unwrap_or("");
        let authorization = if values.next().is_some() { "" } else { first };
        match app.authorize(&path, authorization).await {
            Ok(None) => return not_found(),
            Ok(Some(format)) => match app
                .snapshots
                .load(&app.paths.snapshot, decode_snapshot)
                .await
            {
                Ok(Some(Some(snapshot))) => match format.as_str() {
                    "plain" => Ok(Some((snapshot.plain, default_type))),
                    "base64" => Ok(Some((snapshot.base64, default_type))),
                    _ => Ok(None),
                },
                Ok(_) => Ok(None),
                Err(error) => Err(error),
            },
            Err(error) => Err(error),
        }
    };
    match result {
        Ok(Some((bytes, content_type))) => response(StatusCode::OK, bytes, content_type),
        Ok(None) | Err(_) => response(
            StatusCode::SERVICE_UNAVAILABLE,
            Bytes::from_static(b"Subscription unavailable\n"),
            default_type,
        ),
    }
}

async fn shutdown() {
    #[cfg(unix)]
    {
        if let Ok(mut term) =
            tokio::signal::unix::signal(tokio::signal::unix::SignalKind::terminate())
        {
            tokio::select! { _ = term.recv() => {}, _ = tokio::signal::ctrl_c() => {} }
            return;
        }
    }
    let _ = tokio::signal::ctrl_c().await;
}

/// Run Axum on a single-thread Tokio runtime until a shutdown signal is received.
pub fn run(paths: Paths, address: SocketAddr) -> io::Result<()> {
    let runtime = tokio::runtime::Builder::new_current_thread()
        .enable_all()
        .build()?;
    let result = runtime.block_on(async move {
        let listener = tokio::net::TcpListener::bind(address).await?;
        let app = Router::new()
            .fallback(dispatch)
            .with_state(Arc::new(App::new(paths)));
        let (signal, received) = tokio::sync::oneshot::channel::<()>();
        let server = axum::serve(listener, app)
            .with_graceful_shutdown(async {
                let _ = received.await;
            })
            .into_future();
        tokio::pin!(server);
        tokio::select! {
            result = &mut server => result,
            _ = async {
                shutdown().await;
                let _ = signal.send(());
                tokio::time::sleep(Duration::from_secs(9)).await;
            } => Ok(()),
        }
    });
    runtime.shutdown_timeout(Duration::ZERO);
    result
}
