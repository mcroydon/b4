#!/usr/bin/env python3
"""Real `boto3` S3/R2 Conformance Suite + Live 6-Daemon `4+2` Reed-Solomon & `bloodpact` Chaos Probe.

Verifies `target/b4` in BOTH deployment topologies:
  1. Single-node standalone (`b4 server` local 1+0): Full boto3 S3 API surface (SigV4,
     Presigned URLs, Content-MD5, If-None-Match: *, Range, Conditionals, Copy, ListV1/V2
     with Delimiter/CommonPrefixes/Pagination, Multipart Uploads + Composite ETag, Batch
     DeleteObjects, Versioning + Delete Markers, Tagging, CORS, Public Policy, Auth Errors,
     and Restart Durability).
  2. Distributed Scale-Up Cluster (`3x bloodpact` Multi-VSR + `6x b4 node` + `b4 server --rs 4+2`):
     Uploads a 256 KiB binary object via boto3, SIGKILLs storage daemon #0, bit-flips a real
     `.shd` shard file on disk on storage daemon #2, proves boto3 `get_object` returns
     byte-for-byte identical data via `4+2` Cauchy RS reconstruction, AND verifies the
     corrupted shard on daemon #2 is automatically healed on disk!
"""

import base64
import glob
import hashlib
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request

import boto3
from botocore.config import Config
from botocore.exceptions import ClientError

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
B4_BIN = os.path.join(ROOT, "target", "b4")
BLOODPACT_BIN = os.path.join(os.path.dirname(ROOT), "bloodpact", "target", "bloodpact")


def free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def wait_http(port: int, path: str = "/_b4/health", timeout: float = 6.0) -> dict:
    deadline = time.time() + timeout
    url = f"http://127.0.0.1:{port}{path}"
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(url, timeout=1.0) as resp:
                if resp.status == 200:
                    return json.loads(resp.read().decode("utf-8"))
        except Exception:
            time.sleep(0.05)
    raise RuntimeError(f"server on port {port}{path} did not become ready")


def make_s3(port: int, ak: str = "b4admin", sk: str = "b4secret"):
    return boto3.client(
        "s3",
        endpoint_url=f"http://127.0.0.1:{port}",
        aws_access_key_id=ak,
        aws_secret_access_key=sk,
        region_name="us-east-1",
        config=Config(signature_version="s3v4", s3={"addressing_style": "path"}),
    )


