# b4

**Pure-Blood S3 / Backblaze B2 / Cloudflare R2-compatible object store** (`Blood 0.0.28`, MIT licensed, zero `unsafe`, `0` lint findings) — engineered to **scale down** to an embedded zero-socket library inside [`bloodmist`](https://github.com/mcroydon/bloodmist) or a single-binary server, and **scale up** across distributed storage daemons with **4 MiB striped `4+2` Cauchy Reed-Solomon erasure coding**, **HTTP/2**, **AWS-LC TLS 1.3 & SigV4**, and **Ed25519 Peer mTLS 1.3** coordinated by [`bloodpact`](https://github.com/mcroydon/bloodpact).

```text
  Clients: boto3 / aws s3 / rclone / Presigned URLs / Public Buckets / bloodmist Workers
                                           │  HTTP/2 (h2/h2c) · HTTP/1.1 · AWS-LC TLS 1.3
             ┌─────────────────────────────┴─────────────────────────────┐
             ▼                                                           ▼
  Scale-Down (Single Binary / Embedded)                Scale-Up (Distributed Cluster)
  • `b4 server --data ./data`                          • Stateless `b4 server` S3 gateways
  • Zero-socket `pkg/engine` in bloodmist              • Metadata: `bloodpact` Multi-VSR + PAR
  • Atomic local chunks (`1+0`, BLAKE3)                • Placement: HRW + online rebalance
  • `bsqlite` B-tree index (`--meta-sqlite`)           • Data Plane: 6+ `b4 node` daemons over
    or durable BLAKE3-verified `b4.meta`                 Ed25519 Peer mTLS running 4 MiB striped
                                                         `4+2` Cauchy GF(2^8) Reed-Solomon with
                                                         continuous BLAKE3 scrub & auto-heal!
```

## Highlights
- **Real AWS SDK & `s3-tests` Compatibility (`boto3` verified over HTTP/1.1, HTTP/2 & AWS-LC TLS 1.3):**
  - Full **AWS Signature Version 4 (`AWS4-HMAC-SHA256` via statically-linked `crypto.awslc`)**: Authorization header, **Presigned URLs** (`GET`/`PUT`), `UNSIGNED-PAYLOAD`, `STREAMING-*` (`Transfer-Encoding: chunked` + aws-chunked), `Expect: 100-continue`, multi-key IAM (`readonly` enforcement), path-style & virtual-hosted-style addressing.
  - **HTTP/2 (`h2` ALPN + `h2c`), AWS-LC TLS 1.3 & Ed25519 Peer mTLS (`tls.awslc` / `crypto.awslc`):** Statically-linked AWS-LC with zero dynamic `libssl`/`libcrypto` links, PEM key zeroization, OpenTelemetry (`pkg/otel` W3C `traceparent` + OTLP/HTTP JSON), Prometheus `/metrics`, and multi-format configs (`.toml`, `.yml`/`.yaml`, `.json`).
  - **Buckets:** `ListBuckets`, `CreateBucket`, `HeadBucket`, `DeleteBucket`, `Versioning`, `ListObjectVersions`, `CORS`, `BucketPolicy` (with R2-style public read buckets), `Lifecycle`.
  - **Objects:** `PutObject` (`Content-MD5`, `If-None-Match: *`, `x-amz-meta-*`, `Content-Type`, `Cache-Control`), `GetObject` (`Range` `206`, `If-Match`, `If-None-Match`), `HeadObject`, `DeleteObject`, batch `DeleteObjects`, `CopyObject`, `ObjectTagging`, `ListObjectsV2` (`prefix`, `delimiter`, `CommonPrefixes`, `ContinuationToken`) & `ListObjects` v1.
  - **Multipart Uploads:** `CreateMultipartUpload`, `UploadPart`, `UploadPartCopy` (`CopySourceRange`), `ListParts`, `ListMultipartUploads`, `CompleteMultipartUpload` (exact S3 composite `-<N>` ETag), `AbortMultipartUpload`.
  - **`bsqlite` B-Tree Metadata Index (`--meta-sqlite`):** Scalable indexed object & prefix listing alongside durable BLAKE3-verified `b4.meta`.
- **Built-in S3 CLI & Live Cluster TUI:** `b4 mb`, `b4 rb`, `b4 ls`, `b4 cp`, `b4 rm`, `b4 stat`, `b4 presign`, and `b4 --top`!
- **4 MiB Striped `4+2` Cauchy Reed-Solomon Erasure Coding, Continuous Scrubber & Elastic Rebalance (`pkg/rs`, `caps: []`):**
  - Systematic `GF(2^8)` Cauchy matrix — zero decode overhead on healthy reads; bounded 4 MiB striping survives **any 2 dead or bit-flipped storage daemons** with 1.5× storage overhead; automatically detects silent bit-rot via per-shard BLAKE3-128 checksums and heals corrupted shards on the fly or proactively via `POST /_b4/scrub`; supports online node add, decommission, and HRW shard rebalancing.

## Quickstart

```sh
# 1. Verify workspace (0 lint findings) & unit/RS/SigV4 tests
blood check
blood lint
blood test

# 2. Build optimized single binary
blood build b4.main --opt 3 --lto thin -o target/b4

# 3a. Scale-Down: single-binary S3 server on http://127.0.0.1:9000
./target/b4 server --listen 127.0.0.1:9000 --data ./b4_data --access-key b4admin --secret-key b4secret

# 3b. Scale-Up: 6 storage daemons (`b4 node`) + `4+2` RS gateway (+ optional `bloodpact` cluster)
for i in 1 2 3 4 5 6; do
  ./target/b4 node --listen 127.0.0.1:910$i --data ./node$i --name sn$i &
done
./target/b4 server --listen 127.0.0.1:9000 --data ./gw --rs 4+2 \
  --nodes 127.0.0.1:9101,127.0.0.1:9102,127.0.0.1:9103,127.0.0.1:9104,127.0.0.1:9105,127.0.0.1:9106

# 4. Use built-in SigV4 S3 CLI or live cluster dashboard
./target/b4 mb assets
./target/b4 cp ./README.md b4://assets/README.md
./target/b4 ls b4://assets/
./target/b4 --top --target 127.0.0.1:9000

# 5. Run live boto3 S3 conformance, TLS 1.3, CLI & 6-daemon 4+2 RS chaos probe
.cache/venv/bin/python3 tools/conformance/s3_and_rs_probe.py
```

## Roadmap
See [ROADMAP.md](ROADMAP.md) — covering shipped **`v0.3.6`** (HTTP/2, statically-linked AWS-LC TLS 1.3 & SigV4, Ed25519 Peer mTLS 1.3, 4 MiB RS striping, continuous bit-rot scrubber, online node rebalancing, `--meta-sqlite` B-tree index, 12-part `s3-tests`, and OpenTelemetry).

## License
MIT — Copyright (c) 2026 Matt Croydon.
