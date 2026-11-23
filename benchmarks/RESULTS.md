# Native runtime comparison

Linux 6.12.54-linuxkit, arm64, Docker 29.1.3. 1 trial(s) per runtime with 300-second idle windows.

| Runtime | Idle MiB (range) | Refresh / HTTP idle MiB | Sampled peak MiB | Recovery at 20% / 100% of window, MiB | CLI RSS MiB |
|---|---:|---:|---:|---:|---:|
| python | 53.00 (53.00–53.00) | 18.79 / 34.21 | 67.73 | 53.04 / 53.03 | 25.13 |
| go | 15.99 (15.99–15.99) | 6.98 / 9.00 | 17.77 | 18.11 / 18.11 | 8.47 |
| rust | 4.89 (4.89–4.89) | 2.57 / 2.32 | 6.14 | 4.95 / 4.95 | 10.48 |

- python minus go, combined idle: 37.01 MiB.
- python minus rust, combined idle: 48.11 MiB.
- go minus rust, combined idle: 11.10 MiB.

Go uses only the standard library. Rust uses serde_json, base64, tiny_http and libcurl through the curl crate. The Rust handler serves requests sequentially. Both native prototypes use fixed benchmark bearer credentials, omit token administration and metrics, and implement only the conversion subset exercised by the corpus. Python runs its shipping Gunicorn and refresh processes. Recheck the selected implementation after completing production compatibility.

## Decision

Use Rust for the planned migration. Combined warm-idle memory was the primary
criterion and the maintainer is equally comfortable with both languages. One
full round completed before the maintainer requested an early stop. Between-run
variability is unknown. Results apply to the synthetic 40-profile workload on
Linux ARM64 inside Docker Desktop.
