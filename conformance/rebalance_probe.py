#!/usr/bin/env python3
"""b4 v0.3.2 conformance probe:
1. Scale up a 6-node 4+2 RS cluster with 5 objects -> add 7th live storage node via POST /_b4/nodes/add
2. Refuses decommissioning if it would drop below k+m (6) nodes
3. SIGKILL node 0 (hard crash!) + POST /_b4/decommission?addr=<node0> -> reconstructs & migrates ALL shards onto nodes 1..6
4. Verifies all 5 objects read back byte-identical AND POST /_b4/scrub reports 0 corrupt shards across all 30 shards on nodes 1..6!
"""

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
import urllib.parse
import urllib.request


def free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def http_req(url: str, method: str = "GET", data: bytes | None = None):
    req = urllib.request.Request(url, data=data, method=method)
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()


def wait_port(port: int, timeout_s: float = 8.0):
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=0.3):
                return
        except Exception:
            time.sleep(0.05)
    raise RuntimeError(f"port {port} did not come up")


def main():
    b4_bin = sys.argv[1] if len(sys.argv) > 1 else "./target/b4"
    tmp = tempfile.mkdtemp(prefix="b4_rebal_")
    procs = []
    try:
        node_ports = [free_port() for _ in range(7)]
        node_procs = []
        for i in range(7):
            ndir = os.path.join(tmp, f"n{i}")
            os.makedirs(ndir, exist_ok=True)
            p = subprocess.Popen(
                [b4_bin, "node", "--listen", f"127.0.0.1:{node_ports[i]}", "--data", ndir, "--name", f"n{i}"],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            )
            node_procs.append(p)
            procs.append(p)
        for pt in node_ports:
            wait_port(pt)

        gw_port = free_port()
        gw_dir = os.path.join(tmp, "gw")
        os.makedirs(gw_dir, exist_ok=True)
        init_nodes = ",".join(f"127.0.0.1:{pt}" for pt in node_ports[:6])
        gw = subprocess.Popen(
            [
                b4_bin, "server",
                "--listen", f"127.0.0.1:{gw_port}",
                "--data", gw_dir,
                "--nodes", init_nodes,
                "--rs", "4+2",
                "--anon",
            ],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        procs.append(gw)
        wait_port(gw_port)
        base = f"http://127.0.0.1:{gw_port}"

        sc, _ = http_req(f"{base}/elastic", method="PUT")
        assert sc == 200, f"create bucket failed: {sc}"

        payloads = {}
        for i in range(5):
            data = (f"b4-rebalance-payload-{i}-" * 300).encode()
            payloads[f"obj-{i}.bin"] = data
            sc, _ = http_req(f"{base}/elastic/obj-{i}.bin", method="PUT", data=data)
            assert sc == 200, f"put obj-{i} failed: {sc}"

        # 1. Refuses decommission when only 6 nodes exist (k+m = 6)
        q0 = urllib.parse.urlencode({"addr": f"127.0.0.1:{node_ports[0]}"})
        sc, body = http_req(f"{base}/_b4/decommission?{q0}", method="POST")
        assert sc == 400 and b"cannot_decommission" in body, f"expected 400 min-node guard, got {sc} {body}"
        print("[PASS] 1/4 Decommission safety guard prevents dropping below k+m (6) nodes")

        # 2. Add 7th storage node dynamically
        q6 = urllib.parse.urlencode({"addr": f"127.0.0.1:{node_ports[6]}"})
        sc, body = http_req(f"{base}/_b4/nodes/add?{q6}", method="POST")
        assert sc == 200 and json.loads(body.decode())["storage_nodes"] == 7, f"add node failed: {sc} {body}"
        sc, body = http_req(f"{base}/_b4/nodes")
        assert sc == 200 and json.loads(body.decode())["count"] == 7
        print("[PASS] 2/4 Added 7th live storage node dynamically (count=7)")

        # 3. Hard-crash (SIGKILL) node 0, then decommission it -> reconstructs & migrates shards onto nodes 1..6!
        node_procs[0].kill()
        node_procs[0].wait(timeout=5)
        sc, body = http_req(f"{base}/_b4/decommission?{q0}", method="POST")
        assert sc == 200, f"decommission failed: {sc} {body}"
        rep = json.loads(body.decode())
        assert rep["ok"] is True and rep["storage_nodes"] == 6
        assert rep["objects_rebalanced"] == 5 and rep["shards_moved"] >= 5 and rep["shards_reconstructed"] >= 5, f"unexpected rebalance report: {rep}"
        print(f"[PASS] 3/4 Crashed node 0 decommissioned & re-replicated onto nodes 1..6 ({rep})")

        # 4. Verify all 5 objects read back byte-identical AND scrub sees 0 corrupt shards on nodes 1..6
        for k, expected in payloads.items():
            sc, got = http_req(f"{base}/elastic/{k}")
            assert sc == 200 and hashlib.sha256(got).hexdigest() == hashlib.sha256(expected).hexdigest(), f"mismatch on {k}"
        sc, sbody = http_req(f"{base}/_b4/scrub", method="POST")
        srep = json.loads(sbody.decode())
        assert sc == 200 and srep["objects_scrubbed"] == 5 and srep["shards_checked"] == 30 and srep["corrupt_shards"] == 0, f"scrub failed: {srep}"
        sc, stbody = http_req(f"{base}/_b4/stats")
        st = json.loads(stbody.decode())
        assert st["rebalance_runs_total"] >= 1 and st["rebalance_shards_moved"] >= 5
        print(f"[PASS] 4/4 All 5 objects verified byte-identical + 30/30 shards healthy on surviving ring (scrub={srep})")
        print("ALL 4/4 b4 v0.3.2 DECOMMISSION & REBALANCE PROBES PASSED!")
    finally:
        for p in procs:
            try:
                p.terminate()
                p.wait(timeout=3)
            except Exception:
                try:
                    p.kill()
                except Exception:
                    pass
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    main()
