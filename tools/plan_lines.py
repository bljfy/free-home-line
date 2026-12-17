#!/usr/bin/env python3
"""Create the four-line skeleton: scripts/accounts.json + private deployment.json.

Lines: ph1 (Philippines), jp1 (Japan), us1 (United States), sg1 (Singapore).
Each line maps to its own URnetwork account creds file. Existing files are
merged, never clobbered: UUIDs, upstream hosts, tiers and relay settings
already present are preserved. No real credentials are written here; creds
files themselves are created by the operator from creds-template.json.
"""
import argparse
import json
import os
import sys
import uuid

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

LINES = [
    {"id": "ph1", "country": "PH", "cn": "菲律宾"},
    {"id": "jp1", "country": "JP", "cn": "日本"},
    {"id": "us1", "country": "US", "cn": "美国"},
    {"id": "sg1", "country": "SG", "cn": "新加坡"},
]
PLACEHOLDER_UR_HOST = "replace-with-ur-edge-host.example.com"
PLACEHOLDER_RELAY_HOST = "your-relay.example.com"


def write_private(path, payload):
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(payload, f, indent=2, ensure_ascii=False)
        f.write("\n")
    os.chmod(path, 0o600)


def load_json(path, default):
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    return default


def build_accounts(existing):
    by_label = {a.get("label"): a for a in existing if isinstance(a, dict)}
    accounts = []
    for line in LINES:
        cc = line["country"].lower()
        fresh = {
            "label": line["id"],
            "creds": f"creds-{cc}.json",
            "state": f"health-state-{line['id']}.json",
            "suffix": f"-{line['id']}",
            "country": line["country"],
        }
        old = by_label.get(line["id"]) or {}
        merged = {**fresh, **{k: v for k, v in old.items() if v}}
        merged["label"] = line["id"]
        merged["country"] = line["country"]
        accounts.append(merged)
    known = {a["label"] for a in accounts}
    for a in existing:
        if isinstance(a, dict) and a.get("label") not in known:
            accounts.append(a)
    return accounts


def build_deployment(existing):
    cfg = dict(existing) if isinstance(existing, dict) else {}
    cfg.setdefault("relay_host", PLACEHOLDER_RELAY_HOST)
    cfg.setdefault("relay_port", 443)
    cfg.setdefault("relay_tls", True)
    cfg.setdefault("fallback_proxies", [])
    old_lines = {l.get("id"): l for l in cfg.get("lines", []) if isinstance(l, dict)}
    lines = []
    for spec in LINES:
        fresh = {
            "id": spec["id"],
            "name": f"中转-{spec['cn']}家宽-待筛选",
            "uuid": str(uuid.uuid4()),
            "path": f"/ws-{spec['id']}",
            "ur_host": PLACEHOLDER_UR_HOST,
            "ur_port": 443,
            "tier": "qualified",
            "country": spec["country"],
        }
        old = old_lines.get(spec["id"]) or {}
        merged = {**fresh, **{k: v for k, v in old.items() if v not in (None, "")}}
        merged["id"] = spec["id"]
        merged["country"] = spec["country"]
        lines.append(merged)
    known = {l["id"] for l in lines}
    for l in cfg.get("lines", []):
        if isinstance(l, dict) and l.get("id") not in known:
            lines.append(l)
    cfg["lines"] = lines
    return cfg


def plan(root=ROOT):
    accounts_path = os.path.join(root, "scripts", "accounts.json")
    deployment_path = os.path.join(root, "deploy", "private", "deployment.json")
    accounts = build_accounts(load_json(accounts_path, []))
    deployment = build_deployment(load_json(deployment_path, {}))
    write_private(accounts_path, accounts)
    private_dir = os.path.dirname(deployment_path)
    os.makedirs(private_dir, exist_ok=True)
    os.chmod(private_dir, 0o700)
    write_private(deployment_path, deployment)
    return {"accounts": accounts_path, "deployment": deployment_path,
            "lines": [{"id": l["id"], "country": l["country"]} for l in deployment["lines"]]}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", default=ROOT, help="repository root")
    args = parser.parse_args()
    result = plan(args.root)
    print(json.dumps(result, indent=2, ensure_ascii=False))
    print("next: create each creds file from scripts/creds-template.json (chmod 600),")
    print("fill in that line's own URnetwork account, then screen per country, e.g.:")
    print("  FHL_COUNTRY=PH FHL_CREDS=scripts/creds-ph.json FHL_SUFFIX=-ph1 python3 scripts/screen.py enum")


if __name__ == "__main__":
    main()
