#!/usr/bin/env python3
"""Ensure a live UR proxy exists for the current winner.

Exit codes:
  0  current endpoint already egresses as the winner exit IP (healthy)
  2  recreated the proxy for the winner provider; creds endpoint updated
  1  provider unreachable / egress mismatch (caller should run health.py)
"""
import os
import sys

os.environ.setdefault("FHL_CREDS", "creds-ph.json")
os.environ.setdefault("FHL_COUNTRY", "PH")
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scripts"))
import screen


def main():
    screen.setup()
    c = screen.load_creds()
    w = c.get("winner") or {}
    if not w.get("provider_client_id"):
        print("no winner in creds")
        return 1
    want_ip = w.get("exit_ip")

    if w.get("proxy_host") and w.get("http_proxy_port") and w.get("auth_token"):
        ip = screen.egress_ip(w["proxy_host"], w["http_proxy_port"], w["auth_token"], timeout=30)
        if ip and ip == want_ip:
            print(f"healthy: egress {ip}")
            return 0
        print(f"current endpoint egress={ip!r}, want {want_ip!r}; recreating")

    r = screen.create_proxy(w["provider_client_id"])
    if r.get("error") or not r.get("client_id"):
        print(f"create_proxy failed: {str(r)[:200]}")
        return 1
    pcr = r["proxy_config_result"]
    ip = screen.egress_ip(pcr["proxy_host"], pcr["http_proxy_port"], pcr["auth_token"], timeout=60)
    if not ip:
        print("new proxy egress failed")
        screen.remove_proxy(r["client_id"])
        return 1
    info = screen.ip_api(ip)
    if not screen.country_ok(info):
        print(f"new proxy egress {ip} not PH: {info}")
        screen.remove_proxy(r["client_id"])
        return 1

    w.update({
        "proxy_client_id": r["client_id"],
        "proxy_host": pcr["proxy_host"],
        "https_proxy_port": pcr["https_proxy_port"],
        "http_proxy_port": pcr["http_proxy_port"],
        "https_proxy_url": pcr["https_proxy_url"],
        "auth_token": pcr["auth_token"],
        "exit_ip": ip,
        "ip_api": info,
    })
    c["winner"] = w
    screen.save_creds(c)
    print(f"recreated: egress {ip} via {pcr['proxy_host']}:{pcr['https_proxy_port']}")
    return 2


if __name__ == "__main__":
    sys.exit(main())