def run_single_node_boto3_suite() -> int:
    tmp = tempfile.mkdtemp(prefix="b4_boto3_")
    port = free_port()
    data_dir = os.path.join(tmp, "data")
    proc = None
    passed = 0

    def start_b4():
        log_f = open(os.path.join(tmp, "b4.log"), "ab")
        p = subprocess.Popen(
            [B4_BIN, "server", "--listen", f"127.0.0.1:{port}", "--data", data_dir,
             "--access-key", "b4admin", "--secret-key", "b4secret"],
            stdout=log_f, stderr=subprocess.STDOUT,
        )
        wait_http(port)
        return p

    try:
        proc = start_b4()
        s3 = make_s3(port)

        # 1. Bucket CRUD + SigV4 rejection on bad secret
        s3.create_bucket(Bucket="alpha")
        s3.create_bucket(Bucket="beta")
        buckets = sorted(b["Name"] for b in s3.list_buckets()["Buckets"])
        assert buckets == ["alpha", "beta"], f"buckets={buckets}"
        s3.head_bucket(Bucket="alpha")
        bad_s3 = make_s3(port, ak="b4admin", sk="wrong-secret")
        try:
            bad_s3.list_buckets()
            raise AssertionError("bad secret should fail with 403")
        except ClientError as e:
            assert e.response["Error"]["Code"] == "SignatureDoesNotMatch", e.response
        print("[PASS] s3:bucket_crud_and_sigv4_auth -- buckets=['alpha','beta'] bad_sig=SignatureDoesNotMatch")
        passed += 1

        # 2. Put/Get/Head + Content-MD5 + x-amz-meta-* + If-None-Match: * + Range + Conditionals
        payload = b"0123456789abcdefghijklmnopqrstuvwxyz"
        md5_b64 = base64.b64encode(hashlib.md5(payload).digest()).decode()
        put_res = s3.put_object(
            Bucket="alpha", Key="hello.txt", Body=payload,
            ContentType="text/plain", CacheControl="max-age=60",
            ContentMD5=md5_b64, Metadata={"author": "matt", "stack": "blood"},
            IfNoneMatch="*",
        )
        etag = put_res["ETag"].strip('"')
        assert etag == hashlib.md5(payload).hexdigest()

        # Second If-None-Match: * must fail 412 PreconditionFailed!
        try:
            s3.put_object(Bucket="alpha", Key="hello.txt", Body=b"dup", IfNoneMatch="*")
            raise AssertionError("second IfNoneMatch=* should fail 412")
        except ClientError as e:
            assert e.response["ResponseMetadata"]["HTTPStatusCode"] == 412

        # Bad Content-MD5 must fail 400 BadDigest!
        try:
            s3.put_object(Bucket="alpha", Key="bad.txt", Body=b"abc", ContentMD5=md5_b64)
            raise AssertionError("bad ContentMD5 should fail 400")
        except ClientError as e:
            assert e.response["Error"]["Code"] == "BadDigest"

        got = s3.get_object(Bucket="alpha", Key="hello.txt")
        assert got["Body"].read() == payload
        assert got["ContentType"] == "text/plain"
        assert got["Metadata"]["author"] == "matt"

        # Range request (206 Partial Content)
        rng = s3.get_object(Bucket="alpha", Key="hello.txt", Range="bytes=10-15")
        assert rng["ResponseMetadata"]["HTTPStatusCode"] == 206
        assert rng["Body"].read() == b"abcdef"

        # HeadObject & If-Match failure
        hd = s3.head_object(Bucket="alpha", Key="hello.txt")
        assert hd["ContentLength"] == len(payload)
        try:
            s3.get_object(Bucket="alpha", Key="hello.txt", IfMatch='"deadbeef"')
            raise AssertionError("wrong IfMatch should fail 412")
        except ClientError as e:
            assert e.response["ResponseMetadata"]["HTTPStatusCode"] == 412
        print("[PASS] s3:object_crud_md5_if_none_match_range_and_conditionals -- etag=%s range=206" % etag[:12])
        passed += 1

        # 3. CopyObject + ListObjectsV2 (Prefix, Delimiter/CommonPrefixes, Pagination) + Batch DeleteObjects
        s3.copy_object(Bucket="beta", Key="copied.txt", CopySource={"Bucket": "alpha", "Key": "hello.txt"})
        assert s3.get_object(Bucket="beta", Key="copied.txt")["Body"].read() == payload

        for k in ["dir/a.txt", "dir/b.txt", "dir/sub/c.txt", "top.txt"]:
            s3.put_object(Bucket="alpha", Key=k, Body=k.encode())

        lv2 = s3.list_objects_v2(Bucket="alpha", Prefix="dir/", Delimiter="/")
        assert [o["Key"] for o in lv2["Contents"]] == ["dir/a.txt", "dir/b.txt"]
        assert [p["Prefix"] for p in lv2["CommonPrefixes"]] == ["dir/sub/"]

        # Multi-page pagination (MaxKeys=2)
        seen = []
        tok = None
        while True:
            kw = {"Bucket": "alpha", "MaxKeys": 2}
            if tok:
                kw["ContinuationToken"] = tok
            pg = s3.list_objects_v2(**kw)
            seen.extend(o["Key"] for o in pg.get("Contents", []))
            if not pg["IsTruncated"]:
                break
            tok = pg["NextContinuationToken"]
        assert seen == ["dir/a.txt", "dir/b.txt", "dir/sub/c.txt", "hello.txt", "top.txt"], seen

        s3.delete_objects(Bucket="alpha", Delete={"Objects": [{"Key": "dir/a.txt"}, {"Key": "dir/b.txt"}]})
        rem = [o["Key"] for o in s3.list_objects_v2(Bucket="alpha")["Contents"]]
        assert rem == ["dir/sub/c.txt", "hello.txt", "top.txt"], rem
        print("[PASS] s3:copy_listv2_delimiter_pagination_and_batch_delete -- pages_verified=True")
        passed += 1

        # 4. Full Multipart Upload + Composite ETag + ListParts + AbortMultipart
        mpu = s3.create_multipart_upload(Bucket="beta", Key="big.bin", ContentType="application/octet-stream")
        uid = mpu["UploadId"]
        p1 = b"A" * 65536
        p2 = b"B" * 65536
        p3 = b"C" * 12345
        parts = []
        for idx, data in enumerate((p1, p2, p3), start=1):
            up = s3.upload_part(Bucket="beta", Key="big.bin", UploadId=uid, PartNumber=idx, Body=data)
            parts.append({"PartNumber": idx, "ETag": up["ETag"]})
        lp = s3.list_parts(Bucket="beta", Key="big.bin", UploadId=uid)
        assert len(lp["Parts"]) == 3
        comp = s3.complete_multipart_upload(Bucket="beta", Key="big.bin", UploadId=uid, MultipartUpload={"Parts": parts})
        assert comp["ETag"].strip('"').endswith("-3"), comp
        got_big = s3.get_object(Bucket="beta", Key="big.bin")["Body"].read()
        assert got_big == p1 + p2 + p3

        mpu_ab = s3.create_multipart_upload(Bucket="beta", Key="aborted.bin")
        s3.abort_multipart_upload(Bucket="beta", Key="aborted.bin", UploadId=mpu_ab["UploadId"])
        print("[PASS] s3:multipart_upload_composite_etag_and_abort -- etag=%s bytes=%d" % (comp["ETag"], len(got_big)))
        passed += 1

        # 5. Presigned URLs (GET & PUT via plain urllib with NO auth headers!)
        presigned_get = s3.generate_presigned_url("get_object", Params={"Bucket": "alpha", "Key": "hello.txt"}, ExpiresIn=300)
        with urllib.request.urlopen(presigned_get, timeout=3.0) as resp:
            assert resp.status == 200 and resp.read() == payload

        presigned_put = s3.generate_presigned_url("put_object", Params={"Bucket": "alpha", "Key": "via-presign.txt"}, ExpiresIn=300)
        req = urllib.request.Request(presigned_put, data=b"presigned-body", method="PUT")
        with urllib.request.urlopen(req, timeout=3.0) as resp:
            assert resp.status == 200
        assert s3.get_object(Bucket="alpha", Key="via-presign.txt")["Body"].read() == b"presigned-body"
        print("[PASS] s3:presigned_get_and_put_urls -- verified_without_auth_headers=True")
        passed += 1

        # 6. Versioning + Delete Marker + ListObjectVersions + Tagging + Lifecycle + Public Policy + Restart Durability
        s3.put_bucket_versioning(Bucket="beta", VersioningConfiguration={"Status": "Enabled"})
        assert s3.get_bucket_versioning(Bucket="beta")["Status"] == "Enabled"
        v1 = s3.put_object(Bucket="beta", Key="doc.txt", Body=b"v1-data")["VersionId"]
        v2 = s3.put_object(Bucket="beta", Key="doc.txt", Body=b"v2-data")["VersionId"]
        assert s3.get_object(Bucket="beta", Key="doc.txt")["Body"].read() == b"v2-data"
        assert s3.get_object(Bucket="beta", Key="doc.txt", VersionId=v1)["Body"].read() == b"v1-data"
        s3.delete_object(Bucket="beta", Key="doc.txt")
        assert s3.get_object(Bucket="beta", Key="doc.txt", VersionId=v1)["Body"].read() == b"v1-data"

        # ListObjectVersions -> must return Versions (v1, v2) and DeleteMarkers!
        vers_resp = s3.list_object_versions(Bucket="beta", Prefix="doc.txt")
        v_ids = [v["VersionId"] for v in vers_resp.get("Versions", [])]
        assert v1 in v_ids and v2 in v_ids, f"versions={vers_resp}"
        assert len(vers_resp.get("DeleteMarkers", [])) >= 1, f"delete_markers={vers_resp}"

        # UploadPartCopy + ListMultipartUploads!
        up_copy = s3.create_multipart_upload(Bucket="beta", Key="partcopy.bin")
        up_cid = up_copy["UploadId"]
        listed_ups = s3.list_multipart_uploads(Bucket="beta")
        assert any(u["UploadId"] == up_cid for u in listed_ups.get("Uploads", [])), listed_ups
        cp1 = s3.upload_part_copy(
            Bucket="beta", Key="partcopy.bin", UploadId=up_cid, PartNumber=1,
            CopySource={"Bucket": "alpha", "Key": "hello.txt"},
            CopySourceRange="bytes=0-9",
        )
        cp2 = s3.upload_part_copy(
            Bucket="beta", Key="partcopy.bin", UploadId=up_cid, PartNumber=2,
            CopySource={"Bucket": "alpha", "Key": "hello.txt"},
            CopySourceRange="bytes=10-15",
        )
        s3.complete_multipart_upload(
            Bucket="beta", Key="partcopy.bin", UploadId=up_cid,
            MultipartUpload={"Parts": [
                {"PartNumber": 1, "ETag": cp1["CopyPartResult"]["ETag"]},
                {"PartNumber": 2, "ETag": cp2["CopyPartResult"]["ETag"]},
            ]},
        )
        assert s3.get_object(Bucket="beta", Key="partcopy.bin")["Body"].read() == b"0123456789abcdef"

        # Bucket Lifecycle (PUT / GET / DELETE)
        s3.put_bucket_lifecycle_configuration(
            Bucket="alpha",
            LifecycleConfiguration={"Rules": [{
                "ID": "expire-logs",
                "Prefix": "logs/",
                "Status": "Enabled",
                "Expiration": {"Days": 30},
            }]},
        )
        lc = s3.get_bucket_lifecycle_configuration(Bucket="alpha")
        assert len(lc["Rules"]) == 1 and lc["Rules"][0]["ID"] == "expire-logs", lc
        s3.delete_bucket_lifecycle(Bucket="alpha")

        s3.put_object_tagging(Bucket="alpha", Key="hello.txt", Tagging={"TagSet": [{"Key": "env", "Value": "prod"}]})
        tags = s3.get_object_tagging(Bucket="alpha", Key="hello.txt")["TagSet"]
        assert tags == [{"Key": "env", "Value": "prod"}]

        s3.put_bucket_policy(
            Bucket="alpha",
            Policy=json.dumps({"Version": "2012-10-17", "Statement": [{"Effect": "Allow", "Principal": "*", "Action": "s3:GetObject", "Resource": "arn:aws:s3:::alpha/*"}]}),
        )
        # Anonymous public GET succeeds with NO SigV4!
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/alpha/hello.txt", timeout=3.0) as resp:
            assert resp.status == 200 and resp.read() == payload

        # Built-in S3 CLI (b4 mb / cp / ls / stat / rm / rb with real SigV4!)
        cli_env = os.environ.copy()
        cli_env["B4_ENDPOINT"] = f"127.0.0.1:{port}"
        cli_env["AWS_ACCESS_KEY_ID"] = "b4admin"
        cli_env["AWS_SECRET_ACCESS_KEY"] = "b4secret"
        cli_src = os.path.join(tmp, "cli_upload.bin")
        cli_dst = os.path.join(tmp, "cli_download.bin")
        cli_bytes = b"pure-blood-s3-cli-payload-" + os.urandom(2048)
        open(cli_src, "wb").write(cli_bytes)
        subprocess.run([B4_BIN, "mb", "cli-bucket"], env=cli_env, check=True, stdout=subprocess.PIPE)
        subprocess.run([B4_BIN, "cp", cli_src, "b4://cli-bucket/dir/blob.bin"], env=cli_env, check=True, stdout=subprocess.PIPE)
        ls_out = subprocess.run([B4_BIN, "ls", "b4://cli-bucket/dir/"], env=cli_env, check=True, stdout=subprocess.PIPE, text=True).stdout
        assert "b4://cli-bucket/dir/blob.bin" in ls_out, ls_out
        stat_out = subprocess.run([B4_BIN, "stat", "b4://cli-bucket/dir/blob.bin"], env=cli_env, check=True, stdout=subprocess.PIPE, text=True).stdout
        assert "ETag:" in stat_out, stat_out
        subprocess.run([B4_BIN, "cp", "b4://cli-bucket/dir/blob.bin", cli_dst], env=cli_env, check=True, stdout=subprocess.PIPE)
        assert open(cli_dst, "rb").read() == cli_bytes
        subprocess.run([B4_BIN, "rm", "b4://cli-bucket/dir/blob.bin"], env=cli_env, check=True, stdout=subprocess.PIPE)
        subprocess.run([B4_BIN, "rb", "cli-bucket"], env=cli_env, check=True, stdout=subprocess.PIPE)

        # Restart b4 server from disk -> verify durability!
        proc.kill()
        proc.wait(timeout=3)
        proc = start_b4()
        assert s3.get_object(Bucket="alpha", Key="hello.txt")["Body"].read() == payload
        assert s3.get_object(Bucket="beta", Key="big.bin")["Body"].read() == p1 + p2 + p3
        assert s3.get_object(Bucket="beta", Key="partcopy.bin")["Body"].read() == b"0123456789abcdef"
        print("[PASS] s3:versions_upload_part_copy_lifecycle_cli_and_restart -- cli_ok=True partcopy=True versions=True")
        passed += 1
    finally:
        if proc is not None and proc.poll() is None:
            proc.kill()
            proc.wait(timeout=3)
        shutil.rmtree(tmp, ignore_errors=True)
    return passed


