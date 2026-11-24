use curl::easy::Easy;
use std::{
    cell::Cell,
    collections::HashMap,
    env,
    path::Path,
    time::{Duration, Instant},
};

const LIMIT: usize = 10 * 1024 * 1024;

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum FailureKind {
    Permanent,
    Transient,
    Timeout,
}

pub const DEFAULT_USER_AGENT: &str = "Happ/1.0";

pub fn download(url: &str, user_agent: &str) -> Result<Vec<u8>, String> {
    download_inner(url, user_agent, &mut FailureKind::Permanent, false)
}

pub fn download_classified(
    url: &str,
    user_agent: &str,
    failure: &mut FailureKind,
) -> Result<Vec<u8>, String> {
    download_inner(url, user_agent, failure, true)
}

fn dns_retryable<F>(url: &str, resolve: F) -> bool
where
    F: FnOnce(&str) -> Result<(), dns_lookup::LookupErrorKind>,
{
    let Ok(url) = url::Url::parse(url) else {
        return false;
    };
    let Some(host) = url.host_str() else {
        return false;
    };
    matches!(
        resolve(host),
        Ok(()) | Err(dns_lookup::LookupErrorKind::Again)
    )
}

fn should_reprobe_dns(reprobe_dns: bool, error: &curl::Error) -> bool {
    reprobe_dns && error.is_couldnt_resolve_host()
}

fn download_inner(
    url: &str,
    user_agent: &str,
    failure: &mut FailureKind,
    reprobe_dns: bool,
) -> Result<Vec<u8>, String> {
    let mut current = url.to_owned();
    let deadline = Instant::now() + Duration::from_secs(30);
    let mut visited = HashMap::<String, usize>::new();
    loop {
        if !current.starts_with("https://") {
            return Err("Only HTTPS subscription URLs are accepted".into());
        }
        let remaining = deadline.saturating_duration_since(Instant::now());
        if remaining.is_zero() {
            *failure = FailureKind::Timeout;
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
        let mut location = None;
        let mut redirect_complete = false;
        let status = Cell::new(0u32);
        let outcome = {
            let mut transfer = easy.transfer();
            transfer
                .header_function(|header| {
                    if (header == b"\r\n" || header == b"\n")
                        && [301, 302, 303, 307, 308].contains(&status.get())
                        && location.is_some()
                    {
                        redirect_complete = true;
                        return false;
                    } else if header.starts_with(b"HTTP/") {
                        location = None;
                        if let Some(code) = header
                            .split(|b| b.is_ascii_whitespace())
                            .nth(1)
                            .and_then(|value| std::str::from_utf8(value).ok())
                            .and_then(|value| value.parse().ok())
                        {
                            status.set(code);
                        }
                    } else if let Some(index) = header.iter().position(|byte| *byte == b':') {
                        if location.is_none() && header[..index].eq_ignore_ascii_case(b"location") {
                            location = Some(header[index + 1..].to_vec());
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
        let status = if redirect_complete {
            let connect_status = easy.http_connectcode().map_err(|e| e.to_string())?;
            if connect_status != 0 && !(200..300).contains(&connect_status) {
                return Err(format!(
                    "Subscription proxy request failed: HTTP {connect_status}"
                ));
            }
            status.get()
        } else {
            easy.response_code().map_err(|e| e.to_string())?
        };
        if [301, 302, 303, 307, 308].contains(&status) {
            let next = if redirect_complete {
                let base = url::Url::parse(&current).ok();
                let value = location
                    .as_deref()
                    .and_then(|value| std::str::from_utf8(value).ok())
                    .map(str::trim)
                    .filter(|value| !value.is_empty());
                base.and_then(|base| base.join(value?).ok())
                    .map(String::from)
            } else {
                None
            };
            if let Some(next) = next {
                if visited.get(&next).copied().unwrap_or(0) >= 4 || visited.len() >= 10 {
                    return Err("Subscription redirect limit exceeded".into());
                }
                *visited.entry(next.clone()).or_default() += 1;
                current = next;
                continue;
            }
        }
        if status != 0 && !(200..300).contains(&status) {
            if status == 429 || (500..600).contains(&status) {
                *failure = FailureKind::Transient;
            }
            return Err(format!("Subscription request failed: HTTP {status}"));
        }
        if oversized {
            return Err("Subscription exceeds 10 MiB".into());
        }
        if let Err(error) = outcome {
            if error.is_operation_timedout() {
                *failure = FailureKind::Timeout;
            } else if should_reprobe_dns(reprobe_dns, &error) {
                // libcurl flattens getaddrinfo's temporary and permanent errors.
                // Probe only the failed origin hop, inside the killable fetch child.
                let retry = dns_retryable(&current, |host| {
                    dns_lookup::lookup_host(host)
                        .map(|_| ())
                        .map_err(|error| error.kind())
                });
                if Instant::now() >= deadline {
                    *failure = FailureKind::Timeout;
                } else if retry {
                    *failure = FailureKind::Transient;
                }
            } else if error.is_couldnt_connect()
                || error.is_recv_error()
                || error.is_send_error()
                || error.is_partial_file()
                || error.is_got_nothing()
                || (error.is_ssl_connect_error()
                    && easy
                        .os_errno()
                        .ok()
                        .filter(|errno| *errno != 0)
                        .is_some_and(|errno| {
                            matches!(
                                std::io::Error::from_raw_os_error(errno).kind(),
                                std::io::ErrorKind::ConnectionReset
                                    | std::io::ErrorKind::ConnectionAborted
                                    | std::io::ErrorKind::ConnectionRefused
                                    | std::io::ErrorKind::BrokenPipe
                                    | std::io::ErrorKind::TimedOut
                            )
                        }))
            {
                *failure = FailureKind::Transient;
            }
            return Err(format!("Subscription request failed: {error}"));
        }
        return Ok(bytes);
    }
}

// Match json.loads(bytes): detect a BOM or the zero-byte pattern in the first
// four bytes, then decode UTF-8, UTF-16, or UTF-32 before parsing JSON.
pub fn decode_json_bytes(bytes: &[u8]) -> Result<String, String> {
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

#[cfg(test)]
mod tests {
    use super::{dns_retryable, should_reprobe_dns};
    use dns_lookup::LookupErrorKind;

    #[test]
    fn dns_reprobe_distinguishes_temporary_and_permanent_errors() {
        let url = "https://example.test:8443/path";
        assert!(dns_retryable(url, |host| {
            assert_eq!(host, "example.test");
            Err(LookupErrorKind::Again)
        }));
        assert!(dns_retryable(url, |_| Ok(())));
        assert!(!dns_retryable(url, |_| Err(LookupErrorKind::NoName)));
        assert!(!dns_retryable(url, |_| Err(LookupErrorKind::NoData)));
        assert!(!dns_retryable("not a URL", |_| Ok(())));
        let proxy_failure = curl::Error::new(5); // CURLE_COULDNT_RESOLVE_PROXY
        let host_failure = curl::Error::new(6); // CURLE_COULDNT_RESOLVE_HOST
        assert!(should_reprobe_dns(true, &host_failure));
        assert!(!should_reprobe_dns(true, &proxy_failure));
        assert!(!should_reprobe_dns(false, &host_failure));
    }
}
