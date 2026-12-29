# b4

**Pure-Blood S3 / Backblaze B2 / Cloudflare R2-compatible object store** (`Blood 0.0.26`, MIT licensed, zero `unsafe`, `0` lint findings) — engineered to **scale down** to an embedded zero-socket library inside [`bloodmist`](https://github.com/mcroydon/bloodmist) or a single-binary server, and **scale up** across distributed storage daemons with **`4+2` Reed-Solomon erasure coding** coordinated by [`bloodpact`](https://github.com/mcroydon/bloodpact).

```text
  Clients: boto3 / aws s3 / rclone / Presigned URLs / Public Buckets / bloodmist Workers
                                           │
             ┌─────────────────────────────┴─────────────────────────────┐
             ▼                                                           ▼
  Scale-Down (Single Binary / Embedded)                Scale-Up (Distributed Cluster)
  • `b4 server --data ./data` (~660 KB)                • Stateless `b4 server` S3 gateways
  • Zero-socket `pkg/engine` in bloodmist              • Metadata: `bloodpact` Multi-VSR + PAR
  • Atomic local chunks (`1+0`, BLAKE3)                • Placement: HRW Rendezvous hashing
  • Durable BLAKE3-verified `b4.meta`                  • Data Plane: 6+ `b4 node` daemons
                                                         running `4+2` Cauchy GF(2^8) Reed-Solomon
                                                         with BLAKE3 bit-rot detection & auto-heal!
```

## Highlights
- **Real AWS SDK Compatibility (`boto3` verified):**
  - Full **AWS Signature Version 4 (`AWS4-HMAC-SHA256`)**: Authorization header, **Presigned URLs** (`GET`/`PUT`), `UNSIGNED-PAYLOAD`, `STREAMING-AWS4-HMAC-SHA256-PAYLOAD`, `Expect: 100-continue`, path-style & virtual-hosted-style addressing.
  - **Buckets:** `ListBuckets`, `CreateBucket`, `HeadBucket`, `DeleteBucket`, `Versioning`, `CORS`, `BucketPolicy` (with R2-style public read buckets).
  - **Objects:** `PutObject` (`Content-MD5`, `If-None-Match: *`, `x-amz-meta-*`, `Content-Type`, `Cache-Control`), `GetObject` (`Range` `206`, `If-Match`, `If-None-Match`), `HeadObject`, `DeleteObject`, batch `DeleteObjects`, `CopyObject`, `ObjectTagging`, `ListObjectsV2` (`prefix`, `delimiter`, `CommonPrefixes`, `ContinuationToken`) & `ListObjects` v1.
  - **Multipart Uploads:** `CreateMultipartUpload`, `UploadPart`, `ListParts`, `CompleteMultipartUpload` (exact S3 composite `-<N>` ETag), `AbortMultipartUpload`.
- **Day-1 `4+2` Cauchy Reed-Solomon Erasure Coding (`pkg/rs`, `caps: []`):**
  - Systematic `GF(2^8)` Cauchy matrix — zero decode overhead on healthy reads; survives **any 2 dead or bit-flipped storage daemons** with only 1.5× storage overhead; automatically detects silent bit-rot via per-shard BLAKE3-128 checksums and heals corrupted shards on disk on the fly!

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

# 4. Run live boto3 S3 conformance & 6-daemon 4+2 RS chaos probe
.cache/venv/bin/python3 tools/conformance/s3_and_rs_probe.py
```

## Roadmap
See [ROADMAP.md](ROADMAP.md) — next up: `.toml`/`.yml`/`.json` configs, TLS 1.3 (`pkg/tls`), built-in `b4 mb/ls/cp/rm/stat` CLI & `b4 --top` TUI, `bloodmist` zero-socket R2 Worker bindings, `ceph/s3-tests`, performance sweep, security review, and OpenTelemetry (`pkg/otel`).

## License
MIT — Copyright (c) 2026 Matt Croydon.
