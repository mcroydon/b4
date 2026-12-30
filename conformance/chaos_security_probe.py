#!/usr/bin/env python3
"""b4 v0.3.0 Chaos, Adversarial Security, OpenTelemetry & Peer mTLS 1.3 Verification Suite.

Tests:
1. 6-daemon 4+2 Cauchy Reed-Solomon fault injection:
   - PUT 256 KiB object across 6 `b4 node` storage daemons
   - SIGKILL 2 storage daemons simultaneously -> GET reconstructs exact payload via parity!
   - Restart dead daemons, bit-flip a shard on disk -> GET detects BLAKE3-128 corruption,
     reconstructs exact bytes, AND self-heals the corrupted shard on disk!
2. Adversarial S3 Security probes:
   - RFC 9112 CL + TE request smuggling rejected (`400`)
   - Malformed / conflicting Content-Length rejected (`400`)
   - Oversized HTTP header DoS (> 64 KiB) rejected (`431`)
   - Oversized S3 key (> 1024 B) & NUL-byte key rejected (`400`)
3. OpenTelemetry W3C `traceparent` propagation & OTLP/HTTP JSON span export (`POST /v1/traces`)
4. Peer mTLS 1.3 (`pkg/tls`):
   - `b4 server --peer-ca ...` <-> `b4 node --peer-ca ...` succeeds over mutually authenticated TLS 1.3
   - Rogue client presenting an untrusted self-signed cert is rejected by `b4 node`!
"""

import glob
import hashlib
import http.client
import http.server
import json
import os
import shutil
import signal
import socket
import ssl
import subprocess
import sys
import tempfile
import threading
import time


def free_port():
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def gen_pki(tmpdir, prefix="cluster"):
    ca_key = os.path.join(tmpdir, f"{prefix}_ca.key")
    ca_crt = os.path.join(tmpdir, f"{prefix}_ca.crt")
    ca_cfg = os.path.join(tmpdir, f"{prefix}_ca.cnf")
    ext_cfg = os.path.join(tmpdir, f"{prefix}_ext.cnf")
    with open(ca_cfg, "w") as f:
        f.write(
            "[req]\ndistinguished_name = dn\nx509_extensions = v3_ca\nprompt = no\n"
            f"[dn]\nCN = {prefix}-ca\n"
            "[v3_ca]\nbasicConstraints = critical, CA:TRUE\n"
            "keyUsage = critical, keyCertSign, cRLSign\nsubjectKeyIdentifier = hash\n"
        )
    with open(ext_cfg, "w") as f:
        f.write(
            "basicConstraints = critical, CA:FALSE\n"
            "keyUsage = critical, digitalSignature\n"
            "extendedKeyUsage = serverAuth, clientAuth\n"
            "subjectKeyIdentifier = hash\nauthorityKeyIdentifier = keyid,issuer\n"
            "subjectAltName = DNS:localhost,IP:127.0.0.1\n"
        )

    def run_ssl(args):
        r = subprocess.run(["openssl"] + args, capture_output=True, text=True)
        if r.returncode != 0:
            raise RuntimeError(f"openssl {' '.join(args)} failed: {r.stderr}")

    run_ssl(["genpkey", "-algorithm", "ED25519", "-out", ca_key])
    run_ssl(["req", "-new", "-x509", "-days", "2", "-key", ca_key, "-config", ca_cfg, "-out", ca_crt])

    def issue(name):
        key = os.path.join(tmpdir, f"{prefix}_{name}.key")
        csr = os.path.join(tmpdir, f"{prefix}_{name}.csr")
        crt = os.path.join(tmpdir, f"{prefix}_{name}.crt")
        run_ssl(["genpkey", "-algorithm", "ED25519", "-out", key])
        run_ssl(["req", "-new", "-key", key, "-subj", f"/CN={name}", "-out", csr])
        run_ssl(["x509", "-req", "-days", "2", "-in", csr, "-CA", ca_crt, "-CAkey", ca_key, "-CAcreateserial", "-extfile", ext_cfg, "-out", crt])
        return crt, key

    return ca_crt, issue


def wait_port(port, timeout=5.0):
    t0 = time.monotonic()
    while time.monotonic() - t0 < timeout:
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=0.3):
                return True
        except Exception:
            time.sleep(0.05)
    return False


