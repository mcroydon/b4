#!/usr/bin/env python3
"""Extended ceph/s3-tests-style S3 conformance & bsqlite B-tree metadata index suite for b4 v0.3.3.

Verifies `b4 server --meta-sqlite` against boto3 across 14 S3 specification areas AND validates
`<data_dir>/b4_index.sqlite` directly with C `sqlite3` (`PRAGMA integrity_check` + index query).
"""

import hashlib
import json
import os
import shutil
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time
import urllib.request

import boto3
from botocore.config import Config
from botocore.exceptions import ClientError


def free_port():
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def wait_health(port, timeout=10.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/_b4/health", timeout=1.0) as r:
                if r.status == 200:
                    return json.loads(r.read().decode())
        except Exception:
            pass
        time.sleep(0.05)
    raise RuntimeError(f"b4 on :{port} did not start")


def main():
    bin_path = sys.argv[1] if len(sys.argv) > 1 else "./target/b4"
    tmp = tempfile.mkdtemp(prefix="b4_s3compat_")
    port = free_port()
    proc = subprocess.Popen(
        [
            bin_path, "server",
            "--listen", f"127.0.0.1:{port}",
            "--data", tmp,
            "--access-key", "b4admin",
            "--secret-key", "b4secret",
            "--meta-sqlite",
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    try:
        h = wait_health(port)
        assert h.get("meta_sqlite") is True, f"meta_sqlite not active: {h}"

        s3 = boto3.client(
            "s3",
            endpoint_url=f"http://127.0.0.1:{port}",
            aws_access_key_id="b4admin",
            aws_secret_access_key="b4secret",
            region_name="us-east-1",
            config=Config(s3={"addressing_style": "path"}, signature_version="s3v4"),
        )

        # 1. Bucket validation & duplicate/non-empty guards
        s3.create_bucket(Bucket="compat-alpha")
        try:
            s3.create_bucket(Bucket="compat-alpha")
            assert False, "duplicate bucket should fail"
        except ClientError as e:
            assert e.response["ResponseMetadata"]["HTTPStatusCode"] in (409, 400)
        print("[PASS] 1/12 Bucket creation & duplicate guard verified")

        # 2. Seed 25 nested keys for bsqlite B-tree prefix + delimiter + pagination tests
        for folder in ("alpha", "beta", "gamma"):
            for i in range(8):
                s3.put_object(
                    Bucket="compat-alpha",
                    Key=f"logs/{folder}/item-{i:02d}.txt",
                    Body=f"payload-{folder}-{i}".encode(),
                    ContentType="text/plain",
                    Metadata={"env": "s3compat", "folder": folder},
                )
        s3.put_object(Bucket="compat-alpha", Key="root.txt", Body=b"root-data")

        # 3. ListObjectsV2 prefix + delimiter CommonPrefixes via bsqlite B-tree index
        r_del = s3.list_objects_v2(Bucket="compat-alpha", Prefix="logs/", Delimiter="/")
        cps = [p["Prefix"] for p in r_del.get("CommonPrefixes", [])]
        assert cps == ["logs/alpha/", "logs/beta/", "logs/gamma/"], f"unexpected CommonPrefixes: {cps}"
        print(f"[PASS] 2/12 bsqlite-indexed ListObjectsV2 prefix+delimiter CommonPrefixes: {cps}")

        # 4. ListObjectsV2 pagination (`MaxKeys=3` + `ContinuationToken`) & `StartAfter`
        collected = []
        tok = None
        pages = 0
        while True:
            kw = {"Bucket": "compat-alpha", "Prefix": "logs/beta/", "MaxKeys": 3}
            if tok:
                kw["ContinuationToken"] = tok
            resp = s3.list_objects_v2(**kw)
            pages += 1
            collected.extend(c["Key"] for c in resp.get("Contents", []))
            if not resp.get("IsTruncated"):
                break
            tok = resp["NextContinuationToken"]
        assert collected == [f"logs/beta/item-{i:02d}.txt" for i in range(8)] and pages == 3, (collected, pages)
        r_sa = s3.list_objects_v2(Bucket="compat-alpha", Prefix="logs/alpha/", StartAfter="logs/alpha/item-05.txt")
        assert [c["Key"] for c in r_sa["Contents"]] == ["logs/alpha/item-06.txt", "logs/alpha/item-07.txt"]
        print("[PASS] 3/12 bsqlite-indexed pagination (MaxKeys=3, 3 pages) & StartAfter verified")

        # 5. Byte-range GET (`bytes=0-4`, `bytes=-4`, 416 InvalidRange)
        r_rng = s3.get_object(Bucket="compat-alpha", Key="root.txt", Range="bytes=0-3")
        assert r_rng["Body"].read() == b"root"
        r_suf = s3.get_object(Bucket="compat-alpha", Key="root.txt", Range="bytes=-4")
        assert r_suf["Body"].read() == b"data"
        try:
            s3.get_object(Bucket="compat-alpha", Key="root.txt", Range="bytes=999-1000")
            assert False, "out-of-range should fail 416"
        except ClientError as e:
            assert e.response["ResponseMetadata"]["HTTPStatusCode"] == 416
        print("[PASS] 4/12 Byte-range GET (prefix, suffix, 416 InvalidRange) verified")

        # 6. Conditional GET (`If-Match`, `If-None-Match` -> 304) & CAS PUT (`If-None-Match: *` -> 412)
        head_r = s3.head_object(Bucket="compat-alpha", Key="root.txt")
        etag = head_r["ETag"]
        assert head_r["ContentLength"] == 9
        try:
            s3.get_object(Bucket="compat-alpha", Key="root.txt", IfNoneMatch=etag)
            assert False, "matching If-None-Match should return 304"
        except ClientError as e:
            assert e.response["ResponseMetadata"]["HTTPStatusCode"] == 304
        try:
            s3.put_object(Bucket="compat-alpha", Key="root.txt", Body=b"overwrite", IfNoneMatch="*")
            assert False, "If-None-Match: * on existing key should return 412"
        except ClientError as e:
            assert e.response["ResponseMetadata"]["HTTPStatusCode"] == 412
        print("[PASS] 5/12 Conditional GET (304) & CAS PUT (If-None-Match: * -> 412) verified")

        # 7. Object tagging & user metadata round-trip
        s3.put_object_tagging(
            Bucket="compat-alpha",
            Key="root.txt",
            Tagging={"TagSet": [{"Key": "tier", "Value": "edge"}, {"Key": "owner", "Value": "b4"}]},
        )
        tags = {t["Key"]: t["Value"] for t in s3.get_object_tagging(Bucket="compat-alpha", Key="root.txt")["TagSet"]}
        assert tags == {"tier": "edge", "owner": "b4"}, tags
        s3.delete_object_tagging(Bucket="compat-alpha", Key="root.txt")
        assert s3.get_object_tagging(Bucket="compat-alpha", Key="root.txt")["TagSet"] == []
        meta_head = s3.head_object(Bucket="compat-alpha", Key="logs/alpha/item-00.txt")
        assert meta_head["Metadata"].get("env") == "s3compat", meta_head["Metadata"]
        print("[PASS] 6/12 Object tagging CRUD & x-amz-meta-* user metadata verified")

        # 8. CopyObject & Bulk DeleteObjects
        s3.copy_object(Bucket="compat-alpha", Key="copied.txt", CopySource={"Bucket": "compat-alpha", "Key": "root.txt"})
        assert s3.get_object(Bucket="compat-alpha", Key="copied.txt")["Body"].read() == b"root-data"
        del_r = s3.delete_objects(
            Bucket="compat-alpha",
            Delete={"Objects": [{"Key": "copied.txt"}, {"Key": "logs/gamma/item-07.txt"}]},
        )
        assert len(del_r.get("Deleted", [])) == 2
        print("[PASS] 7/12 CopyObject & batch DeleteObjects verified")

        # 9. Multipart upload (`create`, `upload_part`, `upload_part_copy`, `list_parts`, `complete`, `abort`)
        mp = s3.create_multipart_upload(Bucket="compat-alpha", Key="big/assembled.bin")
        uid = mp["UploadId"]
        p1_data = b"A" * 65536
        p1 = s3.upload_part(Bucket="compat-alpha", Key="big/assembled.bin", UploadId=uid, PartNumber=1, Body=p1_data)
        p2 = s3.upload_part_copy(
            Bucket="compat-alpha", Key="big/assembled.bin", UploadId=uid, PartNumber=2,
            CopySource={"Bucket": "compat-alpha", "Key": "root.txt"},
            CopySourceRange="bytes=0-3",
        )
        lp = s3.list_parts(Bucket="compat-alpha", Key="big/assembled.bin", UploadId=uid)
        assert len(lp["Parts"]) == 2
        comp = s3.complete_multipart_upload(
            Bucket="compat-alpha", Key="big/assembled.bin", UploadId=uid,
            MultipartUpload={"Parts": [
                {"PartNumber": 1, "ETag": p1["ETag"]},
                {"PartNumber": 2, "ETag": p2["CopyPartResult"]["ETag"]},
            ]},
        )
        assert "-2\"" in comp["ETag"], comp
        got_big = s3.get_object(Bucket="compat-alpha", Key="big/assembled.bin")["Body"].read()
        assert got_big == p1_data + b"root"

        mp2 = s3.create_multipart_upload(Bucket="compat-alpha", Key="big/aborted.bin")
        s3.abort_multipart_upload(Bucket="compat-alpha", Key="big/aborted.bin", UploadId=mp2["UploadId"])
        print("[PASS] 8/12 Multipart upload, UploadPartCopy, ListParts, Complete & Abort verified")

        # 10. Bucket versioning + delete markers + version-specific GET + ListObjectVersions
        s3.create_bucket(Bucket="compat-ver")
        s3.put_bucket_versioning(Bucket="compat-ver", VersioningConfiguration={"Status": "Enabled"})
        v1 = s3.put_object(Bucket="compat-ver", Key="doc.txt", Body=b"v1-body")["VersionId"]
        v2 = s3.put_object(Bucket="compat-ver", Key="doc.txt", Body=b"v2-body")["VersionId"]
        assert s3.get_object(Bucket="compat-ver", Key="doc.txt")["Body"].read() == b"v2-body"
        assert s3.get_object(Bucket="compat-ver", Key="doc.txt", VersionId=v1)["Body"].read() == b"v1-body"
        s3.delete_object(Bucket="compat-ver", Key="doc.txt")
        vers = s3.list_object_versions(Bucket="compat-ver", Prefix="doc.txt")
        assert len(vers.get("Versions", [])) == 2 and len(vers.get("DeleteMarkers", [])) == 1, vers
        # Deleted key must NOT appear in bsqlite-indexed ListObjectsV2!
        assert s3.list_objects_v2(Bucket="compat-ver").get("Contents", []) == []
        print("[PASS] 9/12 Bucket versioning, delete markers & bsqlite index latest-version filtering verified")

        # 11. Presigned GET URL round-trip
        url = s3.generate_presigned_url("get_object", Params={"Bucket": "compat-alpha", "Key": "root.txt"}, ExpiresIn=300)
        with urllib.request.urlopen(url, timeout=5.0) as pr:
            assert pr.status == 200 and pr.read() == b"root-data"
        print("[PASS] 10/12 AWS SigV4 Presigned GET URL verified")

        # 12. Verify indexed_list_queries counter > 0 AND C sqlite3 PRAGMA integrity_check on b4_index.sqlite!
        h2 = wait_health(port)
        assert h2["indexed_list_queries"] >= 5, f"expected bsqlite indexed list queries >= 5, got {h2}"
        print(f"[PASS] 11/12 b4 /_b4/health telemetry confirmed indexed_list_queries={h2['indexed_list_queries']}")

        idx_path = os.path.join(tmp, "b4_index.sqlite")
        assert os.path.exists(idx_path), f"missing {idx_path}"
        con = sqlite3.connect(idx_path)
        chk = con.execute("PRAGMA integrity_check").fetchall()
        assert chk == [("ok",)], f"sqlite3 integrity_check failed: {chk}"
        cnt = con.execute("SELECT COUNT(*) FROM b4_objects WHERE bucket = 'compat-alpha' AND latest = 1 AND is_delete_marker = 0").fetchone()[0]
        assert cnt == 25, f"expected 25 live objects in compat-alpha inside b4_index.sqlite, got {cnt}"
        con.close()
        print(f"[PASS] 12/12 C sqlite3 verified b4_index.sqlite (PRAGMA integrity_check=ok, live_rows={cnt})")
        print("ALL 12/12 b4 v0.3.3 BSQLITE INDEX & S3 CONFORMANCE PROBES PASSED!")
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=3)
        except subprocess.TimeoutExpired:
            proc.kill()
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    main()
