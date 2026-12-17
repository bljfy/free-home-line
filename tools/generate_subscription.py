#!/usr/bin/env python3
"""Generate relay config and client subscriptions from a private deployment file.

The deployment file contains credentials (UUIDs and upstream proxy hosts).
Keep it outside git, chmod 600, and never paste it into chat.
"""
import argparse
import base64
import json
import os
import re
import sys
import uuid
from urllib.parse import quote

try:
    import yaml
except ImportError:
    sys.exit("PyYAML is required: python3 -m pip install pyyaml")


ACCOUNT_DOMAINS = [
    "google.com", "googleapis.com", "gstatic.com", "github.com",
    "githubusercontent.com", "openai.com", "chatgpt.com", "x.com",
    "twitter.com", "paypal.com", "stripe.com",
]
HOME_TIERS = {"treasure", "qualified", "expanded", "low"}
ACCOUNT_TIERS = {"treasure", "qualified", "expanded"}


def load_config(path):
    with open(path, encoding="utf-8") as f:
        cfg = json.load(f)
    relay_host = cfg.get("relay_host", "")
    if not re.fullmatch(r"[A-Za-z0-9.-]+", relay_host or ""):
        raise ValueError("relay_host must be a hostname")
    lines = cfg.get("lines") or []
    if not lines:
        raise ValueError("at least one line is required")
    seen_ids, seen_paths = set(), set()
    for line in lines:
        line_id = line.get("id", "")
        if not re.fullmatch(r"[A-Za-z0-9_-]+", line_id or ""):
            raise ValueError(f"invalid line id: {line_id!r}")
        if line_id in seen_ids:
            raise ValueError(f"duplicate line id: {line_id}")
        seen_ids.add(line_id)
        try:
            uuid.UUID(str(line.get("uuid", "")))
        except Exception as e:
            raise ValueError(f"line {line_id} has an invalid uuid") from e
        path_value = line.get("path") or f"/ws-{line_id}"
        if not path_value.startswith("/") or " " in path_value:
            raise ValueError(f"line {line_id} has an invalid path")
        if path_value in seen_paths:
            raise ValueError(f"duplicate line path: {path_value}")
        seen_paths.add(path_value)
        line["path"] = path_value
        if not re.fullmatch(r"[A-Za-z0-9.-]+", line.get("ur_host", "") or ""):
            raise ValueError(f"line {line_id} has an invalid ur_host")
        port = int(line.get("ur_port", 443))
        if not 1 <= port <= 65535:
            raise ValueError(f"line {line_id} has an invalid ur_port")
        line["ur_port"] = port
        tier = line.get("tier", "qualified")
        if tier not in HOME_TIERS:
            raise ValueError(f"line {line_id} has an invalid tier: {tier}")
        line["tier"] = tier
        line.setdefault("name", f"中转-{line_id}-家宽")
    return cfg


def relay_config(cfg):
    return {"lines": {line["id"]: {
        "uuid": line["uuid"], "path": line["path"],
        "ur_host": line["ur_host"], "ur_port": line["ur_port"],
    } for line in cfg["lines"]}}


def vless_link(cfg, line):
    host = cfg["relay_host"]
    port = int(cfg.get("relay_port", 443))
    tls = bool(cfg.get("relay_tls", True))
    security = "tls" if tls else "none"
    query = (
        f"encryption=none&security={security}&type=ws&host={quote(host, safe='')}"
        f"&path={quote(line['path'], safe='')}"
    )
    if tls:
        query += f"&sni={quote(host, safe='')}"
    return f"vless://{line['uuid']}@{host}:{port}?{query}#{quote(line['name'], safe='')}"


