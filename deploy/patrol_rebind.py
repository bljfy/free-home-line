#!/usr/bin/env python3
"""Rebind the ph1 line to the current winner in scripts/creds-ph.json.

Used by deploy/patrol.sh after health.py changes the winner: updates
deploy/private/deployment-ph.json and regenerates the subscription outputs.
"""
import json
import os
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CREDS = os.path.join(ROOT, "scripts", "creds-ph.json")
DEPLOYMENT = os.path.join(ROOT, "deploy", "private", "deployment-ph.json")
OUT = os.path.join(ROOT, "deploy", "private", "out-ph")


def main():
    creds = json.load(open(CREDS, encoding="utf-8"))
    w = creds.get("winner") or {}
    if not w.get("proxy_host") or not w.get("auth_token"):
        sys.exit("no winner with proxy_host/auth_token in creds-ph.json")
    ip_api = w.get("ip_api") or {}
    ippure = w.get("ippure") or {}
    city = ip_api.get("city") or w.get("hostname") or "PH"
    fraud = ippure.get("fraudScore", ippure.get("fraud_score"))
    tier = "treasure" if isinstance(fraud, (int, float)) and fraud <= 10 else "expanded"

    dep = json.load(open(DEPLOYMENT, encoding="utf-8"))
    for line in dep["lines"]:
        if line.get("id") == "ph1":
            line["ur_host"] = f"{w['auth_token'].lower()}.{w['proxy_host']}"
            line["ur_port"] = int(w["https_proxy_port"])
            line["city"] = city
            line["tier"] = tier
            line["name"] = "中转-菲律宾家宽-" + city.replace(" ", "")
    json.dump(dep, open(DEPLOYMENT, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
    os.chmod(DEPLOYMENT, 0o600)

    subprocess.run(
        [sys.executable, os.path.join(ROOT, "tools", "generate_subscription.py"),
         "--config", DEPLOYMENT, "--out", OUT],
        check=True,
    )
    print(f"rebound ph1 -> {w.get('exit_ip')} {city} tier={tier}")


if __name__ == "__main__":
    main()
