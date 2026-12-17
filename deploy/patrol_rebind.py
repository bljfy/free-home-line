#!/usr/bin/env python3
"""Rebind one line to the current winner in its creds file.

Usage: patrol_rebind.py <label>   (ph1|jp1|us1|sg1)

Updates deploy/private/deployment.json for that line and regenerates the
subscription outputs in deploy/private/out. Used by deploy/patrol.sh after
ensure_live recreates an endpoint or health.py changes a winner.
"""
import json
import os
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEPLOYMENT = os.path.join(ROOT, "deploy", "private", "deployment.json")
OUT = os.path.join(ROOT, "deploy", "private", "out")

LINES = {
    "ph1": ("creds-ph.json", "菲律宾"),
    "jp1": ("creds-jp.json", "日本"),
    "us1": ("creds-us.json", "美国"),
    "sg1": ("creds-sg.json", "新加坡"),
}


def main():
    label = sys.argv[1] if len(sys.argv) > 1 else "ph1"
    if label not in LINES:
        sys.exit(f"unknown label {label}")
    creds_name, country_cn = LINES[label]
    creds = json.load(open(os.path.join(ROOT, "scripts", creds_name), encoding="utf-8"))
    w = creds.get("winner") or {}
    if not w.get("proxy_host") or not w.get("auth_token"):
        sys.exit(f"no winner with proxy_host/auth_token in {creds_name}")
    ip_api = w.get("ip_api") or {}
    ippure = w.get("ippure") or {}
    city = ip_api.get("city") or w.get("hostname") or label.upper()
    fraud = ippure.get("fraudScore", ippure.get("fraud_score"))
    tier = "treasure" if isinstance(fraud, (int, float)) and fraud <= 10 else "expanded"

    dep = json.load(open(DEPLOYMENT, encoding="utf-8"))
    for line in dep["lines"]:
        if line.get("id") == label:
            line["ur_host"] = f"{w['auth_token'].lower()}.{w['proxy_host']}"
            line["ur_port"] = int(w["https_proxy_port"])
            line["city"] = city
            line["tier"] = tier
            line["name"] = f"中转-{country_cn}家宽-" + city.replace(" ", "")
    json.dump(dep, open(DEPLOYMENT, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
    os.chmod(DEPLOYMENT, 0o600)

    subprocess.run(
        [sys.executable, os.path.join(ROOT, "tools", "generate_subscription.py"),
         "--config", DEPLOYMENT, "--out", OUT],
        check=True,
    )
    print(f"rebound {label} -> {w.get('exit_ip')} {city} tier={tier}")


if __name__ == "__main__":
    main()
