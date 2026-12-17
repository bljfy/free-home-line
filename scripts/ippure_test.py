# free-node-fleet — sanitized public copy.
# Local config required before running:
#   1. Copy creds-template.json to creds.json / creds2.json / ... (one per
#      URnetwork account, chmod 600) in THIS directory and fill in your own
#      API key (or wallet seed for wallet-registered accounts).
#   2. Outputs (configs, reports) are written to ./out next to this script.
#   3. Optional: set SINGBOX_BIN if sing-box is not on PATH.
# Never commit filled creds files. Missing creds -> clean exit message.
#!/usr/bin/env python3
"""IPPure verification through each screened proxy.

Uses IPPure's JSON endpoint through the candidate proxy and merges the
result back into screen-results.json so finalize can rank and gate on it.
"""
import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import screen

FILES = os.path.join(screen.HERE, "out")
OUT = os.path.join(screen.HERE, "ippure-results.json")
os.makedirs(FILES, exist_ok=True)


def save(out):
    with open(OUT, "w") as f:
        json.dump(out, f, indent=2, ensure_ascii=False)


def main():
    if not os.path.exists(screen.RESULTS):
        sys.exit("no screen results yet — run screen.py first")
    results = json.load(open(screen.RESULTS))
    passers = [r for r in results if r.get("round2_pass")]
    out = json.load(open(OUT)) if os.path.exists(OUT) else {}
    screen.cleanup_proxies()
    for rec in passers:
        pid, ip = rec["provider_client_id"], rec["exit_ip"]
        existing = out.get(ip, {})
        if existing.get("ippure", {}).get("ok"):
            rec["ippure"] = existing["ippure"]
            rec["round2_pass"] = screen.round2_ok(rec)
            screen.save_results(results)
            print(ip, "already done", flush=True)
            continue
        r = screen.create_proxy(pid)
        if r.get("error") or not r.get("client_id"):
            out[ip] = {"error": (r.get("error") or {}).get("message", "create failed")}
            save(out)
            print(ip, "create failed", flush=True)
            continue
        try:
            pcr = r["proxy_config_result"]
            got, reads = screen.egress_test3(
                pcr["proxy_host"], pcr["http_proxy_port"], pcr["auth_token"])
            ipd = screen.ippure_via(
                pcr["proxy_host"], pcr["http_proxy_port"], pcr["auth_token"])
            out[ip] = {"egress_confirmed": got, "egress_tests": reads, "ippure": ipd}
            rec["ippure"] = ipd
            rec["round2_pass"] = bool(got == ip and screen.round2_ok(rec))
            save(out)
            screen.save_results(results)
            print(ip, "egress:", got, "ippure:", ipd, "pass:", rec["round2_pass"], flush=True)
        finally:
            screen.remove_proxy(r["client_id"])
            time.sleep(13)
    print("ALL DONE")


if __name__ == "__main__":
    main()
