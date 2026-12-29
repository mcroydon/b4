# Changelog

All notable changes to `b4` are documented in this file.

## [0.3.1] — 2026-12-29

### Added
- **4 MiB Multi-Chunk Bounded Reed-Solomon Striping (`pkg/chunk`, `pkg/meta`):** Objects larger than `stripe_bytes` (default `4_194_304` bytes / 4 MiB, configurable via `--stripe-bytes` or config file) are split into bounded Cauchy RS stripes (`_c<stripe>_s<shard>`) with per-stripe HRW node placement, `META_MAGIC_V2` (`BB4C`) backwards-compatible manifest persistence, and online per-stripe degraded reconstruction.
- **Background Continuous Bit-Rot Scrubber (`pkg/chunk.scrub_blob`, `pkg/engine`, `pkg/server`):** Periodic round-robin scrubber (`--scrub-interval-s`, default `60s`) plus on-demand `POST /_b4/scrub` proactively BLAKE3-verifies **all `k + m` shards** (both systematic data and Cauchy parity) on cold objects without client reads and automatically heals bit-rotted or missing shards back to `b4 node` daemons; counters (`scrub_runs_total`, `scrub_shards_checked`, `scrub_repairs_total`, `stripe_bytes`) exposed in `/_b4/stats`.
- **CI Verification (`conformance/striping_scrub_probe.py`):** 4/4 probes verifying 5-stripe 4+2 RS survival across 2 simultaneous `SIGKILL`ed storage daemons, 5 MiB default 4 MiB stripe PUT/GET integrity, and background cold parity-shard bit-rot auto-healing with zero client GETs.

## [0.3.0] — 2026-12-29

### Added
- **Branchless `GF(2^8)` Reed-Solomon Multiplication (`pkg/rs`):** 256-byte L1-resident multiplication row tables eliminating inner-loop branches.
- **Adversarial S3 HTTP Hardening (`pkg/server`):** RFC 9112 §6.3 `Transfer-Encoding` + `Content-Length` conflict rejection, duplicate CL validation, 64 KiB header cap (`431`), Slowloris idle sweep, CRLF sanitization, and S3 key validation.
- **Pure-Blood Peer mTLS 1.3 (`pkg/chunk/peer_mtls.blood`) & OpenTelemetry OTLP/HTTP Tracing (`pkg/server/otel.blood`):** CA-verified mutual X.509 authentication between `b4 server` and `b4 node` daemons plus W3C `traceparent` span export.

## [0.2.0] — 2026-12-28

### Added
- **Multi-Format Config Loader & Multi-Key IAM (`pkg/config`):** Auto-detects `.toml` (default), `.yml`/`.yaml`, and `.json` configs via filename extension, supporting `[server]`, `[storage]`, `[consensus]`, and `[[keys]]` with per-key `readonly` enforcement (`403 AccessDenied` on write operations).
- **Native Pure-Blood TLS 1.3 Listener (`pkg/server/tls.blood`):** Zero-FFI sans-IO TLS 1.3 HTTPS via Blood `pkg/tls` (`--tls-cert`, `--tls-key`, or config file) with PEM private key zeroization, SAN `dNSName` extraction, handshake timeout enforcement, and full HTTP/1.1 `Transfer-Encoding: chunked` + `STREAMING-UNSIGNED-PAYLOAD-TRAILER` support for `boto3` HTTPS uploads.
- **Extended S3/B2/R2 API Parity:** `UploadPartCopy` (with `x-amz-copy-source-range`), `ListObjectVersions` (`<Version>` + `<DeleteMarker>`), `ListMultipartUploads`, Bucket Lifecycle (`GET`/`PUT`/`DELETE /bucket?lifecycle` + rule expiration), and zero-allocation `HEAD` responses.
- **Built-in SigV4 S3 CLI & Live Cluster TUI (`app/b4`):** `b4 mb`, `b4 rb`, `b4 ls`, `b4 cp`, `b4 rm`, `b4 stat` using real AWS SigV4 signing, plus `b4 --top --target 127.0.0.1:9000` live dashboard built on Blood `tui` + `ui.tokens.PackedColor`.
- **Expanded Verification (`8/8` live probes, `17/17` Blood tests, `0` lint findings):** Added verified-CA TLS 1.3 `boto3` + `.toml` multi-key readonly IAM probe, `UploadPartCopy`/`ListObjectVersions`/`ListMultipartUploads`/Lifecycle probes, and end-to-end `b4 mb/cp/ls/stat/rm/rb` CLI tests.

## [0.1.0] — 2026-12-28

Initial public release built and verified on **Blood `0.0.26`** (MIT License, `0 unsafe`, `0` lint findings).

### Added
- **`pkg/rs` (`caps: []`):** Pure-Blood systematic Cauchy `GF(2^8)` Reed-Solomon (`k+m`, default `4+2`) erasure codec with per-shard BLAKE3-128 integrity verification and on-the-fly shard repair.
- **`pkg/sigv4` (`caps: []`):** Complete AWS SigV4 (`AWS4-HMAC-SHA256`) header auth, presigned URLs (`GET`/`PUT`), `UNSIGNED-PAYLOAD`, `STREAMING-AWS4-HMAC-SHA256-PAYLOAD`, `Content-MD5`, and multipart composite ETag verified against official AWS test vectors.
- **`pkg/s3xml` (`caps: []`):** Zero-trap S3 XML codecs, AWS error envelopes, virtual-hosted & path-style routing, HTTP byte-`Range` parser, `If-Match`/`If-None-Match` conditionals, and ISO-8601 / RFC 7231 UTC date formatters.
- **`pkg/chunk`, `pkg/meta`, `pkg/engine`, `pkg/server`, `app/b4`:** Embeddable `B4Store`, standalone `b4 server` (local `1+0` atomic storage or distributed `4+2` RS across `b4 node` storage daemons with HRW placement + `bloodpact` Multi-VSR metadata sync), `b4 node`, and `b4 presign`.
- **Conformance & Chaos Verification (`tools/conformance/s3_and_rs_probe.py`):** `7/7` passing real `boto3` S3 conformance tests + live 6-daemon `4+2` RS + 3-node `bloodpact` chaos probe (`SIGKILL` + on-disk shard bit-flip -> exact reconstruction & on-disk auto-heal).
