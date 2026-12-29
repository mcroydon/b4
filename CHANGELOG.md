# Changelog

All notable changes to `b4` are documented in this file.

## [0.1.0] — 2026-12-28

Initial public release built and verified on **Blood `0.0.26`** (MIT License, `0 unsafe`, `0` lint findings).

### Added
- **`pkg/rs` (`caps: []`):** Pure-Blood systematic Cauchy `GF(2^8)` Reed-Solomon (`k+m`, default `4+2`) erasure codec with per-shard BLAKE3-128 integrity verification and on-the-fly shard repair.
- **`pkg/sigv4` (`caps: []`):** Complete AWS SigV4 (`AWS4-HMAC-SHA256`) header auth, presigned URLs (`GET`/`PUT`), `UNSIGNED-PAYLOAD`, `STREAMING-AWS4-HMAC-SHA256-PAYLOAD`, `Content-MD5`, and multipart composite ETag verified against official AWS test vectors.
- **`pkg/s3xml` (`caps: []`):** Zero-trap S3 XML codecs, AWS error envelopes, virtual-hosted & path-style routing, HTTP byte-`Range` parser, `If-Match`/`If-None-Match` conditionals, and ISO-8601 / RFC 7231 UTC date formatters.
- **`pkg/chunk`, `pkg/meta`, `pkg/engine`, `pkg/server`, `app/b4`:** Embeddable `B4Store`, standalone `b4 server` (local `1+0` atomic storage or distributed `4+2` RS across `b4 node` storage daemons with HRW placement + `bloodpact` Multi-VSR metadata sync), `b4 node`, and `b4 presign`.
- **Conformance & Chaos Verification (`tools/conformance/s3_and_rs_probe.py`):** `7/7` passing real `boto3` S3 conformance tests + live 6-daemon `4+2` RS + 3-node `bloodpact` chaos probe (`SIGKILL` + on-disk shard bit-flip -> exact reconstruction & on-disk auto-heal).