def clash_config(cfg):
    relay_host = cfg["relay_host"]
    relay_port = int(cfg.get("relay_port", 443))
    relay_tls = bool(cfg.get("relay_tls", True))
    proxies, home_names, account_names = [], [], []
    for line in cfg["lines"]:
        proxies.append({
            "name": line["name"], "type": "vless", "server": relay_host,
            "port": relay_port, "uuid": line["uuid"], "tls": relay_tls,
            "udp": False, "network": "ws",
            "ws-opts": {"path": line["path"], "headers": {"Host": relay_host}},
        })
        home_names.append(line["name"])
        if line["tier"] in ACCOUNT_TIERS:
            account_names.append(line["name"])
        direct = line.get("direct") or {}
        if direct.get("auth_token") and direct.get("proxy_host"):
            direct_name = line.get("direct_name") or f"直连-{line['id']}-家宽"
            proxies.append({
                "name": direct_name, "type": "http",
                "server": f"{direct['auth_token'].lower()}.{direct['proxy_host']}",
                "port": int(direct.get("https_proxy_port", 443)), "tls": True,
            })
            home_names.append(direct_name)
            if line["tier"] in ACCOUNT_TIERS:
                account_names.append(direct_name)
    fallback = cfg.get("fallback_proxies") or []
    for proxy in fallback:
        if not proxy.get("name") or not proxy.get("type"):
            raise ValueError("each fallback proxy needs name and type")
        proxies.append(proxy)
    fallback_names = [p["name"] for p in fallback]
    if not account_names:
        raise ValueError("no account-safe home line: add a treasure/qualified/expanded line")

    groups = [
        {"name": "速度优先", "type": "url-test",
         "url": "http://www.gstatic.com/generate_204", "interval": 300,
         "lazy": True, "tolerance": 50, "proxies": home_names + fallback_names},
        {"name": "账号优选", "type": "fallback",
         "url": "http://www.gstatic.com/generate_204", "interval": 300,
         "lazy": True, "proxies": account_names + ["REJECT"]},
        {"name": "全部家宽", "type": "select", "proxies": home_names},
    ]
    rules = [f"DOMAIN,{relay_host},DIRECT"]
    for domain in cfg.get("account_domains", ACCOUNT_DOMAINS):
        rules.append(f"DOMAIN-SUFFIX,{domain},账号优选")
    rules += ["GEOIP,CN,DIRECT", "MATCH,速度优先"]
    return {
        "mixed-port": 7890, "allow-lan": False,
        "mode": "rule", "log-level": "info", "ipv6": False,
        "proxies": proxies, "proxy-groups": groups, "rules": rules,
    }


def singbox_config(cfg):
    relay_host = cfg["relay_host"]
    relay_port = int(cfg.get("relay_port", 443))
    relay_tls = bool(cfg.get("relay_tls", True))
    outbounds = [
        {"type": "direct", "tag": "direct"},
        {"type": "block", "tag": "reject"},
    ]
    home_tags, account_tags = [], []
    for line in cfg["lines"]:
        tag = f"relay-{line['id']}"
        outbound = {
            "type": "vless", "tag": tag, "server": relay_host,
            "server_port": relay_port, "uuid": line["uuid"],
            "transport": {"type": "ws", "path": line["path"],
                          "headers": {"Host": relay_host}},
        }
        if relay_tls:
            outbound["tls"] = {"enabled": True, "server_name": relay_host}
        outbounds.append(outbound)
        home_tags.append(tag)
        if line["tier"] in ACCOUNT_TIERS:
            account_tags.append(tag)
    outbounds += [
        {"type": "urltest", "tag": "speed", "outbounds": home_tags,
         "url": "http://www.gstatic.com/generate_204", "interval": "5m"},
        {"type": "selector", "tag": "account", "outbounds": account_tags + ["reject"],
         "default": account_tags[0]},
        {"type": "selector", "tag": "all-home", "outbounds": home_tags,
         "default": home_tags[0]},
    ]
    rules = [{"domain": [relay_host], "outbound": "direct"}]
    rules.append({"domain_suffix": cfg.get("account_domains", ACCOUNT_DOMAINS),
                  "outbound": "account"})
    return {
        "log": {"level": "info"},
        "inbounds": [{"type": "mixed", "tag": "mixed-in",
                      "listen": "127.0.0.1", "listen_port": 7890}],
        "outbounds": outbounds,
        "route": {"rules": rules, "final": "speed", "auto_detect_interface": True},
    }


