use base64::{engine::general_purpose::URL_SAFE_NO_PAD, Engine};
use serde_json::{Map, Value};

/// The ordered links, skipped profiles, and diagnostics from a conversion.
#[derive(Debug, Default, PartialEq, Eq)]
pub struct Conversion {
    pub links: Vec<String>,
    pub skipped: Vec<(String, String)>,
    pub events: Vec<ProfileEvent>,
}

/// Diagnostics emitted for profiles processed by the Python CLI.
#[derive(Debug, PartialEq, Eq)]
pub enum ProfileEvent {
    Converted(String),
    Skipped(String, String),
}

fn truthy(value: &Value) -> bool {
    match value {
        Value::Null => false,
        Value::Bool(v) => *v,
        Value::Number(v) => v.as_f64().is_some_and(|n| n != 0.0),
        Value::String(v) => !v.is_empty(),
        Value::Array(v) => !v.is_empty(),
        Value::Object(v) => !v.is_empty(),
    }
}

fn object(value: &Value) -> Result<&Map<String, Value>, String> {
    value.as_object().ok_or_else(|| {
        let name = match value {
            Value::Null => "NoneType",
            Value::Array(_) => "list",
            Value::String(_) => "str",
            Value::Bool(_) => "bool",
            Value::Number(_) => "int",
            Value::Object(_) => "dict",
        };
        format!("'{name}' object has no attribute 'get'")
    })
}

fn required<'a>(value: &'a Value, key: &str) -> Result<&'a Value, String> {
    value.get(key).ok_or_else(|| format!("'{key}'"))
}

fn text<'a>(value: &'a Value, key: &str) -> Result<&'a str, String> {
    required(value, key)?
        .as_str()
        .ok_or_else(|| "quote_from_bytes() expected bytes".into())
}

fn one<'a>(value: &'a Value, reason: &str) -> Result<&'a Value, String> {
    let values = value.as_array().ok_or_else(|| match value {
        Value::Null => "object of type 'NoneType' has no len()".to_owned(),
        Value::Bool(_) => "object of type 'bool' has no len()".to_owned(),
        Value::Number(number) if number.is_i64() || number.is_u64() => {
            "object of type 'int' has no len()".to_owned()
        }
        Value::Number(_) => "object of type 'float' has no len()".to_owned(),
        _ => "Invalid server list".to_owned(),
    })?;
    if values.len() != 1 {
        return Err(reason.into());
    }
    values.first().ok_or_else(|| reason.into())
}

fn host_port(value: &Value) -> Result<(String, u64), String> {
    let host = value
        .get("address")
        .and_then(Value::as_str)
        .filter(|s| !s.is_empty())
        .ok_or("Missing server address")?;
    let host = if host.contains(':') && !host.starts_with('[') {
        format!("[{host}]")
    } else {
        host.to_owned()
    };
    let port = value
        .get("port")
        .and_then(Value::as_u64)
        .filter(|n| (1..=65535).contains(n))
        .ok_or("Invalid server port")?;
    Ok((host, port))
}

fn escape(value: &str, query: bool) -> String {
    let mut output = String::new();
    for byte in value.bytes() {
        if byte.is_ascii_alphanumeric() || b"-._~".contains(&byte) {
            output.push(char::from(byte));
        } else if query && byte == b' ' {
            output.push('+');
        } else {
            output.push_str(&format!("%{byte:02X}"));
        }
    }
    output
}

fn string_value(value: &Value) -> String {
    match value {
        Value::String(s) => s.clone(),
        Value::Null => "None".into(),
        Value::Bool(true) => "True".into(),
        Value::Bool(false) => "False".into(),
        other => other.to_string(),
    }
}

