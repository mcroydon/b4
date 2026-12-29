# B4 Roadmap

## v0.1.0 — Core S3/R2 Server, SigV4 & Day-1 `4+2` Reed-Solomon Cluster ✅
- [x] `pkg/rs` (`caps: []`): Systematic Cauchy `GF(2^8)` Reed-Solomon (`k+m`) codec with per-shard BLAKE3-128 bit-rot detection & online shard repair (all 15 `4+2` double-erasure combinations verified)
- [x] `pkg/sigv4` (`caps: []`): Full AWS Signature Version 4 (Authorization header, Presigned URLs, `UNSIGNED-PAYLOAD`, `STREAMING-AWS4-HMAC-SHA256-PAYLOAD`, `Content-MD5`, multipart composite ETag) verified against official AWS test vectors
- [x] `pkg/s3xml` (`caps: []`): S3 XML codecs, AWS error envelopes, virtual-hosted & path-style routing, byte-Range, Conditionals, UTC date formatters
- [x] `pkg/chunk`, `pkg/meta`, `pkg/engine`, `pkg/server`, `app/b4`: Scale-down local single binary + scale-up `b4 node` storage daemons (`4+2` RS) + `bloodpact` Multi-VSR metadata replication
- [x] Live `boto3` S3 conformance suite + 6-daemon `4+2` RS + 3-node `bloodpact` chaos probe (`SIGKILL` + on-disk shard bit-flip -> byte-identical reconstruction & auto-heal)

## v0.2.0 — CLI, TUI, Config Formats, TLS 1.3 & Extended S3 Parity ✅ (Current)
- [x] Multi-format config loader (`.toml` default + `.yml`/`.yaml` + `.json`) + multi-key IAM credentials with per-key `readonly` enforcement
- [x] Built-in AWS SigV4 S3 CLI subcommands (`b4 mb`, `b4 rb`, `b4 ls`, `b4 cp`, `b4 rm`, `b4 stat`) and live cluster TUI (`b4 --top`)
- [x] Native pure-Blood TLS 1.3 HTTPS listener (`pkg/tls`) + `Transfer-Encoding: chunked` / `STREAMING-UNSIGNED-PAYLOAD-TRAILER` support
- [x] `UploadPartCopy` (with `CopySourceRange`), `ListObjectVersions`, `ListMultipartUploads`, and Bucket Lifecycle (`GET`/`PUT`/`DELETE /bucket?lifecycle`)
- [x] Embeddable zero-socket `pkg/engine` (`caps: [.Clock, .Fs, .Net]`) wired into `bloodmist` R2 Worker bindings

## v0.3.0 — Performance Sweep, Security Review, `ceph/s3-tests` & OpenTelemetry
- [ ] **Performance sweep:** Streaming multi-chunk striping (4 MiB stripes for multi-GB objects), SIMD/table-accelerated `GF(2^8)` multiplication, and `bsqlite` indexed metadata option
- [ ] **Security review:** Adversarial S3 XML/SigV4/Range/Path-traversal/DoS audit + `ceph/s3-tests` (MIT) CI suite
- [ ] Background continuous bit-rot scrubber & whole-node decommissioning/rebalancing via `bloodpact/pkg/swim`
- [ ] OpenTelemetry OTLP tracing & metrics (`pkg/otel`)