def v2ray_config(cfg):
    """v2ray-core client config for the first account-safe line.

    Mirrors the hand-delivered v2ray.json: socks 1080 / http 1081 inbounds,
    CN + private traffic direct, everything else via the relay line.
    Needs geoip.dat/geosite.dat next to the core binary (bundled in the
    official v2ray-core release and in v2rayNG/Xray clients).
    """
    relay_host = cfg["relay_host"]
    relay_port = int(cfg.get("relay_port", 443))
    relay_tls = bool(cfg.get("relay_tls", True))

    def line_outbound(line, tag):
        stream = {
            "network": "ws",
            "wsSettings": {"path": line["path"],
                           "headers": {"Host": relay_host}},
        }
        if relay_tls:
            stream["security"] = "tls"
            stream["tlsSettings"] = {"serverName": relay_host}
        else:
            stream["security"] = "none"
        return {"tag": tag, "protocol": "vless",
                "settings": {"vnext": [{
                    "address": relay_host, "port": relay_port,
                    "users": [{"id": line["uuid"], "encryption": "none"}],
                }]},
                "streamSettings": stream}

    # Account-safe lines first; the first outbound is the default route.
    ordered = sorted(cfg["lines"],
                     key=lambda l: l["tier"] not in ACCOUNT_TIERS)
    outbounds = [line_outbound(l, "proxy" if i == 0 else l["id"])
                 for i, l in enumerate(ordered)]
    outbounds += [{"tag": "direct", "protocol": "freedom"},
                  {"tag": "block", "protocol": "blackhole"}]
    return {
        "log": {"loglevel": "warning"},
        "inbounds": [
            {"tag": "socks", "port": 1080, "listen": "127.0.0.1",
             "protocol": "socks", "settings": {"udp": True}},
            {"tag": "http", "port": 1081, "listen": "127.0.0.1",
             "protocol": "http"},
        ],
        "outbounds": outbounds,
        "routing": {
            "domainStrategy": "IPIfNonMatch",
            "rules": [
                {"type": "field", "ip": ["geoip:private"],
                 "outboundTag": "direct"},
                {"type": "field", "domain": ["geosite:cn"],
                 "outboundTag": "direct"},
                {"type": "field", "ip": ["geoip:cn"],
                 "outboundTag": "direct"},
            ],
        },
    }


def write_private(path, content):
    with open(path, "w", encoding="utf-8") as f:
        f.write(content)
    os.chmod(path, 0o600)


def generate(cfg, out_dir):
    # Lines without a bound winner (placeholder ur_host) stay out of every
    # output until patrol binds a real exit for them.
    cfg = dict(cfg)
    cfg["lines"] = [l for l in cfg["lines"]
                    if l.get("ur_host") and "example.com" not in l["ur_host"]
                    and "replace-with" not in l["ur_host"]]
    if not cfg["lines"]:
        raise SystemExit("no bound lines in deployment config")
    os.makedirs(out_dir, exist_ok=True)
    os.chmod(out_dir, 0o700)
    write_private(os.path.join(out_dir, "relay-config.json"),
                  json.dumps(relay_config(cfg), indent=2) + "\n")
    clash = clash_config(cfg)
    write_private(os.path.join(out_dir, "subscription.yaml"),
                  yaml.safe_dump(clash, allow_unicode=True, sort_keys=False))
    write_private(os.path.join(out_dir, "sing-box.json"),
                  json.dumps(singbox_config(cfg), indent=2, ensure_ascii=False) + "\n")
    write_private(os.path.join(out_dir, "vless-links.txt"),
                  "\n".join(vless_link(cfg, line) for line in cfg["lines"]) + "\n")
    write_private(os.path.join(out_dir, "v2ray.json"),
                  json.dumps(v2ray_config(cfg), indent=2, ensure_ascii=False) + "\n")
    links_blob = "\n".join(vless_link(cfg, line) for line in cfg["lines"]) + "\n"
    write_private(os.path.join(out_dir, "v2ray-sub.txt"),
                  base64.b64encode(links_blob.encode("utf-8")).decode("ascii") + "\n")
    summary = {
        "relay_host": cfg["relay_host"],
        "lines": [{"id": line["id"], "name": line["name"], "tier": line["tier"],
                   "country": line.get("country"), "city": line.get("city")}
                  for line in cfg["lines"]],
        "account_group_fail_closed": True,
        "fallback_proxy_count": len(cfg.get("fallback_proxies") or []),
    }
    write_private(os.path.join(out_dir, "summary.json"),
                  json.dumps(summary, indent=2, ensure_ascii=False) + "\n")
    return summary


def init_config(path):
    cfg = {
        "relay_host": "your-relay.example.com",
        "relay_port": 443,
        "relay_tls": True,
        "lines": [{
            "id": "us1", "name": "中转-美国家宽-待筛选", "uuid": str(uuid.uuid4()),
            "path": "/ws-us1", "ur_host": "replace-with-ur-edge-host.example.com",
            "ur_port": 443, "tier": "qualified", "country": "US",
        }],
        "fallback_proxies": [],
    }
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    write_private(path, json.dumps(cfg, indent=2, ensure_ascii=False) + "\n")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--config", default="deploy/private/deployment.json")
    parser.add_argument("--out", default="deploy/private/out")
    parser.add_argument("--init", action="store_true", help="create a private template config")
    args = parser.parse_args()
    if args.init:
        init_config(args.config)
        print(f"created private template: {args.config}")
        return
    cfg = load_config(args.config)
    summary = generate(cfg, args.out)
    print(json.dumps(summary, indent=2, ensure_ascii=False))
    print(f"private outputs written to {args.out} (0600)")


if __name__ == "__main__":
    main()
