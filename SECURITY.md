# Security Policy

## Design Hardening
- **Zero `unsafe` & compile-time capability isolation:** `pkg/rs`, `pkg/sigv4`, and `pkg/s3xml` declare `caps: []`. `pkg/chunk`, `pkg/meta`, and `pkg/engine` declare only `[.Clock, .Fs, .Net]` (zero `.Process`, zero `.Env`, zero FFI).
- **Constant-time SigV4 verification:** Signature and `Content-MD5` / `x-amz-content-sha256` digests are verified in constant time (`sigv4.ct_eq_str`).
- **Path-traversal & XML-injection defense:** All blob/shard IDs are validated against `[a-zA-Z0-9._-]` (rejecting `..` and `/`), all XML output escapes `&<>"'`, and bucket names enforce strict DNS-label rules.
- **Bit-rot detection:** Every Reed-Solomon shard and local chunk carries a BLAKE3-128 digest verified on read before serving data to clients.

## Status
`b4` is built on pre-alpha Blood `0.0.26` (`std.crypto` is unaudited). Place behind TLS or wait for `v0.2.0` built-in TLS 1.3 before exposing to untrusted networks.
