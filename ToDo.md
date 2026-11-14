# Liberty VPN subscription roadmap

Keep one HTTPS subscription URL per client. When Liberty changes an address,
port, or credential, the next successful converter run publishes the new node
details. Shadowrocket and Throne pick them up on their next subscription refresh.

```text
Liberty VPN subscription (Xray JSON)
  -> scheduled fetch and Python CLI conversion
  -> validation and atomic publication of the latest usable URI list
  -> authenticated HTTPS endpoint
  -> Shadowrocket / Throne subscription refresh
```

## 1. Verify the current converter

- [x] Confirm the Hysteria schema against four real Liberty profiles. Both version
  fields are integers equal to 2. The address and port are in `settings`, the
  credential is in `streamSettings.hysteriaSettings.auth`, and TLS SNI is in
  `streamSettings.tlsSettings.serverName`.
- [x] Add standard `hysteria2://` links to the existing VLESS TCP/REALITY and
  Shadowsocks export. The portable URI omits the source TLS fingerprint and
  QUIC tuning. The observed `h3` ALPN is implicit in Hysteria 2. Keep
  certificate verification enabled and skip unfamiliar settings that may
  affect interoperability.
- [ ] Import a single Hysteria 2 URI in Shadowrocket on iPhone and in Throne.
  Confirm that a real request succeeds through the node. Record the app
  versions and repeat for one of the GAMING profiles and the Russia profile.
- [ ] Import the full list over HTTPS in each client. Verify plain and Base64
  responses and use the supported encoding for each client's URL.

References: [Xray outbound](https://xtls.github.io/en/config/outbounds/hysteria.html),
[Xray transport](https://xtls.github.io/en/config/transports/hysteria.html),
[Hysteria 2 URI scheme](https://v2.hysteria.network/docs/developers/URI-Scheme/).

## 2. Refresh and publish

- [ ] Run one scheduled job on the host that serves the subscription. Start
  with a configurable 30-minute interval. Keep the Liberty URL in a private
  secret file and keep the working Happ user agent. Verify TLS and bound
  download time and size. Allow a single refresh at a time and use bounded
  retries for transient failures.
- [ ] Build a candidate from the current upstream response. Preserve the
  upstream node order and addresses, including DNS names. Check that the
  candidate is nonempty, parses and contains the expected protocols. Count
  intentionally skipped profiles separately from new conversion failures.
  Flag an unexpected batch of skips or a sharp node-count drop before
  promoting the candidate.
- [ ] Keep the latest validated file on disk with restricted permissions.
  Stage candidates on the same filesystem and atomically rename only after
  validation. Retain the latest usable file through failed fetches, malformed
  responses and failed conversions. Return HTTP 503 before the first success.
- [ ] Record refresh time, node counts by protocol, and skip and failure
  counts. Monitor the age of the last successful refresh so a stale
  subscription is visible even while the endpoint continues serving it.

## 3. Serve the subscription over HTTPS

- [ ] Put a TLS reverse proxy in front of a read-only subscription endpoint.
  Check which authentication each installed client sends during background
  refresh. Use header-based credentials if both clients support them. For a
  client that only accepts a URL, use a separate high-entropy, rotatable token
  in its URL.
- [ ] Keep the Liberty URL and serving credentials separate. Disable shared
  caching and redact tokenized paths, credentials, response bodies and node
  URIs from access logs, job output and alerts.
- [ ] Test the full update cycle with a fixture that changes a node address
  or credential. Confirm both clients receive the change through their
  existing URLs. Simulate an invalid upstream response and verify that the
  previous subscription remains usable. Confirm expired or revoked tokens
  cannot fetch the list.

## 4. Add remaining profile types

- [ ] Add VLESS WS/TLS and XHTTP/TLS or XHTTP/REALITY once their Liberty fields
  are mapped and client import and connectivity are verified.
- [ ] Evaluate BS profiles and Auto separately from one-node URI export.
  Inventory their outbound tags, routing rules, observatory probes and
  balancer settings. BS profiles in the sample have two proxy outbounds and
  use `leastLoad`. A flat URI list cannot encode that routing or balancer.
- [ ] Evaluate a client-specific configuration output or an Xray-compatible
  client for full composite profiles. Test route selection, probing, failover
  and refresh before publishing that output. Any optional export of the
  individual nodes should identify them as separate choices.
