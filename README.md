# Linkspool

Convert Xray outbound JSON profiles into VLESS, Shadowsocks, and Hysteria 2
URIs in source order. Output is a plain-text list or a Base64 encoding of that
list.

- For a one-time conversion, run the [CLI](#usage) with a local file or an HTTPS URL.
- For automatic updates, run the [subscription server](#subscription-server) with Docker Compose.

## Requirements

- Rust 1.92 or newer and Cargo
- libcurl development libraries and a C toolchain when building from source
- macOS, Linux, Windows

## Install

Install the command from a checkout:

```bash
cargo install --locked --path .
```

Alternatively, run it directly from a checkout:

```bash
cargo run --locked --release -- --help
```

## Usage

Convert a local Xray JSON file:

```bash
linkspool \
  --input profiles.json \
  --output "subscriptions/nodes.txt"
```

Fetch profiles from an HTTPS subscription URL:

```bash
# Set SUBSCRIPTION_URL in your shell or secret manager.
linkspool \
  --url "$SUBSCRIPTION_URL" \
  --output "subscriptions/nodes.txt"
```

Produce a Base64 subscription:

```bash
linkspool \
  --url "$SUBSCRIPTION_URL" \
  --format base64 \
  --output "subscriptions/nodes.b64"
```

Fail instead of publishing a partial list:

```bash
linkspool \
  --input profiles.json \
  --output "subscriptions/nodes.txt" \
  --strict
```

Strict mode exits with code `1` when any profile is skipped, including
balancers and section headers.

### Options

| Option | Default | Description |
| --- | --- | --- |
| `--url` | – | HTTPS subscription endpoint (exclusive with `--input`) |
| `--input` | – | Local Xray JSON file (exclusive with `--url`) |
| `--output`, `-o` | `liberty.txt` | Output file path |
| `--format` | `plain` | `plain` or `base64` |
| `--user-agent` | `Happ/1.0` | HTTP User-Agent for `--url` |
| `--strict` | off | Exit `1` if any profile is skipped |
| `--version` | – | Print the version and exit |

The output file is written to a sibling temporary file and renamed into place,
so a failed run never truncates the previous subscription. Temporary files are
created with mode `0600`.

## Limitations

- Supports standard VLESS Reality over TCP.
- Supports basic Shadowsocks and Hysteria 2 profiles.
- Does not preserve Xray routing, DNS or balancer settings.
- Skips profiles with multiple proxy outbounds.
- Unsupported options require extending the converter.

## Use as a library

Add this checkout as a Cargo path dependency. The library accepts decoded Xray
profiles and keeps network requests, file writes, and publication decisions
with the caller. Add `serde_json` to the caller's dependencies to parse JSON.

```rust
use linkspool::{convert_profiles, encode_links, Format};
use serde_json::Value;

let profiles: Vec<Value> = serde_json::from_str(&std::fs::read_to_string("profiles.json")?)?;
let conversion = convert_profiles(&profiles);
let subscription = encode_links(&conversion.links, Format::Base64);
```

`convert_profiles` returns a `Conversion` containing links in source order and
`skipped` `(profile_name, reason)` pairs. The caller decides whether to accept a
partial or empty result. `encode_links` returns a string using `Format::Plain`
or `Format::Base64`.

## Subscription server

The Compose stack refreshes one subscription and serves it over HTTPS.
You supply the upstream subscription and control which clients can retrieve the converted output.
Issue a separate credential for each device. Devices share the node list and
can receive it in different formats.

### Deploy with Docker Compose

1. Point the public DNS name at the host and make TCP ports 80 and 443 reachable
   for Caddy. Caddy obtains and renews a trusted certificate over ACME. If a
   web server already handles HTTPS on this host, follow steps 2 and 3, then
   [use your existing reverse proxy](#use-an-existing-reverse-proxy).
2. Create a private directory and store the full upstream URL in a file outside
   the checkout. The file should contain only the URL on one line and have
   mode `0600`. In Bash or Zsh, you can read the URL without echoing it or
   putting it in shell history:

   ```bash
   install -d -m 700 "$HOME/.config/linkspool"
   secret="$HOME/.config/linkspool/liberty-url.txt"
   read -rs LIBERTY_URL
   (umask 077 && printf '%s\n' "$LIBERTY_URL" > "$secret")
   unset LIBERTY_URL
   chmod 600 "$secret"
   ```

3. Copy `.env.example` to `.env`. Set `SUBSCRIPTION_DOMAIN` to the hostname and
   `LIBERTY_URL_FILE` to the absolute path of the secret file. Set `APP_UID` and
   `APP_GID` to the file owner's numeric IDs. For a file you own, use `id -u`
   and `id -g`. Keep those IDs stable for the lifetime of the data volumes.
4. Start the stack:

   ```bash
   docker compose up -d --build
   ```

The worker attempts its first fetch on startup. Authorized requests return
`503` until the first publication. Later fetch or validation failures leave
the last successful snapshot available. The subscription follows upstream
changes at the next successful refresh. To change the upstream URL, update the
secret file and run `docker compose up -d --force-recreate refresh`. Keep the
named volumes to retain published data, client credentials, and certificates
across upgrades.

For an isolated, headless deployment, configure a synthetic upstream and use a
separate Compose project. Start only the refresh and subscription services:

```bash
docker compose -p liberty-rust-stage up -d --build refresh subscription
docker compose -p liberty-rust-stage run --rm -T token-admin issue test-device --format plain
```

This headless setup leaves Caddy stopped and the subscription reachable only
from the staging project's serving network.

The previous Python runtime is retained at `archive/python-runtime` (commit
`719f8a66b325fc3c18dff990b7af5b6f68c97aae`). For rollback, use that revision's
Compose configuration with the same project name and volumes. For example,
check out the commit in a separate worktree, copy the deployment `.env` there,
and run `docker compose -p YOUR_PROJECT up -d --build` from that worktree.
Keep the URL secret outside the checkout at its configured absolute path. The
upgrade and rollback rehearsal is documented in
[benchmarks/MIGRATION.md](benchmarks/MIGRATION.md).

### Caddy and TLS

Set `SUBSCRIPTION_DOMAIN=sub.example.com` in `.env`, using your public
hostname without a scheme or port. Point its DNS `A` record at the host.
Publish an `AAAA` record only if the host is also reachable over IPv6.
Allow inbound TCP 80 and 443 through the firewall and forward them to the
Docker host if it is behind NAT. Caddy needs both host ports available.

The bundled [Caddyfile](deploy/Caddyfile) uses that hostname and manages
certificate issuance and renewal through ACME. Caddy keeps its certificates
and account data in the `caddy_data` volume. Port 80 is available for ACME
validation. Subscription URLs always use HTTPS.
[Caddy automatic HTTPS](https://caddyserver.com/docs/automatic-https)

Check certificate issuance and HTTPS from outside the host:

```bash
docker compose logs --tail=100 caddy
curl -sS -o /dev/null -w '%{http_code}\n' https://sub.example.com/sub
```

A `404` from the tokenless request confirms the TLS connection and the
subscription route. If issuance fails, check the DNS records and port
reachability, then look for ACME errors in the Caddy log. After editing the
Caddyfile or changing the hostname, validate and recreate Caddy:

```bash
docker compose run --rm --no-deps caddy caddy validate --config /etc/caddy/Caddyfile
docker compose up -d --force-recreate caddy
```

### Use an existing reverse proxy

Set `SUBSCRIPTION_DOMAIN` to a dedicated hostname served by your existing HTTPS
proxy and configure the upstream secret as described above. For a proxy running
directly on the Docker host, create `compose.override.yaml` beside `compose.yaml`
and choose an available loopback port:

```yaml
services:
  subscription:
    ports:
      - "127.0.0.1:18080:8080"
```

Start the two application services explicitly on first install and on upgrades:

```bash
docker compose up -d --build refresh subscription
```

In the HTTPS virtual host for that domain, forward only subscription GET
requests. For example, place these directives inside an existing Nginx TLS
`server` block:

```nginx
access_log off;
location ~ "^/sub(/[A-Za-z0-9_-]{43})?$" {
    if ($request_method != GET) { return 404; }
    proxy_pass http://127.0.0.1:18080;
}
location / { return 404; }
```

The request path can contain a credential. Keep paths and Authorization headers
out of proxy logs and tracing. If your proxy also runs in Docker, attach it to
Linkspool's `<project>_serving` network in the proxy's Compose configuration
(as an external network). Skip the port override and use `subscription:8080` as
the upstream address.

After reloading the proxy, `GET /metrics` on the public hostname should return
404. Issue a test credential using the commands below and verify that its HTTPS
URL returns the subscription after the first successful refresh.

### Issue and rotate a subscription link

```bash
docker compose run --rm -T token-admin issue iphone --format plain
docker compose run --rm -T token-admin issue desktop --format base64
docker compose run --rm -T token-admin rotate iphone
docker compose run --rm -T token-admin revoke desktop
```

Copy the HTTPS link from the `issue` or `rotate` output into the client's
subscription settings. The link is displayed once and contains its credential.
Use `--expires-in SECONDS` on issue or rotation to set an expiry. Rotation
preserves the existing expiry unless a new lifetime is supplied. Each rotation
invalidates only the old credential for that name.

The default credential goes in the URL. Use `issue … --auth bearer` when the
client can send an `Authorization: Bearer …` header on background refresh.
The command prints the URL and header separately. Choose the format and
authentication after checking the installed client version.

### Refresh settings and monitoring

Set `UPSTREAM_USER_AGENT` to override the HTTP User-Agent sent by the refresh
worker. The default is `Happ/1.0`. For one-shot requests, use `--user-agent`.

The default refresh interval is 30 minutes and the stale threshold is two
hours. Set `REQUIRED_PROTOCOLS` to a comma-separated list of `vless`,
`shadowsocks`, and `hysteria2` if the subscription must contain those
protocols. Section headings and balancers are counted as intentional skips.
Other conversion errors block publication by default. Set
`MAX_CONVERSION_ERRORS` to allow a known number of unsupported profiles.
`MAX_NODE_DROP_PERCENT` defaults to 30 and compares each candidate against the
last published snapshot.

Use `docker compose logs refresh` for refresh outcomes and stale warnings. If
you use Prometheus, attach it to the project's serving network, scrape
`subscription:8080/metrics`, and load
[`deploy/prometheus-alerts.yml`](deploy/prometheus-alerts.yml). The metrics
include protocol counts, skipped profiles, conversion failures, and the age of
the last successful publication.

### Client acceptance checks

1. Import the subscription over HTTPS on two test devices. Try
   both encodings and record the app versions, chosen format, authentication
   used on background refresh, and displayed node count.
2. In a test deployment, change a node address or credential in the upstream
   fixture and confirm that both clients receive the update using their saved
   URLs. Then serve an invalid fixture and confirm both keep receiving the
   previous list.
3. Rotate one link and verify that its old credential returns `404` while the
   other client still refreshes. Repeat with an expired credential.

## Development

```bash
cargo fmt --check
cargo test --locked
cargo build --locked --all-targets

# Python is retained as the compatibility oracle and test driver.
python -m venv .venv
. .venv/bin/activate
pip install -e ".[dev,server]"

ruff check .
ruff format --check .
pytest
```

The full suite requires Python 3.10 or newer for Gunicorn. Python 3.9 can run
the remaining reference tests with `pip install -e ".[dev]"`; see the
[contract test instructions](tests/CONTRACT.md).

Layout:

```text
src/*.rs                 Rust conversion, CLI and service implementation
src/liberty_converter/   Python reference implementation for compatibility tests
tests/                   shared contracts and sanitized fixtures
```

The Rust library keeps conversion and encoding separate from network and file I/O.

Never commit real hosts, UUIDs, keys, subscription URLs or generated lists.

## Roadmap

See [ROADMAP.md](ROADMAP.md) and the linked issues.

## License

MIT — see [LICENSE](LICENSE).