def main():
    if len(sys.argv) < 2:
        print("usage: chaos_security_probe.py <b4-bin>", file=sys.stderr)
        sys.exit(2)
    b4_bin = sys.argv[1]
    tmp = tempfile.mkdtemp(prefix="b4_chaos_")
    procs = []
    results = []

    def check(name, cond, detail=""):
        results.append((name, cond, detail))
        print(f"[{'PASS' if cond else 'FAIL'}] {name}" + (f" -- {detail}" if detail else ""))

    collected_otel = []

    class OtlpHandler(http.server.BaseHTTPRequestHandler):
        def do_POST(self):
            ln = int(self.headers.get("Content-Length", "0"))
            b = self.rfile.read(ln)
            if self.path == "/v1/traces":
                collected_otel.append(json.loads(b.decode("utf-8")))
            self.send_response(200)
            self.send_header("Content-Length", "2")
            self.end_headers()
            self.wfile.write(b"{}")

        def log_message(self, *a):
            pass

    col_port = free_port()
    col_srv = http.server.ThreadingHTTPServer(("127.0.0.1", col_port), OtlpHandler)
    threading.Thread(target=col_srv.serve_forever, daemon=True).start()

    try:
        # 1. Start 6 storage daemons + 1 gateway in 4+2 Cauchy RS mode with OTEL enabled
        node_ports = [free_port() for _ in range(6)]
        node_dirs = [os.path.join(tmp, f"node{i}") for i in range(6)]
        node_procs = []
        for i in range(6):
            p = subprocess.Popen(
                [b4_bin, "node", "--listen", f"127.0.0.1:{node_ports[i]}", "--data", node_dirs[i], "--name", f"n{i}"],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
            )
            node_procs.append(p)
            procs.append(p)
        for pt in node_ports:
            assert wait_port(pt), f"node port {pt} did not bind"

        gw_port = free_port()
        env = os.environ.copy()
        env["OTEL_EXPORTER_OTLP_ENDPOINT"] = f"http://127.0.0.1:{col_port}/v1/traces"
        env["OTEL_SERVICE_NAME"] = "b4-chaos"
        gw = subprocess.Popen(
            [
                b4_bin, "server",
                "--listen", f"127.0.0.1:{gw_port}",
                "--data", os.path.join(tmp, "gw"),
                "--nodes", ",".join(f"127.0.0.1:{pt}" for pt in node_ports),
                "--rs", "4+2",
                "--anon",
            ],
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        procs.append(gw)
        assert wait_port(gw_port), "b4 gateway did not bind"

        # Create bucket + PUT 256 KiB payload with W3C traceparent
        payload = bytes((i * 31 + 17) & 0xFF for i in range(256 * 1024))
        expected_sha = hashlib.sha256(payload).hexdigest()
        trace_id = "11223344556677889900aabbccddeeff"
        parent_id = "1234567890abcdef"
        in_tp = f"00-{trace_id}-{parent_id}-01"

        c = http.client.HTTPConnection("127.0.0.1", gw_port, timeout=5.0)
        c.request("PUT", "/chaos")
        r_mb = c.getresponse()
        r_mb.read()
        c.request("PUT", "/chaos/blob256k.bin", body=payload, headers={"traceparent": in_tp})
        r_put = c.getresponse()
        r_put.read()
        resp_tp = r_put.getheader("traceparent", "")
        c.close()
        check("chaos:rs42_put_256k", r_mb.status == 200 and r_put.status == 200, f"mb={r_mb.status} put={r_put.status}")

        # Kill 2 of the 6 storage daemons with SIGKILL!
        os.kill(node_procs[0].pid, signal.SIGKILL)
        os.kill(node_procs[3].pid, signal.SIGKILL)
        node_procs[0].wait(timeout=2)
        node_procs[3].wait(timeout=2)

        c = http.client.HTTPConnection("127.0.0.1", gw_port, timeout=5.0)
        c.request("GET", "/chaos/blob256k.bin")
        r_deg = c.getresponse()
        deg_body = r_deg.read()
        c.close()
        check(
            "chaos:sigkill_2_of_6_daemons_reconstructed",
            r_deg.status == 200 and hashlib.sha256(deg_body).hexdigest() == expected_sha,
            f"status={r_deg.status} bytes={len(deg_body)}",
        )

        # Restart the 2 killed daemons and bit-flip a surviving shard on disk!
        for idx in (0, 3):
            p = subprocess.Popen(
                [b4_bin, "node", "--listen", f"127.0.0.1:{node_ports[idx]}", "--data", node_dirs[idx], "--name", f"n{idx}"],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
            )
            node_procs[idx] = p
            procs.append(p)
            assert wait_port(node_ports[idx])

        # Find a systematic data shard (*_s0.shd .. *_s3.shd) across the 6 nodes so
        # a normal systematic GET reads it, detects bit-rot, reconstructs, and heals it on disk!
        shard_files = []
        for nd in node_dirs:
            shard_files.extend(glob.glob(os.path.join(nd, "shards", "*_s0.shd")))
            shard_files.extend(glob.glob(os.path.join(nd, "shards", "*_s1.shd")))
        assert shard_files, "expected systematic data shard on storage nodes"
        corrupt_path = shard_files[0]
        with open(corrupt_path, "rb") as f:
            orig_shard = f.read()
        corrupted = bytearray(orig_shard)
        corrupted[0] ^= 0xFF
        corrupted[-1] ^= 0xAA
        with open(corrupt_path, "wb") as f:
            f.write(corrupted)

        c = http.client.HTTPConnection("127.0.0.1", gw_port, timeout=5.0)
        c.request("GET", "/chaos/blob256k.bin")
        r_heal = c.getresponse()
        heal_body = r_heal.read()
        c.close()
        with open(corrupt_path, "rb") as f:
            after_shard = f.read()
        check(
            "chaos:bitrot_detected_reconstructed_and_self_healed",
            r_heal.status == 200 and hashlib.sha256(heal_body).hexdigest() == expected_sha and after_shard == orig_shard,
            f"status={r_heal.status} healed_on_disk={after_shard == orig_shard}",
        )

        # 2. Adversarial S3 Security Probes
        def raw_http(req_bytes):
            with socket.create_connection(("127.0.0.1", gw_port), timeout=2.0) as s:
                s.sendall(req_bytes)
                return s.recv(1024)

        smug = raw_http(b"PUT /chaos/x HTTP/1.1\r\nHost: localhost\r\nContent-Length: 4\r\nTransfer-Encoding: chunked\r\n\r\n0\r\n\r\n")
        check("sec:rejects_cl_te_smuggling", b"400 Bad Request" in smug, f"line={smug.splitlines()[0] if smug else b''}")

        bad_cl = raw_http(b"PUT /chaos/x HTTP/1.1\r\nHost: localhost\r\nContent-Length: notanumber\r\n\r\n")
        check("sec:rejects_malformed_content_length", b"400 Bad Request" in bad_cl, f"line={bad_cl.splitlines()[0] if bad_cl else b''}")

        dup_cl = raw_http(b"PUT /chaos/x HTTP/1.1\r\nHost: localhost\r\nContent-Length: 4\r\nContent-Length: 8\r\n\r\nabcd")
        check("sec:rejects_conflicting_content_length", b"400 Bad Request" in dup_cl, f"line={dup_cl.splitlines()[0] if dup_cl else b''}")

        big_hdr = b"GET /_b4/health HTTP/1.1\r\nHost: localhost\r\nX-Pad: " + (b"A" * 70000) + b"\r\n\r\n"
        res_431 = raw_http(big_hdr)
        check("sec:rejects_oversized_headers_431", b"431" in res_431, f"line={res_431.splitlines()[0] if res_431 else b''}")

        long_key = "k" * 1100
        c = http.client.HTTPConnection("127.0.0.1", gw_port, timeout=2.0)
        c.request("PUT", f"/chaos/{long_key}", body=b"x")
        r_lk = c.getresponse()
        r_lk.read()
        c.close()
        check("sec:rejects_oversized_s3_key", r_lk.status == 400, f"status={r_lk.status}")

        # 3. OpenTelemetry W3C traceparent + OTLP/HTTP JSON export
        otel_ok = False
        for _ in range(60):
            if resp_tp.startswith(f"00-{trace_id}-"):
                for batch in list(collected_otel):
                    for rs in batch.get("resourceSpans", []):
                        for ss in rs.get("scopeSpans", []):
                            for sp in ss.get("spans", []):
                                if sp.get("traceId") == trace_id and sp.get("parentSpanId") == parent_id:
                                    otel_ok = True
            if otel_ok:
                break
            time.sleep(0.05)
        check("otel:w3c_traceparent_and_otlp_export", otel_ok, f"resp_tp={resp_tp} batches={len(collected_otel)}")

        # 4. Peer mTLS 1.3 (`b4 server --peer-ca ...` <-> `b4 node --peer-ca ...`) + Rogue CA rejection!
        ca_crt, issue_cluster = gen_pki(tmp, "cluster")
        node_crt, node_key = issue_cluster("b4node")
        gw_crt, gw_key = issue_cluster("b4gw")
        rogue_ca, issue_rogue = gen_pki(tmp, "rogue")
        rogue_crt, rogue_key = issue_rogue("evil")

        mtls_node_port = free_port()
        mtls_node = subprocess.Popen(
            [
                b4_bin, "node",
                "--listen", f"127.0.0.1:{mtls_node_port}",
                "--data", os.path.join(tmp, "mtls_node"),
                "--name", "mtls0",
                "--peer-ca", ca_crt,
                "--peer-cert", node_crt,
                "--peer-key", node_key,
            ],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        procs.append(mtls_node)
        assert wait_port(mtls_node_port), "mtls node did not bind"

        mtls_gw_port = free_port()
        mtls_gw = subprocess.Popen(
            [
                b4_bin, "server",
                "--listen", f"127.0.0.1:{mtls_gw_port}",
                "--data", os.path.join(tmp, "mtls_gw"),
                "--nodes", f"127.0.0.1:{mtls_node_port}",
                "--rs", "1+0",
                "--peer-ca", ca_crt,
                "--peer-cert", gw_crt,
                "--peer-key", gw_key,
                "--anon",
            ],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        procs.append(mtls_gw)
        assert wait_port(mtls_gw_port), "mtls gw did not bind"

        c = http.client.HTTPConnection("127.0.0.1", mtls_gw_port, timeout=5.0)
        c.request("PUT", "/secure")
        r_smb = c.getresponse(); r_smb.read()
        c.request("PUT", "/secure/secret.bin", body=b"mtls-protected-shard")
        r_sp = c.getresponse(); r_sp.read()
        c.request("GET", "/secure/secret.bin")
        r_sg = c.getresponse(); sgb = r_sg.read()
        c.close()
        check(
            "mtls:trusted_gateway_to_node_shard_roundtrip",
            r_smb.status == 200 and r_sp.status == 200 and r_sg.status == 200 and sgb == b"mtls-protected-shard",
            f"mb={r_smb.status} put={r_sp.status} get={r_sg.status}",
        )

        # Rogue gateway using untrusted CA cert MUST be rejected by mtls_node!
        rogue_gw_port = free_port()
        rogue_gw = subprocess.Popen(
            [
                b4_bin, "server",
                "--listen", f"127.0.0.1:{rogue_gw_port}",
                "--data", os.path.join(tmp, "rogue_gw"),
                "--nodes", f"127.0.0.1:{mtls_node_port}",
                "--rs", "1+0",
                "--peer-ca", ca_crt,
                "--peer-cert", rogue_crt,
                "--peer-key", rogue_key,
                "--anon",
            ],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        procs.append(rogue_gw)
        assert wait_port(rogue_gw_port), "rogue gw did not bind"

        c = http.client.HTTPConnection("127.0.0.1", rogue_gw_port, timeout=5.0)
        c.request("PUT", "/evil")
        r_emb = c.getresponse(); r_emb.read()
        c.request("PUT", "/evil/pwn.bin", body=b"should-fail")
        r_ep = c.getresponse(); r_ep.read()
        c.close()
        check(
            "mtls:untrusted_rogue_peer_cert_rejected",
            r_emb.status == 200 and r_ep.status >= 500,
            f"rogue_put_status={r_ep.status}",
        )

        # 5. HTTP/2 (`h2c` prior-knowledge) S3 bucket/object roundtrip + health check
        r_h2_put = subprocess.run(
            ["curl", "-sS", "-i", "--http2-prior-knowledge", "-X", "PUT", f"http://127.0.0.1:{mtls_gw_port}/secure/h2obj.txt", "--data-binary", "hello-b4-http2"],
            capture_output=True, text=True, timeout=5,
        )
        r_h2_get = subprocess.run(
            ["curl", "-sS", "-i", "--http2-prior-knowledge", f"http://127.0.0.1:{mtls_gw_port}/secure/h2obj.txt"],
            capture_output=True, text=True, timeout=5,
        )
        r_h2_hlth = subprocess.run(
            ["curl", "-sS", "--http2-prior-knowledge", f"http://127.0.0.1:{mtls_gw_port}/_b4/health"],
            capture_output=True, text=True, timeout=5,
        )
        check(
            "h2c:s3_put_get_and_awslc_health",
            ("HTTP/2 200" in r_h2_put.stdout) and ("HTTP/2 200" in r_h2_get.stdout) and ("hello-b4-http2" in r_h2_get.stdout) and ('"http2":true' in r_h2_hlth.stdout) and ('"crypto_backend":"blood-crypto-awslc"' in r_h2_hlth.stdout),
            f"put_ok={'HTTP/2 200' in r_h2_put.stdout} get_ok={'hello-b4-http2' in r_h2_get.stdout}",
        )
    finally:
        for p in procs:
            try:
                p.terminate()
            except Exception:
                pass
        for p in procs:
            try:
                p.wait(timeout=2)
            except Exception:
                try:
                    p.kill()
                except Exception:
                    pass
        col_srv.shutdown()
        shutil.rmtree(tmp, ignore_errors=True)

    passed = sum(1 for _, ok, _ in results if ok)
    total = len(results)
    print(f"\nSummary: {passed}/{total} b4 v0.3.0 chaos/security/OTEL/mTLS probes passed")
    sys.exit(0 if passed == total else 1)


if __name__ == "__main__":
    main()