fn vless(out: &Value, name: &str) -> Result<String, String> {
    let server = one(
        required(required(out, "settings")?, "vnext")?,
        "Multiple VLESS servers",
    )?;
    let user = one(required(server, "users")?, "Multiple VLESS users")?;
    let empty = serde_json::json!({});
    let stream = out.get("streamSettings").unwrap_or(&empty);
    let stream = object(stream)?;
    let network = stream
        .get("network")
        .map(string_value)
        .unwrap_or_else(|| "tcp".into());
    let security = stream
        .get("security")
        .map(string_value)
        .unwrap_or_else(|| "none".into());
    if network != "tcp" {
        return Err(format!("Unsupported transport: {network}"));
    }
    if security != "reality" {
        return Err(format!("Unsupported security: {security}"));
    }
    if stream.get("tcpSettings").is_some_and(truthy) {
        return Err("Custom TCP settings require manual review".into());
    }
    if stream.get("sockopt").is_some_and(truthy) {
        return Err("Custom socket options require manual review".into());
    }
    let reality = stream.get("realitySettings").unwrap_or(&empty);
    let reality = object(reality)?;
    if reality.get("show").is_some_and(truthy) {
        return Err("Unsupported Reality show option".into());
    }
    for key in ["serverName", "publicKey", "shortId"] {
        if !reality.contains_key(key) {
            return Err(format!("Missing Reality parameter: {key}"));
        }
    }
    object(user)?;
    if user.get("encryption").is_some_and(|v| v != "none") {
        return Err("Unsupported VLESS encryption".into());
    }
    let mut params = vec![
        ("encryption", "none".to_owned()),
        ("security", "reality".to_owned()),
        ("type", "tcp".to_owned()),
    ];
    for (source, target) in [
        ("serverName", "sni"),
        ("publicKey", "pbk"),
        ("shortId", "sid"),
        ("fingerprint", "fp"),
        ("spiderX", "spx"),
    ] {
        if let Some(value) = reality.get(source) {
            if ["serverName", "publicKey", "shortId"].contains(&source) || truthy(value) {
                params.push((target, string_value(value)));
            }
        }
    }
    if let Some(flow) = user.get("flow").filter(|v| truthy(v)) {
        params.push(("flow", string_value(flow)));
    }
    if let Some(alpn) = reality.get("alpn").filter(|v| truthy(v)) {
        let joined = match alpn {
            Value::String(value) => value
                .chars()
                .map(|c| c.to_string())
                .collect::<Vec<_>>()
                .join(","),
            Value::Array(values) => values
                .iter()
                .map(|v| v.as_str().ok_or("Invalid ALPN"))
                .collect::<Result<Vec<_>, _>>()?
                .join(","),
            Value::Object(values) => values.keys().cloned().collect::<Vec<_>>().join(","),
            _ => return Err("Invalid ALPN".into()),
        };
        params.push(("alpn", joined));
    }
    let mut extra: Vec<_> = reality
        .keys()
        .filter(|k| {
            ![
                "show",
                "serverName",
                "publicKey",
                "shortId",
                "fingerprint",
                "spiderX",
                "alpn",
            ]
            .contains(&k.as_str())
        })
        .cloned()
        .collect();
    extra.sort();
    if !extra.is_empty() {
        return Err(format!("Unmapped Reality settings: {}", extra.join(", ")));
    }
    required(server, "address")?;
    required(server, "port")?;
    let (host, port) = host_port(server)?;
    let id = escape(text(user, "id")?, false);
    let query = params
        .iter()
        .map(|(k, v)| format!("{k}={}", escape(v, true)))
        .collect::<Vec<_>>()
        .join("&");
    Ok(format!(
        "vless://{id}@{host}:{port}?{query}#{}",
        escape(name, false)
    ))
}

fn shadowsocks(out: &Value, name: &str) -> Result<String, String> {
    let server = one(
        required(required(out, "settings")?, "servers")?,
        "Multiple Shadowsocks servers",
    )?;
    if server.get("plugin").is_some_and(truthy) || server.get("pluginOpts").is_some_and(truthy) {
        return Err("Shadowsocks plugins are unsupported".into());
    }
    let credentials = format!(
        "{}:{}",
        string_value(required(server, "method")?),
        string_value(required(server, "password")?)
    );
    required(server, "address")?;
    required(server, "port")?;
    let (host, port) = host_port(server)?;
    Ok(format!(
        "ss://{}@{host}:{port}#{}",
        URL_SAFE_NO_PAD.encode(credentials),
        escape(name, false)
    ))
}

fn hysteria_object<'a>(parent: &'a Value, key: &str, fields: &[&str]) -> Result<&'a Value, String> {
    let value = parent
        .get(key)
        .filter(|v| v.is_object())
        .ok_or_else(|| format!("Missing or invalid Hysteria {key} object"))?;
    if object(value)?.keys().any(|k| !fields.contains(&k.as_str())) {
        return Err(format!("Unmapped fields in Hysteria {key}"));
    }
    Ok(value)
}