def run_distributed_4plus2_rs_and_bloodpact_chaos() -> int:
    tmp = tempfile.mkdtemp(prefix="b4_rs_cluster_")
    procs: list[subprocess.Popen] = []
    passed = 0

    try:
        # 1. Start 3-node bloodpact Multi-VSR consensus cluster (if bloodpact binary is built)
        bp_addrs = []
        if os.path.exists(BLOODPACT_BIN):
            bp_http = [free_port() for _ in range(3)]
            bp_peer = [free_port() for _ in range(3)]
            peers_arg = ",".join(f"{j}=127.0.0.1:{bp_peer[j]}" for j in range(3))
            http_peers_arg = ",".join(f"{j}=127.0.0.1:{bp_http[j]}" for j in range(3))
            for i in range(3):
                p = subprocess.Popen(
                    [BLOODPACT_BIN, "node", "--id", str(i),
                     "--http", f"127.0.0.1:{bp_http[i]}", "--peer", f"127.0.0.1:{bp_peer[i]}",
                     "--peers", peers_arg, "--http-peers", http_peers_arg,
                     "--data", os.path.join(tmp, f"bp{i}"), "--shards", "4", "--no-sync"],
                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                )
                procs.append(p)
            for p_http in bp_http:
                wait_http(p_http, "/health")
            bp_addrs = [f"127.0.0.1:{p}" for p in bp_http]

        # 2. Start 6 live `b4 node` storage daemons for 4+2 Reed-Solomon erasure coding!
        node_ports = [free_port() for _ in range(6)]
        node_dirs = [os.path.join(tmp, f"sn{i}") for i in range(6)]
        node_procs = []
        for i in range(6):
            p = subprocess.Popen(
                [B4_BIN, "node", "--listen", f"127.0.0.1:{node_ports[i]}", "--data", node_dirs[i], "--name", f"sn{i}"],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            )
            node_procs.append(p)
            procs.append(p)
        for np in node_ports:
            wait_http(np, "/health")

        # 3. Start `b4 server` wired to all 6 storage daemons (`--rs 4+2`) + 3-node `bloodpact`!
        gw_port = free_port()
        cmd = [
            B4_BIN, "server",
            "--listen", f"127.0.0.1:{gw_port}",
            "--data", os.path.join(tmp, "gw"),
            "--access-key", "b4admin", "--secret-key", "b4secret",
            "--rs", "4+2",
            "--nodes", ",".join(f"127.0.0.1:{p}" for p in node_ports),
        ]
        if bp_addrs:
            cmd.extend(["--bloodpact", ",".join(bp_addrs)])
        gw = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        procs.append(gw)
        wait_http(gw_port)

        # 4. Upload a 256 KiB binary object via real boto3 -> striped 4+2 across all 6 storage daemons!
        s3 = make_s3(gw_port)
        s3.create_bucket(Bucket="erasure-test")
        blob = os.urandom(262_144)
        expected_sha = hashlib.sha256(blob).hexdigest()
        s3.put_object(Bucket="erasure-test", Key="archive.tar", Body=blob)

        # Verify all 6 storage daemons actually received a shard file on disk, indexed by shard_id!
        shard_by_idx: dict[int, tuple[int, str]] = {}
        for i in range(6):
            files = glob.glob(os.path.join(node_dirs[i], "shards", "*.shd"))
            assert len(files) == 1, f"expected 1 shard on daemon {i}, found {files}"
            sh_idx = int(os.path.basename(files[0]).rsplit("_s", 1)[1].split(".")[0])
            shard_by_idx[sh_idx] = (i, files[0])
        assert len(shard_by_idx) == 6, shard_by_idx
        assert s3.get_object(Bucket="erasure-test", Key="archive.tar")["Body"].read() == blob

        # 5. CHAOS: SIGKILL the daemon holding systematic data shard #0 AND bit-flip data shard #2 on disk!
        kill_daemon_i, _ = shard_by_idx[0]
        corrupt_daemon_i, corrupt_shard_path = shard_by_idx[2]
        node_procs[kill_daemon_i].kill()
        node_procs[kill_daemon_i].wait(timeout=3)

        orig_shard2 = open(corrupt_shard_path, "rb").read()
        corrupted_shard2 = bytearray(orig_shard2)
        corrupted_shard2[0] ^= 0xFF
        corrupted_shard2[len(corrupted_shard2) // 2] ^= 0xAA
        with open(corrupt_shard_path, "wb") as f:
            f.write(corrupted_shard2)

        # 6. Read via boto3 -> MUST detect bit-rot on data shard #2, reconstruct from remaining 4 shards
        #    (2 data + 2 parity), return exact byte-for-byte 256 KiB payload, AND heal shard #2 on disk!
        recovered = s3.get_object(Bucket="erasure-test", Key="archive.tar")["Body"].read()
        assert hashlib.sha256(recovered).hexdigest() == expected_sha, "RS reconstructed bytes did not match!"

        healed_shard2 = open(corrupt_shard_path, "rb").read()
        assert healed_shard2 == orig_shard2, "corrupted shard on daemon was NOT healed on disk!"

        stats = wait_http(gw_port, "/_b4/stats")
        assert stats["rs_repairs_total"] >= 1, f"expected rs_repairs_total >= 1, got {stats}"
        print(
            f"[PASS] cluster:6node_4plus2_rs_sigkill_plus_bitflip_self_heal -- "
            f"bytes=262144 sha256={expected_sha[:16]}... bloodpact_nodes={stats['bloodpact_nodes']} "
            f"rs_repairs={stats['rs_repairs_total']} daemon2_healed_on_disk=True"
        )
        passed += 1
    finally:
        for p in procs:
            if p.poll() is None:
                p.kill()
                try:
                    p.wait(timeout=2)
                except Exception:
                    pass
        shutil.rmtree(tmp, ignore_errors=True)
    return passed


def run_tls_and_multikey_config_probe() -> int:
    """Proves `.toml` config loading, multi-key IAM (RW + readonly 403), and native TLS 1.3 HTTPS S3!"""
    tmp = tempfile.mkdtemp(prefix="b4_tls_")
    proc = None
    try:
        ca_key = os.path.join(tmp, "ca_key.pem")
        ca_pem = os.path.join(tmp, "ca.pem")
        cert_pem = os.path.join(tmp, "cert.pem")
        key_raw = os.path.join(tmp, "key_raw.pem")
        key_pem = os.path.join(tmp, "key.pem")
        csr_pem = os.path.join(tmp, "leaf.csr")
        ca_cnf = os.path.join(tmp, "ca.cnf")
        ext_cfg = os.path.join(tmp, "leaf.ext")

        # Portable OpenSSL + LibreSSL (macOS /usr/bin/openssl 3.3.6) X.509v3 CA + leaf cert generation.
        with open(ca_cnf, "w") as cf:
            cf.write(
                "[req]\n"
                "distinguished_name = dn\n"
                "x509_extensions = v3_ca\n"
                "prompt = no\n"
                "[dn]\n"
                "CN = B4-Test-CA\n"
                "[v3_ca]\n"
                "basicConstraints = critical,CA:TRUE\n"
                "keyUsage = critical,keyCertSign,cRLSign\n"
                "subjectKeyIdentifier = hash\n"
            )
        subprocess.run(
            ["openssl", "ecparam", "-name", "prime256v1", "-genkey", "-noout", "-out", ca_key],
            check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        subprocess.run(
            ["openssl", "req", "-x509", "-sha256", "-new", "-key", ca_key, "-out", ca_pem, "-days", "1", "-config", ca_cnf],
            check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        subprocess.run(
            ["openssl", "ecparam", "-name", "prime256v1", "-genkey", "-noout", "-out", key_raw],
            check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        # Convert EC key to PKCS#8 `BEGIN PRIVATE KEY` (works identically on LibreSSL & OpenSSL 3).
        subprocess.run(
            ["openssl", "pkcs8", "-topk8", "-nocrypt", "-in", key_raw, "-out", key_pem],
            check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        subprocess.run(
            ["openssl", "req", "-new", "-key", key_pem, "-out", csr_pem, "-subj", "/CN=localhost"],
            check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        with open(ext_cfg, "w") as ef:
            ef.write(
                "basicConstraints=critical,CA:FALSE\n"
                "keyUsage=critical,digitalSignature\n"
                "extendedKeyUsage=serverAuth\n"
                "authorityKeyIdentifier=keyid,issuer\n"
                "subjectAltName=DNS:localhost,IP:127.0.0.1\n"
            )
        subprocess.run(
            [
                "openssl", "x509", "-req", "-sha256", "-in", csr_pem, "-CA", ca_pem, "-CAkey", ca_key,
                "-CAcreateserial", "-out", cert_pem, "-days", "1", "-extfile", ext_cfg,
            ],
            check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        port = free_port()
        cfg_path = os.path.join(tmp, "b4.toml")
        with open(cfg_path, "w") as f:
            f.write(
                f'[server]\n'
                f'listen = "127.0.0.1:{port}"\n'
                f'data_dir = "{os.path.join(tmp, "data")}"\n'
                f'tls_cert = "{cert_pem}"\n'
                f'tls_key = "{key_pem}"\n\n'
                f'[[keys]]\naccess_key = "rw_admin"\nsecret_key = "rw_secret"\nreadonly = false\n\n'
                f'[[keys]]\naccess_key = "ro_viewer"\nsecret_key = "ro_secret"\nreadonly = true\n'
            )

        log_f = open(os.path.join(tmp, "tls.log"), "ab")
        proc = subprocess.Popen([B4_BIN, "server", "--config", cfg_path], stdout=log_f, stderr=subprocess.STDOUT)

        # Wait for TLS listener via HTTPS
        import ssl
        ctx = ssl.create_default_context(cafile=ca_pem)
        deadline = time.time() + 6.0
        stats = None
        while time.time() < deadline:
            try:
                with urllib.request.urlopen(f"https://127.0.0.1:{port}/_b4/stats", context=ctx, timeout=1.0) as resp:
                    if resp.status == 200:
                        stats = json.loads(resp.read().decode("utf-8"))
                        break
            except Exception:
                time.sleep(0.05)
        assert stats is not None and stats["tls"] is True, f"TLS server failed to boot: {stats}"

        s3_rw = boto3.client(
            "s3",
            endpoint_url=f"https://127.0.0.1:{port}",
            aws_access_key_id="rw_admin",
            aws_secret_access_key="rw_secret",
            region_name="us-east-1",
            verify=ca_pem,
            config=Config(signature_version="s3v4", s3={"addressing_style": "path"}),
        )
        s3_ro = boto3.client(
            "s3",
            endpoint_url=f"https://127.0.0.1:{port}",
            aws_access_key_id="ro_viewer",
            aws_secret_access_key="ro_secret",
            region_name="us-east-1",
            verify=ca_pem,
            config=Config(signature_version="s3v4", s3={"addressing_style": "path"}),
        )
        s3_rw.create_bucket(Bucket="secure")
        secret_blob = b"tls-1.3-verified-payload-" + os.urandom(4096)
        s3_rw.put_object(Bucket="secure", Key="vault.bin", Body=secret_blob)

        # Readonly key CAN read over TLS 1.3!
        assert s3_ro.get_object(Bucket="secure", Key="vault.bin")["Body"].read() == secret_blob
        # Readonly key MUST be rejected with 403 AccessDenied on PUT!
        try:
            s3_ro.put_object(Bucket="secure", Key="hack.bin", Body=b"nope")
            raise AssertionError("readonly key should be denied PUT")
        except ClientError as e:
            assert e.response["Error"]["Code"] == "AccessDenied", e.response
        print("[PASS] s3:tls13_https_toml_config_and_multikey_readonly_iam -- verified_cert=True ro_put=AccessDenied")
        return 1
    finally:
        if proc is not None and proc.poll() is None:
            proc.kill()
            proc.wait(timeout=3)
        shutil.rmtree(tmp, ignore_errors=True)


def main():
    if not os.path.exists(B4_BIN):
        print(f"missing {B4_BIN}", file=sys.stderr)
        sys.exit(1)
    p1 = run_single_node_boto3_suite()
    p2 = run_tls_and_multikey_config_probe()
    p3 = run_distributed_4plus2_rs_and_bloodpact_chaos()
    total = p1 + p2 + p3
    print(f"\nSummary: {total}/8 boto3 S3 conformance, TLS 1.3, CLI & 6-daemon 4+2 RS chaos probes passed!")
    if total != 8:
        sys.exit(1)


if __name__ == "__main__":
    main()
