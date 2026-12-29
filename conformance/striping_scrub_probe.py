#!/usr/bin/env python3
"""v0.3.1 Conformance & Chaos Probe for b4:
1. Multi-stripe 4+2 RS striping (64 KiB stripes -> 5 stripes / 30 shards) surviving 2 simultaneous SIGKILLs.
2. Default 4 MiB RS striping (5 MiB object -> 2 stripes) end-to-end PUT/GET integrity.
3. Background Continuous Bit-Rot Scrubber proactively detecting & healing COLD parity-shard bit-rot
   (*_s4.shd / *_s5.shd) on disk with ZERO client GETs, plus manual POST /_b4/scrub endpoint.
"""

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


def free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def http_req(url: str, method: str = "GET", data: bytes = b""):
    req = urllib.request.Request(url, data=data if method in ("PUT", "POST") else None, method=method)
    with urllib.request.urlopen(req, timeout=10) as resp:
        return resp.status, resp.read()


def wait_health(port: int, path: str = "/_b4/health", timeout: float = 10.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            code, _ = http_req(f"http://127.0.0.1:{port}{path}")
            if code == 200:
                return
        except Exception:
            time.sleep(0.05)
    raise RuntimeError(f"Service on port {port} did not become healthy at {path}")


def main():
    b4_bin = sys.argv[1] if len(sys.argv) > 1 else "./target/b4"
    if not os.path.exists(b4_bin):
        raise SystemExit(f"b4 binary not found: {b4_bin}")

    tmp = tempfile.mkdtemp(prefix="b4_stripe_scrub_")
    procs = []

    def spawn(cmd):
        p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        procs.append(p)
        return p

    try:
        # 1. Start 6 `b4 node` storage daemons
        node_ports = [free_port() for _ in range(6)]
        node_dirs = [os.path.join(tmp, f"node{i}") for i in range(6)]
        node_procs = []
        for i in range(6):
            p = spawn([
                b4_bin, "node",
                "--listen", f"127.0.0.1:{node_ports[i]}",
                "--data", node_dirs[i],
                "--name", f"n{i}",
            ])
            node_procs.append(p)
        for p in node_ports:
            wait_health(p, "/health")

        nodes_csv = ",".join(f"127.0.0.1:{p}" for p in node_ports)

        # 2. Start `b4 server` with 64 KiB stripes and 1s background scrubber
        srv_port = free_port()
        srv_dir = os.path.join(tmp, "srv_64k")
        spawn([
            b4_bin, "server",
            "--listen", f"127.0.0.1:{srv_port}",
            "--data", srv_dir,
            "--nodes", nodes_csv,
            "--rs", "4+2",
            "--stripe-bytes", "65536",
            "--scrub-interval-s", "1",
            "--anon",
        ])
        wait_health(srv_port)

        base = f"http://127.0.0.1:{srv_port}"
        code, _ = http_req(f"{base}/striped", method="PUT")
        assert code == 200, f"create bucket failed: {code}"

        # Probe 1: 300,017-byte object -> 5 stripes x 6 shards = 30 shards across 6 nodes
        payload = bytes((i * 131 + 17) & 0xFF for i in range(300_017))
        expected_sha = hashlib.sha256(payload).hexdigest()
        code, _ = http_req(f"{base}/striped/multi.bin", method="PUT", data=payload)
        assert code == 200, f"multi-stripe PUT failed: {code}"

        all_shards = []
        for nd in node_dirs:
            all_shards.extend(glob.glob(os.path.join(nd, "shards", "*.shd")))
        assert len(all_shards) == 30, f"expected 30 shards (5 stripes x 6), got {len(all_shards)}"
        assert any("_c0_s0.shd" in s for s in all_shards), "missing stripe 0 shard"
        assert any("_c4_s5.shd" in s for s in all_shards), "missing stripe 4 parity shard"
        print("[PASS] 1/4 Multi-stripe 4+2 RS layout verified (300,017 B -> 5 stripes / 30 shards)")

        # Probe 2: Kill 2 storage daemons simultaneously -> GET still returns exact 300,017 bytes!
        node_procs[0].kill()
        node_procs[1].kill()
        node_procs[0].wait(timeout=5)
        node_procs[1].wait(timeout=5)

        code, got = http_req(f"{base}/striped/multi.bin")
        assert code == 200, f"degraded GET failed: {code}"
        assert hashlib.sha256(got).hexdigest() == expected_sha, "degraded multi-stripe SHA mismatch!"
        print("[PASS] 2/4 Multi-stripe 4+2 RS survived 2 simultaneous SIGKILLs (byte-identical GET)")

        # Restart the 2 killed daemons so all 6 are live for the cold parity scrub test
        for idx in (0, 1):
            node_procs[idx] = spawn([
                b4_bin, "node",
                "--listen", f"127.0.0.1:{node_ports[idx]}",
                "--data", node_dirs[idx],
                "--name", f"n{idx}",
            ])
            wait_health(node_ports[idx], "/health")

        # Probe 3: Cold parity-shard bit-rot healed by background scrubber with ZERO client GETs!
        parity_shards = sorted(s for s in all_shards if s.endswith("_s4.shd") or s.endswith("_s5.shd"))
        assert parity_shards, "no parity shards found"
        target_parity = parity_shards[0]
        with open(target_parity, "rb") as f:
            orig_parity = f.read()
        assert len(orig_parity) > 16

        corrupted = bytearray(orig_parity)
        corrupted[0] ^= 0xFF
        corrupted[len(corrupted) // 2] ^= 0xA5
        with open(target_parity, "wb") as f:
            f.write(corrupted)

        # Wait for the background scrubber (1s interval) to heal the cold parity shard without ANY client GET!
        healed = False
        stats_json = {}
        deadline = time.time() + 10.0
        while time.time() < deadline:
            time.sleep(0.25)
            _, st_raw = http_req(f"{base}/_b4/stats")
            stats_json = json.loads(st_raw.decode())
            with open(target_parity, "rb") as f:
                now_bytes = f.read()
            if now_bytes == orig_parity and stats_json.get("scrub_repairs_total", 0) >= 1:
                healed = True
                break
        assert healed, f"cold parity shard not healed by background scrubber! stats={stats_json}"

        # Also exercise manual POST /_b4/scrub
        code, scrub_raw = http_req(f"{base}/_b4/scrub", method="POST")
        assert code == 200
        scrub_rep = json.loads(scrub_raw.decode())
        assert scrub_rep["ok"] is True
        assert scrub_rep["objects_scrubbed"] >= 1
        assert scrub_rep["shards_checked"] >= 30
        assert scrub_rep["corrupt_shards"] == 0, f"expected 0 corrupt after heal, got {scrub_rep}"
        print(f"[PASS] 3/4 Background scrubber healed cold parity bit-rot with ZERO GETs (repairs={stats_json['scrub_repairs_total']}, checked={stats_json['scrub_shards_checked']})")

        # Probe 4: Default 4 MiB striping with a 5 MiB (5,242,880 B) object
        srv4m_port = free_port()
        srv4m_dir = os.path.join(tmp, "srv_4m")
        spawn([
            b4_bin, "server",
            "--listen", f"127.0.0.1:{srv4m_port}",
            "--data", srv4m_dir,
            "--nodes", nodes_csv,
            "--rs", "4+2",
            "--scrub-interval-s", "0",
            "--anon",
        ])
        wait_health(srv4m_port)
        base4m = f"http://127.0.0.1:{srv4m_port}"
        code, st4m_raw = http_req(f"{base4m}/_b4/stats")
        assert code == 200
        st4m = json.loads(st4m_raw.decode())
        assert st4m["stripe_bytes"] == 4_194_304, f"expected default 4 MiB stripe, got {st4m}"

        code, _ = http_req(f"{base4m}/big", method="PUT")
        assert code == 200
        big_payload = (b"B4-4MIB-STRIPE-CHECK-" * 260_000)[:5_242_880]
        big_sha = hashlib.sha256(big_payload).hexdigest()
        code, _ = http_req(f"{base4m}/big/5mb.bin", method="PUT", data=big_payload)
        assert code == 200
        code, big_got = http_req(f"{base4m}/big/5mb.bin")
        assert code == 200
        assert len(big_got) == len(big_payload)
        assert hashlib.sha256(big_got).hexdigest() == big_sha
        print("[PASS] 4/4 Default 4 MiB multi-stripe RS verified (5 MiB PUT/GET SHA-256 identical)")

        print("ALL 4/4 b4 v0.3.1 STRIPING & SCRUBBER PROBES PASSED!")
    finally:
        for p in procs:
            try:
                p.kill()
                p.wait(timeout=3)
            except Exception:
                pass
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    main()