fn hysteria(out: &Value, name: &str) -> Result<String, String> {
    let settings = hysteria_object(out, "settings", &["version", "address", "port"])?;
    let stream = hysteria_object(
        out,
        "streamSettings",
        &[
            "network",
            "security",
            "hysteriaSettings",
            "tlsSettings",
            "finalmask",
        ],
    )?;
    if stream.get("network") != Some(&Value::String("hysteria".into()))
        || stream.get("security") != Some(&Value::String("tls".into()))
    {
        return Err("Hysteria requires hysteria transport with TLS".into());
    }
    let transport = hysteria_object(stream, "hysteriaSettings", &["version", "auth"])?;
    if settings.get("version").and_then(Value::as_i64) != Some(2)
        || transport.get("version").and_then(Value::as_i64) != Some(2)
    {
        return Err("Expected Hysteria version 2 in settings and transport".into());
    }
    let auth = transport
        .get("auth")
        .and_then(Value::as_str)
        .filter(|s| !s.is_empty())
        .ok_or("Missing Hysteria authentication")?;
    let credentials = auth
        .splitn(2, ':')
        .map(|s| escape(s, false))
        .collect::<Vec<_>>()
        .join(":");
    let mut query = String::new();
    if stream.get("tlsSettings").is_some() {
        let tls = hysteria_object(
            stream,
            "tlsSettings",
            &["serverName", "fingerprint", "alpn"],
        )?;
        if tls
            .get("alpn")
            .is_some_and(|v| v != &serde_json::json!(["h3"]))
        {
            return Err("Unsupported Hysteria ALPN".into());
        }
        if tls.get("fingerprint").is_some_and(|v| v != "firefox") {
            return Err("Unmapped Hysteria TLS fingerprint".into());
        }
        if let Some(sni) = tls.get("serverName") {
            let sni = sni
                .as_str()
                .filter(|s| !s.is_empty())
                .ok_or("Invalid Hysteria TLS server name")?;
            query = format!("?sni={}", escape(sni, true));
        }
    }
    if stream.get("finalmask").is_some() {
        let mask = hysteria_object(stream, "finalmask", &["quicParams"])?;
        let quic = hysteria_object(mask, "quicParams", &["congestion", "debug"])?;
        if quic.get("congestion").is_some_and(|v| v != "bbr")
            || quic.get("debug").is_some_and(|v| v != &Value::Bool(false))
        {
            return Err("Unmapped Hysteria QUIC tuning".into());
        }
    }
    let (host, port) = host_port(settings)?;
    Ok(format!(
        "hysteria2://{credentials}@{host}:{port}/{query}#{}",
        escape(name, false)
    ))
}

fn link(profile: &Value, name: &str) -> Result<String, String> {
    let empty = serde_json::json!({});
    let routing = profile.get("routing").unwrap_or(&empty);
    if object(routing)?.get("balancers").is_some_and(truthy) {
        return Err("Balancer profile".into());
    }
    let outbounds = profile.get("outbounds").unwrap_or(&Value::Null);
    let outbounds = if outbounds.is_null() && profile.get("outbounds").is_none() {
        &[][..]
    } else {
        outbounds
            .as_array()
            .ok_or("'NoneType' object is not iterable")?
            .as_slice()
    };
    let mut proxies = Vec::new();
    for outbound in outbounds {
        let obj = object(outbound)?;
        if obj
            .get("protocol")
            .and_then(Value::as_str)
            .is_some_and(|p| ["vless", "shadowsocks", "hysteria"].contains(&p))
        {
            proxies.push(outbound);
        }
    }
    if proxies.len() != 1 {
        return Err(format!(
            "Expected one proxy outbound, found {}",
            proxies.len()
        ));
    }
    let out = proxies
        .first()
        .ok_or("Expected one proxy outbound, found 0")?;
    match out.get("protocol").and_then(Value::as_str) {
        Some("vless") => vless(out, name),
        Some("shadowsocks") => shadowsocks(out, name),
        Some("hysteria") => hysteria(out, name),
        _ => Err("Unsupported protocol".into()),
    }
}

/// Convert decoded profiles in input order without I/O or runtime dependencies.
pub fn convert_profiles(profiles: &[Value]) -> Conversion {
    let mut result = Conversion::default();
    for (index, profile) in profiles.iter().enumerate() {
        let number = (index + 1).to_string();
        if !profile.is_object() {
            result.skipped.push((number, "Invalid profile".into()));
            continue;
        }
        let fallback = format!("Server {}", index + 1);
        let remarks = profile.get("remarks").filter(|v| truthy(v));
        let name = match remarks {
            None => fallback.as_str(),
            Some(Value::String(name)) => name,
            Some(_) => {
                result.skipped.push((number, "Invalid remarks".into()));
                continue;
            }
        };
        if name.contains("⬇️") {
            result.skipped.push((name.into(), "Section header".into()));
            continue;
        }
        match link(profile, name) {
            Ok(uri) => {
                result.links.push(uri);
                result.events.push(ProfileEvent::Converted(name.into()));
            }
            Err(reason) => {
                result.skipped.push((name.into(), reason.clone()));
                result
                    .events
                    .push(ProfileEvent::Skipped(name.into(), reason));
            }
        }
    }
    result
}
