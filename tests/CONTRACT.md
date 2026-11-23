# External compatibility tests

The Python reference is revision `719f8a6`. Its original suite passed 46 tests
before migration work began. The external tests also run against that revision's
behavior; the benchmark fixtures are from the comparison branch.

Install the `server` extra (pinned Gunicorn) and run the Python reference with
`PYTHONPATH=src python3 -m unittest discover -s tests`. The HTTP tests bind a
local loopback port and run Gunicorn with the production worker settings. The
HEAD contract reads the raw TCP response so the HTTP client cannot mask bytes.
Gunicorn 27 requires Python 3.10 or newer; the Gunicorn HTTP contracts are
skipped on Python 3.9, while the remaining reference tests still run there.

To run the same process-level tests against another implementation, set
`LIBERTY_CLI` to the command for its CLI. Set `LIBERTY_SERVER` to a command
accepting a state directory and TCP port as its final two arguments. A server
adapter may translate these arguments to the implementation's deployment
configuration. The state directory uses the Python snapshot, status and token
filenames. Set `LIBERTY_TOKEN_ADMIN` to an adapter accepting the state directory
followed by the normal token-admin arguments. Set `LIBERTY_REFRESH` to an adapter
accepting the state directory, whose `liberty_url` file points to the HTTPS origin.
These variables use shell-style quoting and are not executed through a shell.

For the Rust state and token tests, run `cargo build --examples` and set
`LIBERTY_TOKEN_ADMIN=target/debug/examples/token_admin_adapter` and
`LIBERTY_STATE_ADAPTER=target/debug/examples/state_adapter`. The latter enables
snapshot/status round trips and Python/Rust advisory-lock contention checks.
Set `LIBERTY_REFRESH=target/debug/examples/refresh_adapter` to run the Rust
worker contracts. These include real 30-second timeout and 5/15-second retry
checks, so the worker tests take about one minute.
Set `LIBERTY_SERVER=target/debug/examples/serve_adapter` to run the shared HTTP
wire, cache replacement, credential rotation, and graceful shutdown contracts
against Axum with isolated state paths. The Rust-only stalled-reader test
checks that the 9-second drain budget stays within Compose's default 10 seconds.

For a failed origin DNS lookup, the refresh child performs a second typed system
lookup to distinguish temporary failures from permanent ones. The second lookup
can differ from the original result if DNS changes. Proxy-resolution errors do
not trigger this probe and their temporary/permanent distinction remains unknown.

The current external tests cover corpus bytes, file mode, strict and malformed
input, subscription wire responses, metrics, token administration, and last-good
retention after a rejected HTTPS refresh. The refresh test uses `openssl` to
create a temporary local certificate. The suite is not complete acceptance coverage.
See the [native runtime specification](../openspec/changes/migrate-selected-runtime/specs/native-runtime/spec.md#requirement-cli-parity)
for the intentional HTTPS redirect behavior change and its regression case.

The invalid-format diagnostic matches the local Python 3.13.13 reference. The
cached Python 3.13.18 container renders the choice names with additional quotes;
exact argparse wording can therefore vary between Python distributions.
