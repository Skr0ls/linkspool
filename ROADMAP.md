# Roadmap

Roadmap items live in the issue tracker; this file is only a map.
The tracking epic is [#12](https://github.com/Skr0ls/liberty-converter/issues/12).

## Goal

Keep one HTTPS subscription URL per client. When Liberty changes an address,
port or credential, the next successful converter run publishes the new node
details, and Shadowrocket and Throne pick them up on their next refresh.

```text
Liberty VPN subscription (Xray JSON)
  -> scheduled fetch and Python CLI conversion
  -> validation and atomic publication of the latest usable URI list
  -> authenticated HTTPS endpoint
  -> Shadowrocket / Throne subscription refresh
```

## v0.1 — Client validation

Prove generated URIs work in real clients before automating delivery.

- [#1](https://github.com/Skr0ls/liberty-converter/issues/1) Verify Hysteria 2 URI in Shadowrocket and Throne

## v0.2 — Auto-refresh and HTTPS serving

- [#2](https://github.com/Skr0ls/liberty-converter/issues/2) Scheduled refresh job with private secret, single-flight and bounded retries
- [#3](https://github.com/Skr0ls/liberty-converter/issues/3) Validate candidate before promotion (protocols, skips, node-count drop)
- [#4](https://github.com/Skr0ls/liberty-converter/issues/4) Atomic publication, last-good retention, 503 before first success
- [#5](https://github.com/Skr0ls/liberty-converter/issues/5) Refresh metrics and stale-subscription alerting
- [#6](https://github.com/Skr0ls/liberty-converter/issues/6) TLS reverse proxy and client authentication strategy
- [#7](https://github.com/Skr0ls/liberty-converter/issues/7) Separate secrets and redact logs, artifacts and outputs
- [#8](https://github.com/Skr0ls/liberty-converter/issues/8) Verify full-list HTTPS import (plain and Base64) in both clients
- [#9](https://github.com/Skr0ls/liberty-converter/issues/9) End-to-end update cycle, invalid upstream and token revocation

Working order: [#2](https://github.com/Skr0ls/liberty-converter/issues/2) ->
[#3](https://github.com/Skr0ls/liberty-converter/issues/3) ->
[#4](https://github.com/Skr0ls/liberty-converter/issues/4) ->
[#6](https://github.com/Skr0ls/liberty-converter/issues/6) ->
[#8](https://github.com/Skr0ls/liberty-converter/issues/8) ->
[#9](https://github.com/Skr0ls/liberty-converter/issues/9), with
[#5](https://github.com/Skr0ls/liberty-converter/issues/5) and
[#7](https://github.com/Skr0ls/liberty-converter/issues/7) alongside.

## v0.3 — Additional protocols

- [#10](https://github.com/Skr0ls/liberty-converter/issues/10) VLESS WS/TLS and XHTTP/TLS or XHTTP/REALITY support
- [#11](https://github.com/Skr0ls/liberty-converter/issues/11) Evaluate BS/Auto composite profiles

## Already done

- Hysteria schema confirmed against four real Liberty profiles (both version
  fields are integers `2`; address and port in `settings`, credential in
  `streamSettings.hysteriaSettings.auth`, TLS SNI in
  `streamSettings.tlsSettings.serverName`).
- Standard `hysteria2://` links added next to VLESS TCP/REALITY and
  Shadowsocks export. The portable URI omits the source TLS fingerprint and
  QUIC tuning; the observed `h3` ALPN is implicit in Hysteria 2.
- Converter restructured into an installable package with `convert`, `fetch`,
  `output` and `cli` modules, covered by unit tests and CI.

## References

- [Xray hysteria outbound](https://xtls.github.io/en/config/outbounds/hysteria.html)
- [Xray hysteria transport](https://xtls.github.io/en/config/transports/hysteria.html)
- [Hysteria 2 URI scheme](https://v2.hysteria.network/docs/developers/URI-Scheme/)
