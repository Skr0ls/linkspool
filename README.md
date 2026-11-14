# Liberty Subscription Converter

Convert Liberty VPN Xray JSON subscriptions into standard VLESS REALITY,
Shadowsocks, and Hysteria 2 URI lists.

Primary target: Shadowrocket (iOS); the generated list also imports into Throne
and other clients that accept proxy URIs.

## Requirements

- Python 3.9+
- No third-party runtime dependencies
- macOS, Linux, Windows

## Install

Run once without installing:

```bash
uvx --from . liberty-converter --help
```

Install the `liberty-converter` command into an isolated environment:

```bash
pipx install .
# or
uv tool install .
```

From a checkout without installing:

```bash
python -m liberty_converter --help
```

## Usage

Convert a local Xray JSON file:

```bash
liberty-converter \
  --input /tmp/liberty-sub.json \
  --output "../liberty-converter-private/liberty.txt"
```

Fetch from the Liberty endpoint:

```bash
# Keep the URL private; export it in your own shell or secret manager.
liberty-converter \
  --url "$LIBERTY_SUB_URL" \
  --output "../liberty-converter-private/liberty.txt"
```

Produce a Base64 subscription:

```bash
liberty-converter \
  --url "$LIBERTY_SUB_URL" \
  --format base64 \
  --output "../liberty-converter-private/liberty.b64"
```

Fail instead of publishing a partial list:

```bash
liberty-converter \
  --input /tmp/liberty-sub.json \
  --output "../liberty-converter-private/liberty.txt" \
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

## Shadowrocket

Import the generated URI list into Shadowrocket. For a first test, copy one
VLESS URI and import it from the clipboard.

## Limitations

- Supports standard VLESS Reality over TCP.
- Supports basic Shadowsocks and Hysteria 2 profiles from Liberty.
- Does not preserve Xray routing, DNS or balancer settings.
- Skips profiles with multiple proxy outbounds.
- Does not provide automatic remote subscription updates.
- Unsupported options require extending the converter.

## Development

```bash
python -m venv .venv
. .venv/bin/activate
pip install -e ".[dev]"

ruff check .
ruff format --check .
pytest
```

Layout:

```text
src/liberty_converter/   package (convert, fetch, output, cli)
tests/                   unit tests and sanitized fixtures
```

`convert.py` is pure: it takes parsed Xray outbounds and returns URIs.
`fetch.py` performs all input I/O, `output.py` handles encoding and atomic
writes, and `cli.py` wires them together.

Never commit real hosts, UUIDs, keys, subscription URLs or generated lists.

## Roadmap

See [ROADMAP.md](ROADMAP.md) and the linked issues.

## License

MIT — see [LICENSE](LICENSE).
