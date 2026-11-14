# Liberty Subscription Converter

Convert Liberty VPN Xray JSON subscriptions into standard
VLESS REALITY, Shadowsocks, and Hysteria 2 URI lists.

Primary target: Shadowrocket (iOS).

## Requirements

- Python 3.9+
- No third-party dependencies
- macOS, Linux, Windows (via Python)

## Setup

```bash
chmod +x liberty-converter.py
mkdir -m 700 -p ../liberty-converter-private
```

## Convert local JSON

```bash
./liberty-converter.py \
  --input /tmp/liberty-sub.txt \
  --output "../liberty-converter-private/liberty.txt"
```

## Fetch from Liberty endpoint

```bash
# Set LIBERTY_SUB_URL privately before running the converter.

./liberty-converter.py \
  --url "$LIBERTY_SUB_URL" \
  --output "../liberty-converter-private/liberty.txt"
```

## Base64 subscription

```bash
./liberty-converter.py \
  --url "$LIBERTY_SUB_URL" \
  --format base64 \
  --output "../liberty-converter-private/liberty.b64"
```

## Strict validation

```bash
./liberty-converter.py \
  --input /tmp/liberty-sub.txt \
  --output "../liberty-converter-private/liberty.txt" \
  --strict
```

Strict mode prevents output if any profile is skipped,
including balancers and section headers.

## Shadowrocket

Import the generated URI list into Shadowrocket.

For an initial test, copy one VLESS URI and import it
using the clipboard.

## Limitations

- Supports standard VLESS Reality over TCP.
- Supports basic Shadowsocks and Hysteria 2 from Liberty.
- Does not preserve Xray routing, DNS or balancer settings.
- Skips profiles with multiple proxy outbounds.
- Does not provide automatic remote subscription updates.
- Unsupported options may require extending the converter.
