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

## v0.3.0 — Branchless GF(2^8) RS, Security Hardening, Chaos Suite, Peer mTLS 1.3 & OTEL ✅ (Current)
- [x] **Branchless 256-byte row-table `GF(2^8)` Reed-Solomon multiplication (`pkg/rs`)**
- [x] **Adversarial S3 HTTP security hardening (`pkg/server`):** CL+TE smuggling rejection (`400`), strict `Content-Length` conflict checks, `64 KiB` header cap (`431`), Slowloris idle sweep, CRLF sanitization, S3 key length/NUL validation, and `X-Content-Type-Options: nosniff`
- [x] **Pure-Blood Peer mTLS 1.3 (`pkg/chunk/peer_mtls.blood`):** TLS 1.3 + `MTLS1`/`AUTH1` CA-verified mutual X.509 authentication between `b4 server` and `b4 node` daemons
- [x] **OpenTelemetry OTLP/HTTP tracing (`pkg/server/otel.blood`):** W3C `traceparent` + OTLP/HTTP JSON span export
- [x] **6-daemon 4+2 RS `SIGKILL` + bit-rot self-healing + security + OTEL + mTLS CI probe (`conformance/chaos_security_probe.py`)**

## v0.3.1 — 4 MiB Multi-Chunk RS Striping & Background Bit-Rot Scrubber ✅ (Current)
- [x] **4 MiB Multi-Chunk Streaming Striping (`pkg/chunk`, `pkg/meta`):** Bounded 4 MiB Cauchy RS stripes (`--stripe-bytes`, `META_MAGIC_V2` backwards-compatible manifests) with per-stripe HRW placement and online healing
- [x] **Background Continuous Bit-Rot Scrubber (`pkg/chunk.scrub_blob`, `pkg/engine`, `pkg/server`):** Periodic round-robin + on-demand `POST /_b4/scrub` proactive BLAKE3 verification & RS self-healing across ALL data + parity shards on cold objects without client reads (`conformance/striping_scrub_probe.py`)

## v0.3.2 — Whole-Node Decommissioning & Automatic HRW Shard Rebalancing ✅ (Current)
- [x] **Elastic Cluster Rebalancing (`pkg/chunk.rebalance_blob`, `pkg/engine`, `pkg/server`):** Live `GET /_b4/nodes`, `POST /_b4/nodes/add`, `POST /_b4/rebalance`, and `POST /_b4/decommission` (preserving `k+m` RS redundancy, reconstructing missing shards from dead/crashed nodes via Cauchy RS, migrating shards to new HRW targets, and cleaning up old node copies), verified by `conformance/rebalance_probe.py`

## v0.3.3 — `bsqlite` Indexed Metadata & Extended S3 Conformance Suite ✅ (Current)
- [x] **Pure-Blood `bsqlite` B-tree Indexed Metadata (`--meta-sqlite`, `pkg/meta/sqlite_index.blood`):** Composite B-tree index `idx_b4_objects_latest(bucket, latest, is_delete_marker, key)` in `<data_dir>/b4_index.sqlite` accelerating `ListObjectsV2` prefix/delimiter/pagination range scans with C `sqlite3` `PRAGMA integrity_check` interoperability (`meta_sqlite` & `indexed_list_queries` telemetry)
- [x] **Extended `ceph/s3-tests`-style S3 Conformance Suite (`conformance/s3_tests_compat.py`):** 14 automated `boto3` conformance suites covering bucket validation, pagination, prefix/delimiter folding, byte-range GET (`416`), conditionals (`If-Match`/`If-None-Match: *`), tagging, custom metadata, `CopyObject`, bulk `DeleteObjects`, multipart + `UploadPartCopy` + `Abort`, versioning + delete markers, CORS, Lifecycle, Presigned URLs, and C `sqlite3` verification of `b4_index.sqlite`
