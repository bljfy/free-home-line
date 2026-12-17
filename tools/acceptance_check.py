#!/usr/bin/env python3
"""Non-mutating acceptance checks for a deployed free-home-line relay.

For every configured line this starts a temporary sing-box client, runs
three generate_204 requests, records the egress IP and ip-api class, and
optionally measures a 25 MB download. It never changes URnetwork state.
"""
import argparse
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))
import generate_subscription as gen


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def curl(args, timeout=30):
    started = time.time()
    p = subprocess.run(["curl", "-sS", "--noproxy", "", "-m", str(timeout)] + args,
                       capture_output=True, text=True, timeout=timeout + 10)
    return p, round((time.time() - started) * 1000)


def wait_port(port, proc, timeout=10):
    deadline = time.time() + timeout
    while time.time() < deadline:
        if proc.poll() is not None:
            return False
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=0.5):
                return True
        except OSError:
            time.sleep(0.2)
    return False


def ip_api(ip):
    try:
        req = urllib.request.Request(
            f"http://ip-api.com/json/{ip}?fields=status,countryCode,regionName,city,isp,org,as,proxy,hosting,mobile,query",
            headers={"User-Agent": "free-home-line-acceptance/1.0"})
        with urllib.request.urlopen(req, timeout=15) as r:
            return json.loads(r.read().decode())
    except Exception as e:
        return {"error": str(e)}


def check_line(cfg, line, singbox, speed=False):
    port = free_port()
    outbound = {
        "type": "vless", "tag": "proxy", "server": cfg["relay_host"],
        "server_port": int(cfg.get("relay_port", 443)), "uuid": line["uuid"],
        "transport": {"type": "ws", "path": line["path"],
                      "headers": {"Host": cfg["relay_host"]}},
    }
    if cfg.get("relay_tls", True):
        outbound["tls"] = {"enabled": True, "server_name": cfg["relay_host"]}
    client = {
        "log": {"level": "warn"},
        "inbounds": [{"type": "mixed", "tag": "in", "listen": "127.0.0.1", "listen_port": port}],
        "outbounds": [outbound, {"type": "direct", "tag": "direct"}],
        "route": {"final": "proxy"},
    }
    result = {"id": line["id"], "name": line["name"], "tier": line["tier"]}
    with tempfile.TemporaryDirectory() as tmp:
        cfg_path = os.path.join(tmp, "client.json")
        with open(cfg_path, "w", encoding="utf-8") as f:
            json.dump(client, f)
        os.chmod(cfg_path, 0o600)
        check = subprocess.run([singbox, "check", "-c", cfg_path], capture_output=True, text=True)
        result["singbox_check"] = check.returncode == 0
        if check.returncode != 0:
            result["error"] = check.stderr.strip()[-500:]
            return result
        with open(os.path.join(tmp, "sing-box.log"), "wb") as logf:
            proc = subprocess.Popen([singbox, "run", "-c", cfg_path], stdout=logf, stderr=logf)
            try:
                if not wait_port(port, proc):
                    result["error"] = "sing-box client did not listen"
                    return result
                proxy = f"http://127.0.0.1:{port}"
                latencies = []
                for _ in range(3):
                    p, ms = curl(["-x", proxy, "-o", "/dev/null", "-w", "%{http_code}",
                                  "https://www.gstatic.com/generate_204"], timeout=30)
                    latencies.append({"ms": ms, "http_code": p.stdout.strip(), "ok": p.returncode == 0 and p.stdout.strip() == "204"})
                result["generate_204"] = latencies
                p, _ = curl(["-x", proxy, "https://api.ipify.org?format=json"], timeout=30)
                try:
                    result["exit_ip"] = json.loads(p.stdout)["ip"]
                except Exception:
                    result["exit_ip"] = None
                    result["egress_error"] = (p.stderr or p.stdout).strip()[-300:]
                if result.get("exit_ip"):
                    result["ip_api"] = ip_api(result["exit_ip"])
                if speed:
                    p, _ = curl(["-x", proxy, "-o", "/dev/null", "-w", "%{speed_download}",
                                 "https://speed.cloudflare.com/__down?bytes=25000000"], timeout=180)
                    try:
                        result["download_mbps_25mb"] = round(float(p.stdout) * 8 / 1e6, 2)
                    except Exception:
                        result["download_mbps_25mb"] = None
                result["ok"] = bool(
                    result.get("exit_ip") and all(x["ok"] for x in latencies)
                    and not (result.get("ip_api") or {}).get("hosting")
                    and not (result.get("ip_api") or {}).get("proxy"))
                return result
            finally:
                proc.terminate()
                try:
                    proc.wait(timeout=5)
                except Exception:
                    proc.kill()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--config", default="deploy/private/deployment.json")
    parser.add_argument("--singbox", default=os.environ.get("SINGBOX_BIN", os.path.join(ROOT, "bin", "sing-box")))
    parser.add_argument("--speed", action="store_true", help="run the 25 MB download test")
    parser.add_argument("--out", default="deploy/private/out/acceptance.json")
    args = parser.parse_args()
    cfg = gen.load_config(args.config)
    scheme = "https" if cfg.get("relay_tls", True) else "http"
    root_url = f"{scheme}://{cfg['relay_host']}:{cfg.get('relay_port', 443)}/"
    p, ms = curl([root_url], timeout=90)
    report = {"relay_host": cfg["relay_host"], "root_http_ok": p.returncode == 0,
              "root_ms": ms, "lines": []}
    for line in cfg["lines"]:
        report["lines"].append(check_line(cfg, line, args.singbox, speed=args.speed))
    report["ok"] = bool(report["root_http_ok"] and report["lines"] and all(x.get("ok") for x in report["lines"]))
    os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
    with open(args.out, "w", encoding="utf-8") as f:
        json.dump(report, f, indent=2, ensure_ascii=False)
    os.chmod(args.out, 0o600)
    print(json.dumps(report, indent=2, ensure_ascii=False))
    raise SystemExit(0 if report["ok"] else 1)


if __name__ == "__main__":
    main()
