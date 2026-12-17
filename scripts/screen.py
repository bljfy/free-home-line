# free-node-fleet — sanitized public copy.
# Local config required before running:
#   1. Copy creds-template.json to creds.json / creds2.json / ... (one per
#      URnetwork account, chmod 600) in THIS directory and fill in your own
#      API key (or wallet seed for wallet-registered accounts).
#   2. Outputs (configs, reports) are written to ./out next to this script.
#   3. Optional: set SINGBOX_BIN if sing-box is not on PATH.
# Never commit filled creds files. Missing creds -> clean exit message.
#!/usr/bin/env python3
"""URnetwork residential exit screening (US/JP/SG/PH).

Target country and credentials file are selected with environment variables:
  FHL_COUNTRY   US (default), JP, SG or PH
  FHL_CREDS     creds file path (default: creds.json next to this script)
  FHL_SUFFIX    config filename suffix used by finalize (e.g. -ph1)

Phases:
  setup     auth_code -> JWT -> long-lived urn_ API key (creds file, chmod 600)
  enum      enumerate providers for the target country -> candidates file
  screen    per-candidate: create pinned proxy, 3x egress test, ip-api prefilter,
            Ping0 + Scamalytics reputation (curl attempt), remove proxy
  finalize  recreate winner, stability (3x now + 3x after 10min), speed test,
            verify client config forms, write configs + report data

Credentials live only in the creds file (600). Logs never contain tokens or full proxy URLs.
"""
import json, os, re, subprocess, sys, time, urllib.request, urllib.error
from datetime import datetime, timezone

BASE = "https://api.bringyour.com"
HERE = os.path.dirname(os.path.abspath(__file__))

COUNTRY_NAMES = {"US": "United States", "JP": "Japan", "SG": "Singapore", "PH": "Philippines"}
COUNTRY = os.environ.get("FHL_COUNTRY", "US").upper()
if COUNTRY not in COUNTRY_NAMES:
    sys.exit(f"FHL_COUNTRY must be one of {sorted(COUNTRY_NAMES)}, got {COUNTRY!r}")

CREDS = os.environ.get("FHL_CREDS") or os.path.join(HERE, "creds.json")
if not os.path.isabs(CREDS):
    CREDS = os.path.join(HERE, CREDS)

def _tag(country, creds_path):
    stem = os.path.splitext(os.path.basename(creds_path))[0]
    return f"{country.lower()}-{stem}"

def cands_path(country=None, creds_path=None):
    country = (country or COUNTRY).upper()
    creds_path = creds_path or CREDS
    if country == "US" and os.path.basename(creds_path) == "creds.json" and not os.environ.get("FHL_COUNTRY") and not os.environ.get("FHL_CREDS"):
        return os.path.join(HERE, "candidates.json")
    return os.path.join(HERE, f"candidates-{_tag(country, creds_path)}.json")

def results_path(country=None, creds_path=None):
    country = (country or COUNTRY).upper()
    creds_path = creds_path or CREDS
    if country == "US" and os.path.basename(creds_path) == "creds.json" and not os.environ.get("FHL_COUNTRY") and not os.environ.get("FHL_CREDS"):
        return os.path.join(HERE, "screen-results.json")
    return os.path.join(HERE, f"screen-results-{_tag(country, creds_path)}.json")

CANDS = cands_path()
RESULTS = results_path()
LOG = os.path.join(HERE, "screen-log.jsonl" if RESULTS.endswith("screen-results.json")
                   else f"screen-log-{_tag(COUNTRY, CREDS)}.jsonl")
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0 Safari/537.36"

def now_iso():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

def log(event, **kw):
    rec = {"t": now_iso(), "event": event, **kw}
    with open(LOG, "a") as f:
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    print(json.dumps(rec, ensure_ascii=False), flush=True)

def _need_creds(path):
    if not os.path.exists(path):
        sys.exit(f"missing creds file: {path} — copy creds-template.json, fill in your own account, chmod 600, then re-run")

def load_creds():
    _need_creds(CREDS)
    with open(CREDS) as f:
        return json.load(f)

def save_creds(c):
    with open(CREDS, "w") as f:
        json.dump(c, f, indent=2)
    os.chmod(CREDS, 0o600)

def api(path, body=None, token=None, method="POST"):
    import http.client
    data = json.dumps(body).encode() if body is not None else None
    last_exc = None
    for attempt in range(4):
        req = urllib.request.Request(BASE + path, method=method)
        req.add_header("Content-Type", "application/json")
        req.add_header("Connection", "close")
        if token:
            req.add_header("Authorization", "Bearer " + token)
        try:
            with urllib.request.urlopen(req, data=data, timeout=30) as r:
                raw = r.read()
            return json.loads(raw.decode())
        except http.client.IncompleteRead as e:
            try:
                return json.loads(e.partial.decode())
            except Exception:
                last_exc = e
        except urllib.error.HTTPError as e:
            try:
                return {"_http": e.code, **json.loads(e.read().decode())}
            except Exception:
                return {"_http": e.code, "_raw": "unparseable"}
        except (urllib.error.URLError, TimeoutError, ConnectionError, OSError) as e:
            last_exc = e
        time.sleep(2 * (attempt + 1))
    raise last_exc

def token():
    c = load_creds()
    return c.get("api_key") or c.get("urn_key") or c.get("jwt")

def country_ok(info, country=None):
    return (info or {}).get("countryCode") == (country or COUNTRY).upper()

# ---------- setup ----------
def setup():
    c = load_creds()
    if c.get("api_key") and not c.get("urn_key"):
        c["urn_key"] = c["api_key"]
        save_creds(c)
    if c.get("urn_key"):
        log("setup_skip", reason="api key exists")
        return
    if not c.get("jwt"):
        r = api("/auth/code-login", {"auth_code": c["auth_code"]})
        jwt = r.get("by_jwt")
        if not jwt:
            log("setup_fail", stage="code-login", resp_keys=list(r.keys()))
            sys.exit(1)
        c["jwt"] = jwt
        save_creds(c)
        log("jwt_ok")
    r = api("/account/api-key", {}, token=c["jwt"])
    key = r.get("api_key") or r.get("key") or r.get("urn_key")
    if key:
        c["urn_key"] = key
        save_creds(c)
        log("urn_key_ok")
    else:
        log("urn_key_fail", resp_keys=list(r.keys()))

# ---------- enum ----------
TARGET_CITIES = ["Atlanta", "Dallas", "Houston", "Seattle", "Chicago", "Phoenix",
                 "Denver", "Miami", "Charlotte", "Nashville", "Columbus", "Portland",
                 "Las Vegas", "Austin", "San Antonio", "Jacksonville", "Indianapolis",
                 "Kansas City", "Oklahoma City", "Salt Lake City", "Tampa", "Orlando",
                 "Minneapolis", "Cleveland", "Pittsburgh", "Sacramento", "Tucson"]

def _find_country_location(tk):
    name = COUNTRY_NAMES[COUNTRY]
    r = api("/network/find-provider-locations", {"query": name}, token=tk)
    locs = [l for l in r.get("locations", []) if l.get("location_type") == "country"]
    if not locs:
        log("enum_fail", stage="locations", country=COUNTRY, resp_keys=list(r.keys()))
        sys.exit(1)
    exact = [l for l in locs if l.get("name") == name]
    loc = exact[0] if exact else max(locs, key=lambda l: l.get("provider_count") or 0)
    log("country_location", country=COUNTRY, location_id=loc["location_id"], name=loc.get("name"))
    return loc

def _providers_at(tk, location_id, seen, rounds=2):
    out, local_seen = [], set()
    for _ in range(rounds):
        body = {"specs": [{"location_id": location_id}], "count": 20, "rank_mode": "quality"}
        if local_seen:
            body["exclude_client_ids"] = sorted(local_seen)
        r = api("/network/find-providers2", body, token=tk)
        provs = r.get("providers", [])
        new = [p for p in provs if p["client_id"] not in seen]
        for p in provs:
            local_seen.add(p["client_id"])
        for p in new:
            seen.add(p["client_id"])
            out.append(p)
        if not new:
            break
    return out

def _enum_us_cities(tk):
    seen, out = set(), []
    for city in TARGET_CITIES:
        r = api("/network/find-provider-locations", {"query": city}, token=tk)
        cands = [l for l in r.get("locations", [])
                 if l.get("location_type") == "city" and l.get("name") == city
                 and (l.get("provider_count") or 0) > 0]
        if not cands:
            log("city_skip", city=city)
            continue
        loc = max(cands, key=lambda l: l.get("provider_count") or 0)
        for p in _providers_at(tk, loc["location_id"], seen, rounds=2):
            p["source_city"] = city
            out.append(p)
        log("city_done", city=city, pool=loc.get("provider_count"), total=len(out))
    return out

def _enum_country_level(tk, loc):
    seen, out = set(), []
    for round_ in range(6):
        body = {"specs": [{"location_id": loc["location_id"]}], "count": 20, "rank_mode": "quality"}
        if seen:
            body["exclude_client_ids"] = sorted(seen)
        r = api("/network/find-providers2", body, token=tk)
        new = [p for p in r.get("providers", []) if p["client_id"] not in seen]
        for p in new:
            seen.add(p["client_id"])
            out.append(p)
        log("country_round", country=COUNTRY, round=round_, new=len(new), total=len(out))
        if not new:
            break
    return out

def enum():
    tk = token()
    loc = _find_country_location(tk)
    if COUNTRY == "US":
        out = _enum_us_cities(tk)
    else:
        out = _enum_country_level(tk, loc)
    out.sort(key=lambda p: (p.get("tier", 99), -p.get("estimated_bytes_per_second", 0)))
    payload = {"country": COUNTRY, "country_location_id": loc["location_id"],
               "providers": out, "enumerated_at": now_iso()}
    if COUNTRY == "US":
        payload["us_location_id"] = loc["location_id"]
    with open(CANDS, "w") as f:
        json.dump(payload, f, indent=2)
    log("enum_done", country=COUNTRY, total=len(out))

# ---------- proxy helpers ----------
_last_create = 0.0
def create_proxy(provider_client_id):
    global _last_create
    body = {"proxy_config": {"initial_device_state": {"location": {
        "connect_location_id": {"client_id": provider_client_id}}}}}
    for attempt in range(2):
        # free plan allows 1 active proxy: clear any leaked/stale proxy first
        try:
            cleanup_proxies()
        except Exception:
            pass
        wait = 13 - (time.time() - _last_create)
        if wait > 0:
            time.sleep(wait)
        _last_create = time.time()
        r = api("/network/auth-client", body, token=token())
        err = (r.get("error") or {}).get("message", "")
        if r.get("client_id") or "limit" not in err.lower():
            return r
        log("create_limit_retry", attempt=attempt, error=err[:80])
        time.sleep(5)
    return r

def remove_proxy(client_id):
    return api("/network/remove-client", {"client_id": client_id}, token=token())

def list_proxies():
    r = api("/network/proxies", None, token=token(), method="GET")
    return r.get("proxies") or r.get("clients") or []

def cleanup_proxies():
    for p in list_proxies():
        cid = p.get("client_id")
        if cid:
            remove_proxy(cid)
            log("cleanup_removed", client_id=cid)

BLOCKED = "__GATE_BLOCKED__"

def egress_ip(proxy_host, http_port, auth_token, timeout=90):
    try:
        out = subprocess.run(
            ["curl", "-s", "-v", "-m", str(timeout), "--proxy", f"http://{proxy_host}:{http_port}",
             "--proxy-user", f"{auth_token}:", "https://api.ipify.org?format=json"],
            capture_output=True, text=True, timeout=timeout + 10)
        err = out.stderr or ""
        if "Other TCP" in err or "turned off for this assistant" in err:
            return BLOCKED
        if out.returncode == 28 and os.environ.get("FHL_GATE_WAIT") == "1":
            # curl timeout: in the sandbox an approval prompt may be holding
            # the connection, so wait rather than fail the candidate. On a
            # plain VM (no approval gate) a timeout is a real timeout and
            # counts as a failed attempt.
            return BLOCKED
        return json.loads(out.stdout)["ip"]
    except Exception:
        return None

def egress_test3(proxy_host, http_port, auth_token):
    """Warm-up aware: up to 5 attempts, return (ip, attempts) once 3 reads agree.
    A gate-blocked read (approval pending) pauses with long backoff instead of
    counting as a failure, so unattended runs wait for approval rather than
    burning the candidate."""
    reads = []
    attempts = 0
    blocked_waits = 0
    while attempts < 5:
        ip = egress_ip(proxy_host, http_port, auth_token)
        if ip == BLOCKED:
            blocked_waits += 1
            if blocked_waits > 16:
                return None, reads + [BLOCKED]
            log("gate_wait", host=proxy_host, wait=blocked_waits)
            time.sleep(900)
            continue
        attempts += 1
        reads.append(ip)
        good = [r for r in reads if r]
        if len(good) >= 3 and len(set(good[-3:])) == 1:
            return good[-1], reads
        if len({r for r in good}) > 1:
            return None, reads
        time.sleep(3)
    return None, reads

def rdns(ip):
    try:
        import socket
        return socket.gethostbyaddr(ip)[0]
    except Exception:
        return None

def ip_api(ip):
    try:
        req = urllib.request.Request(
            f"http://ip-api.com/json/{ip}?fields=status,countryCode,regionName,city,isp,org,as,proxy,hosting,mobile,query",
            headers={"User-Agent": UA})
        with urllib.request.urlopen(req, timeout=15) as r:
            return json.loads(r.read().decode())
    except Exception:
        return {}

def ip2location(ip):
    try:
        req = urllib.request.Request(
            f"https://api.ip2location.io/?ip={ip}",
            headers={"User-Agent": UA})
        with urllib.request.urlopen(req, timeout=15) as r:
            d = json.loads(r.read().decode())
        raw = d.get("is_proxy")
        is_proxy = raw is True or str(raw).strip().lower() in ("true", "yes", "1")
        return {"ok": True, "is_proxy": is_proxy, "raw_is_proxy": raw,
                "country_code": d.get("country_code"), "isp": d.get("isp")}
    except Exception:
        return {"ok": False, "note": "查不到"}

def ippure_via(proxy_host, http_port, auth_token):
    px = ["--proxy", f"http://{proxy_host}:{http_port}", "--proxy-user", f"{auth_token}:"]
    try:
        p = subprocess.run(["curl", "-s", "-m", "25"] + px + ["https://my.ippure.com/v1/info"],
                           capture_output=True, text=True, timeout=40)
        d = json.loads(p.stdout)
        return {"ok": True, "fraud_score": d.get("fraudScore"),
                "is_residential": d.get("isResidential"),
                "is_broadcast": d.get("isBroadcast"), "ip": d.get("ip")}
    except Exception:
        return {"ok": False, "note": "查不到"}

def fetch_page(url, timeout=20):
    try:
        req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8"})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.read().decode("utf-8", "ignore")
    except Exception as e:
        return f"__ERR__ {e}"

def ping0(ip):
    html = fetch_page(f"https://ping0.cc/ip/{ip}")
    if html.startswith("__ERR__") or len(html) < 500:
        return {"ok": False, "note": "查不到"}
    res = {"ok": True}
    m = re.search(r"风控值[^0-9]{0,40}(\d{1,3})\s*%", html)
    if m: res["risk_pct"] = int(m.group(1))
    m = re.search(r"共享[^0-9]{0,30}(\d+)\s*[-~]\s*(\d+)\s*人", html)
    if m: res["shared"] = f"{m.group(1)}-{m.group(2)}"
    m = re.search(r"(原生IP|广播IP)", html)
    if m: res["ip_type"] = m.group(1)
    m = re.search(r"(住宅IP|机房IP|移动IP|商业IP)", html)
    if m: res["class"] = m.group(1)
    return res

def scamalytics(ip):
    html = fetch_page(f"https://scamalytics.com/ip/{ip}")
    if html.startswith("__ERR__") or len(html) < 500:
        return {"ok": False, "note": "查不到"}
    res = {"ok": True}
    m = re.search(r"Fraud Score:\s*(\d+)", html)
    if m: res["fraud_score"] = int(m.group(1))
    # blacklist items: look for "Yes" near known list names
    hits = []
    for name in ["Firehol", "IPsum", "Spamhaus", "X4Bnet", "Barracuda", "SORBS"]:
        seg = re.search(re.escape(name) + r"[^<]{0,120}", html, re.I)
        if seg and re.search(r"\bYes\b", seg.group(0)):
            hits.append(name)
    res["blacklist_hits"] = hits
    # residential-proxy / vpn markers are informational only (tutorial: not a veto)
    m = re.search(r"Residential Proxy[^<]{0,80}", html)
    if m: res["residential_proxy_flag"] = m.group(0)[-40:]
    return res

DC_KEYWORDS = ["amazon", "google", "microsoft", "azure", "digitalocean", "ovh", "hetzner",
               "vultr", "linode", "akamai", "cloudflare", "oracle", "alibaba", "tencent",
               "contabo", "leaseweb", "choopa", "m247", "datacamp", "packethub", "cogent",
               "gocodeit", "3xk", "hostpapa", "atlas networks"]

def screen(max_candidates=90, want_passers=3):
    cleanup_proxies()
    with open(CANDS) as f:
        cand = json.load(f)
    providers = cand["providers"][:max_candidates]
    results = []
    if os.path.exists(RESULTS):
        with open(RESULTS) as f:
            results = json.load(f)
    # unstable verdicts may be approval-wait artifacts; retest them
    results = [r for r in results if r.get("verdict") != "unstable_or_timeout"]
    save_results(results)
    done_ids = {r["provider_client_id"] for r in results}
    seen_dc_ips = {r["exit_ip"] for r in results
                   if r.get("verdict") == "datacenter" and r.get("exit_ip")}
    passers = [r for r in results if r.get("round2_pass")
               and (r.get("country") or (r.get("ip_api") or {}).get("countryCode")) == COUNTRY]
    for p in providers:
        if len(passers) >= want_passers:
            break
        pid = p["client_id"]
        if pid in done_ids:
            continue
        rec = {"provider_client_id": pid, "tier": p.get("tier"), "country": COUNTRY,
               "est_bps": p.get("estimated_bytes_per_second"),
               "location": p.get("location"), "tested_at": now_iso()}
        r = create_proxy(pid)
        err = r.get("error")
        if err or not r.get("client_id"):
            rec["verdict"] = "create_failed"
            rec["error"] = (err or {}).get("message", "no client_id")
            results.append(rec); save_results(results)
            log("candidate", pid=pid, verdict="create_failed", error=rec["error"][:80])
            continue
        proxy_client = r["client_id"]
        pcr = r["proxy_config_result"]
        # fast path: one read; a known datacenter exit IP ends the candidate now
        first = egress_ip(pcr["proxy_host"], pcr["http_proxy_port"], pcr["auth_token"])
        if first and first != BLOCKED and first in seen_dc_ips:
            rec["exit_ip"] = first
            rec["egress_tests"] = [first]
            rec["verdict"] = "datacenter"
            remove_proxy(proxy_client)
            results.append(rec); save_results(results)
            log("candidate", pid=pid, verdict="datacenter", ip=first, note="known_dc_ip")
            continue
        ip, reads = egress_test3(pcr["proxy_host"], pcr["http_proxy_port"], pcr["auth_token"])
        rec["egress_tests"] = reads
        if not ip:
            rec["verdict"] = "unstable_or_timeout"
            remove_proxy(proxy_client)
            results.append(rec); save_results(results)
            log("candidate", pid=pid, verdict=rec["verdict"], ips=reads)
            continue
        rec["exit_ip"] = ip
        rec["hostname"] = rdns(ip)
        info = ip_api(ip)
        rec["ip_api"] = info
        org = (info.get("org") or "") + " " + (info.get("isp") or "")
        if not country_ok(info):
            rec["verdict"] = f"not_{COUNTRY.lower()}"
        elif info.get("hosting") or info.get("proxy") or any(k in org.lower() for k in DC_KEYWORDS):
            rec["verdict"] = "datacenter"
            seen_dc_ips.add(ip)
        else:
            rec["verdict"] = "round1_pass"
            rec["ip2location"] = ip2location(ip)
            rec["ippure"] = ippure_via(pcr["proxy_host"], pcr["http_proxy_port"], pcr["auth_token"])
            rec["ping0"] = ping0(ip)
            rec["scamalytics"] = scamalytics(ip)
            rec["round2_pass"] = round2_ok(rec)
            if rec["round2_pass"]:
                passers.append(rec)
        remove_proxy(proxy_client)
        results.append(rec); save_results(results)
        log("candidate", pid=pid, verdict=rec["verdict"], ip=ip,
            ping0=rec.get("ping0"), scam=rec.get("scamalytics"))
    log("screen_done", passers=len(passers), tested=len(results))

def round2_ok(rec):
    p0, sc = rec.get("ping0", {}), rec.get("scamalytics", {})
    ip2, ipd = rec.get("ip2location", {}), rec.get("ippure", {})
    if ip2.get("ok") and ip2.get("is_proxy"):
        return False
    if ipd.get("ok"):
        if ipd.get("fraud_score") is not None and ipd["fraud_score"] > 10:
            return False
        if ipd.get("is_residential") is False:
            return False
    if p0.get("ok"):
        if p0.get("class") == "机房IP":
            return False
        if p0.get("risk_pct") is not None and p0["risk_pct"] > 30:
            return False
    if sc.get("ok"):
        if sc.get("fraud_score") is not None and sc["fraud_score"] > 10:
            return False
        if sc.get("blacklist_hits"):
            return False
    # A measurement outage does not reject a candidate, but it is not
    # treated as verified either. Finalize ranks fully verified lines first.
    rec["gates_measured"] = {
        "ip_api": bool(rec.get("ip_api")),
        "ip2location": bool(ip2.get("ok")),
        "scamalytics": bool(sc.get("ok") and sc.get("fraud_score") is not None),
        "ippure": bool(ipd.get("ok") and ipd.get("fraud_score") is not None),
    }
    rec["reputation_verified"] = all(rec["gates_measured"].values())
    return True

def save_results(results):
    with open(RESULTS, "w") as f:
        json.dump(results, f, indent=2, ensure_ascii=False)

# ---------- finalize ----------
def speed_test(proxy_host, http_port, auth_token):
    px = ["--proxy", f"http://{proxy_host}:{http_port}", "--proxy-user", f"{auth_token}:"]
    lat = []
    for _ in range(3):
        t0 = time.time()
        try:
            subprocess.run(["curl", "-s", "-m", "20"] + px +
                           ["https://www.google.com/generate_204"],
                           capture_output=True, timeout=25)
            lat.append(round((time.time() - t0) * 1000))
        except Exception:
            lat.append(None)
    mbps = None
    try:
        out = subprocess.run(
            ["curl", "-s", "-m", "180"] + px + ["-o", "/dev/null",
             "-w", "%{speed_download}", "https://speed.cloudflare.com/__down?bytes=25000000"],
            capture_output=True, text=True, timeout=190)
        mbps = round(float(out.stdout) * 8 / 1e6, 2)
    except Exception:
        pass
    return {"latency_ms": lat, "download_mbps": mbps}

def tier_rank(fraud):
    """IPPure fraud score -> tier rank (lower is cleaner). None = unmeasured."""
    if fraud is None:
        return None
    for rank, cap in enumerate((10, 20, 35, 50)):  # 珍藏/合格/扩容/超低端
        if fraud <= cap:
            return rank
    return 4

def downgrade_blocked(inc_fraud, cand_fraud, incumbent_gone=False):
    """防降级换绑: a 珍藏/合格 incumbent (rank <= 1) is never displaced by a
    lower-tier candidate; same/higher tier may replace; a gone incumbent or
    an 扩容/超低端 incumbent may be replaced by any tier. Unmeasured scores
    never block (measurement failure must not reject a candidate)."""
    if incumbent_gone:
        return False
    inc, cand = tier_rank(inc_fraud), tier_rank(cand_fraud)
    if inc is None or cand is None or inc > 1:
        return False
    return cand > inc

def finalize():
    with open(RESULTS) as f:
        results = json.load(f)
    cands = [r for r in results if r.get("round2_pass")
             and (r.get("country") or (r.get("ip_api") or {}).get("countryCode")) == COUNTRY]
    def rank(r):
        p0, sc = r.get("ping0", {}), r.get("scamalytics", {})
        ipd = r.get("ippure", {})
        shared_ok = 0 if (p0.get("shared") and int(p0["shared"].split("-")[1]) <= 10) else 1
        return (0 if r.get("reputation_verified") else 1,
                ipd.get("fraud_score", 99), sc.get("fraud_score", 99),
                p0.get("risk_pct", 99), shared_ok, -(r.get("est_bps") or 0))
    cands.sort(key=rank)
    cleanup_proxies()
    incumbent = (load_creds().get("winner") or {}).get("ippure") or {}
    inc_fraud = incumbent.get("fraud_score")
    for cand in cands:
        if downgrade_blocked(inc_fraud, (cand.get("ippure") or {}).get("fraud_score")):
            log("downgrade_blocked", pid=cand["provider_client_id"],
                incumbent_fraud=inc_fraud,
                candidate_fraud=(cand.get("ippure") or {}).get("fraud_score"),
                note="珍藏/合格现役不被低档顶掉; 现役已掉线请先清掉 creds 里的 winner 再 finalize")
            continue
        pid = cand["provider_client_id"]
        r = create_proxy(pid)
        if r.get("error") or not r.get("client_id"):
            log("finalize_create_fail", pid=pid)
            continue
        proxy_client = r["client_id"]
        pcr = r["proxy_config_result"]
        purl = pcr["https_proxy_url"]
        host, http_port, tok = pcr["proxy_host"], pcr["http_proxy_port"], pcr["auth_token"]
        ip, tests1 = egress_test3(host, http_port, tok)
        if not ip:
            log("finalize_unstable", pid=pid, tests=tests1)
            remove_proxy(proxy_client)
            continue
        log("finalize_wait", pid=pid, ip=ip, note="10min stability gap")
        time.sleep(600)
        ip2, tests2 = egress_test3(host, http_port, tok)
        if ip2 != ip:
            log("finalize_unstable2", pid=pid, tests=tests2)
            remove_proxy(proxy_client)
            continue
        info = ip_api(ip)
        if not country_ok(info):
            log("finalize_wrong_country", pid=pid, ip=ip, country=info.get("countryCode"), want=COUNTRY)
            remove_proxy(proxy_client)
            continue
        spd = speed_test(host, http_port, tok)
        # verify HTTPS client config form: host:https_port + basic auth (auth_token as username)
        port = pcr["https_proxy_port"]
        auth_form_ip = None
        try:
            out = subprocess.run(
                ["curl", "-s", "-m", "20", "-x", f"https://{host}:{port}",
                 "--proxy-user", f"{tok}:", "https://api.ipify.org?format=json"],
                capture_output=True, text=True, timeout=25)
            auth_form_ip = json.loads(out.stdout)["ip"]
        except Exception:
            pass
        winner = {"provider_client_id": pid, "proxy_client_id": proxy_client, "country": COUNTRY,
                  "exit_ip": ip, "hostname": rdns(ip), "ip_api": info,
                  "ping0": cand.get("ping0") if cand.get("ping0", {}).get("ok") else ping0(ip),
                  "scamalytics": cand.get("scamalytics") if cand.get("scamalytics", {}).get("ok") else scamalytics(ip),
                  "ippure": cand.get("ippure"),
                  "stability": {"t0": tests1, "t10min": tests2},
                  "speed": spd, "auth_form_ip": auth_form_ip,
                  "proxy_host": host, "https_proxy_port": port,
                  "http_proxy_port": http_port,
                  "https_proxy_url": purl, "auth_token": tok,
                  "finalized_at": now_iso()}
        c = load_creds(); c["winner"] = winner; save_creds(c)
        write_configs(winner, suffix=os.environ.get("FHL_SUFFIX", ""))
        log("finalize_ok", pid=pid, ip=ip, speed=spd, auth_form_ip=auth_form_ip)
        return
    log("finalize_fail", note="no candidate survived stability")

def write_configs(w, suffix=""):
    files_dir = os.path.join(HERE, "out")
    os.makedirs(files_dir, exist_ok=True)
    info = w.get("ip_api") or {}
    city = info.get("city") or ""
    region = info.get("regionName") or ""
    isp = info.get("isp") or ""
    ipd = w.get("ippure") or {}
    sc = w.get("scamalytics") or {}
    CITY_CN = {"Oklahoma City": "俄克拉荷马城", "Atlanta": "亚特兰大", "Minneapolis": "明尼阿波利斯",
               "Chicago": "芝加哥", "Seattle": "西雅图", "Phoenix": "凤凰城", "Dallas": "达拉斯",
               "Houston": "休斯敦", "Denver": "丹佛", "Las Vegas": "拉斯维加斯", "Portland": "波特兰",
               "Tampa": "坦帕", "Austin": "奥斯汀", "Columbus": "哥伦布", "Cleveland": "克利夫兰",
               "Jacksonville": "杰克逊维尔", "Kansas City": "堪萨斯城", "Salt Lake City": "盐湖城",
               "Singapore": "新加坡",
               # 菲律宾
               "Manila": "马尼拉", "Quezon City": "奎松市", "Makati": "马卡蒂", "Pasig": "帕西格",
               "Taguig": "塔吉格", "Mandaluyong": "曼达卢永", "Caloocan": "卡洛奥坎",
               "Las Pinas": "拉斯皮纳斯", "Las Piñas": "拉斯皮纳斯", "Paranaque": "帕拉尼亚克",
               "Parañaque": "帕拉尼亚克", "Muntinlupa": "蒙廷卢帕", "Pasay": "帕赛",
               "Valenzuela": "瓦伦苏埃拉", "Navotas": "纳沃塔斯", "Malabon": "马拉翁",
               "Marikina": "马里基纳", "San Juan": "圣胡安", "Pateros": "帕特罗斯",
               "Cebu City": "宿务", "Davao City": "达沃", "Iloilo City": "伊洛伊洛",
               "Bacolod": "巴科洛德", "Cagayan de Oro": "卡加延德奥罗", "Zamboanga": "三宝颜",
               "Baguio": "碧瑶", "Angeles": "安赫莱斯", "Antipolo": "安蒂波洛",
               "Dasmarinas": "达斯马里尼亚斯", "Dasmariñas": "达斯马里尼亚斯", "Imus": "伊穆斯",
               "General Santos": "桑托斯将军城", "Lapu-Lapu": "拉普拉普", "Mandaue": "曼达维",
               "Tacloban": "塔克洛班", "Dumaguete": "杜马格特", "Naga": "那牙",
               "Legazpi": "黎牙实比", "Puerto Princesa": "公主港", "Iligan": "伊利甘",
               "Butuan": "武端", "Cotabato": "哥打巴托", "Tarlac": "丹辘", "Batangas": "八打雁",
               "Lipa": "利帕", "Lucena": "卢塞纳", "Olongapo": "奥隆阿波",
               "San Fernando": "圣费尔南多", "Dagupan": "达古潘", "Tuguegarao": "土格加劳",
               "Laoag": "佬沃", "Vigan": "维甘", "Roxas": "罗哈斯", "Kalibo": "卡利博",
               "Tagbilaran": "塔比拉兰", "Ormoc": "奥尔莫克", "Surigao": "苏里高",
               "Dipolog": "迪波洛格", "Pagadian": "帕加迪安", "Ozamiz": "奥三密",
               "Marawi": "马拉维", "Koronadal": "科罗纳达尔", "Kidapawan": "基达帕万",
               "Malaybalay": "马莱巴莱", "Valencia": "瓦伦西亚", "Baybay": "巴伊巴伊",
               "Maasin": "马阿辛", "Catbalogan": "卡特巴洛甘", "Calbayog": "卡尔巴约格",
               "Borongan": "博龙岸", "Tandag": "坦达格", "Bislig": "比斯利格",
               "Cabadbaran": "卡巴德巴兰", "Bayugan": "巴尤甘", "Gingoog": "金戈奥格",
               "Tangub": "坦古布", "Oroquieta": "奥罗基耶塔", "Dapitan": "达皮坦",
               "Isabela": "伊莎贝拉", "Lamitan": "拉米坦", "Jolo": "霍洛", "Bongao": "邦奥",
               "Bacoor": "巴科奥尔", "Binan": "比尼安", "Biñan": "比尼安", "Cabuyao": "卡布亚奥",
               "Calamba": "卡兰巴", "San Pedro": "圣佩德罗", "Santa Rosa": "圣罗莎",
               "San Pablo": "圣巴勃罗", "Tanauan": "塔瑙安", "Santo Tomas": "圣托马斯",
               "Meycauayan": "梅考阿延", "Malolos": "马洛洛斯", "San Jose del Monte": "圣何塞德尔蒙特",
               "Baliuag": "巴里瓦格", "Gapan": "加潘", "Cabanatuan": "卡巴纳图安",
               "San Jose": "圣何塞", "Science City of Munoz": "穆尼奥斯", "Palayan": "帕拉延",
               "Tarlac City": "丹辘", "Mabalacat": "马巴拉卡特", "San Fernando City": "圣费尔南多",
               "Urdaneta": "乌尔达内塔", "Alaminos": "阿拉米诺斯", "San Carlos": "圣卡洛斯",
               "Candon": "坎东", "Batac": "巴塔克", "Santiago": "圣地亚哥", "Cauayan": "考阿延",
               "Ilagan": "伊拉甘", "Tabuk": "塔布克", "Bontoc": "邦托克",
               # 日本
               "Tokyo": "东京", "Osaka": "大阪", "Yokohama": "横滨", "Nagoya": "名古屋",
               "Sapporo": "札幌", "Fukuoka": "福冈", "Kyoto": "京都", "Kobe": "神户",
               "Kawasaki": "川崎", "Saitama": "埼玉", "Chiba": "千叶", "Sendai": "仙台",
               "Hiroshima": "广岛", "Kitakyushu": "北九州", "Niigata": "新潟", "Hamamatsu": "浜松",
               "Kumamoto": "熊本", "Okayama": "冈山", "Shizuoka": "静冈", "Sagamihara": "相模原",
               "Funabashi": "船桥", "Hachioji": "八王子", "Matsuyama": "松山", "Kagoshima": "鹿儿岛",
               "Utsunomiya": "宇都宫", "Oita": "大分", "Kanazawa": "金泽", "Nagasaki": "长崎",
               "Toyama": "富山", "Gifu": "岐阜", "Morioka": "盛冈", "Naha": "那霸",
               "Aomori": "青森", "Akita": "秋田", "Yamagata": "山形", "Fukushima": "福岛",
               "Mito": "水户", "Maebashi": "前桥", "Nagano": "长野", "Kofu": "甲府",
               "Tsu": "津", "Otsu": "大津", "Nara": "奈良", "Wakayama": "和歌山",
               "Tokushima": "德岛", "Takamatsu": "高松", "Kochi": "高知", "Saga": "佐贺",
               "Miyazaki": "宫崎", "Yokosuka": "横须贺", "Kawaguchi": "川口", "Himeji": "姬路",
               "Matsudo": "松户", "Nishinomiya": "西宫", "Kurashiki": "仓敷", "Ichikawa": "市川",
               "Ota": "太田", "Fukuyama": "福山", "Amagasaki": "尼崎", "Takasaki": "高崎",
               "Gifu City": "岐阜", "Toyohashi": "丰桥", "Okazaki": "冈崎", "Ichinomiya": "一宫",
               "Kashiwa": "柏", "Suita": "吹田", "Hirakata": "枚方", "Toyonaka": "丰中",
               # 土耳其
               "Istanbul": "伊斯坦布尔", "Ankara": "安卡拉", "Izmir": "伊兹密尔", "Bursa": "布尔萨",
               "Antalya": "安塔利亚", "Adana": "阿达纳", "Konya": "科尼亚", "Gaziantep": "加济安泰普",
               "Mersin": "梅尔辛", "Kayseri": "开塞利", "Eskisehir": "埃斯基谢希尔", "Samsun": "萨姆松",
               "Trabzon": "特拉布宗", "Diyarbakir": "迪亚巴克尔", "Erzurum": "埃尔祖鲁姆",
               "Kocaeli": "科贾埃利", "Izmit": "伊兹米特", "Sakarya": "萨卡里亚", "Balikesir": "巴勒克埃西尔",
               "Tekirdag": "泰基尔达", "Mugla": "穆拉", "Denizli": "代尼兹利", "Hatay": "哈塔伊",
               "Sanliurfa": "尚勒乌尔法", "Kahramanmaras": "卡赫拉曼马拉什", "Aydin": "艾登",
               "Manisa": "马尼萨", "Elazig": "埃拉泽", "Van": "凡城", "Sivas": "锡瓦斯",
               "Ordu": "奥尔杜", "Afyonkarahisar": "阿菲永", "Corum": "乔鲁姆", "Usak": "乌沙克",
               "Isparta": "伊斯帕尔塔", "Kutahya": "屈塔希亚", "Kirikkale": "克勒克卡莱",
               "Osmaniye": "奥斯马尼耶", "Aksaray": "阿克萨赖", "Duzce": "迪兹杰", "Tokat": "托卡特",
               "Edirne": "埃迪尔内", "Zonguldak": "宗古尔达克", "Batman": "巴特曼", "Yalova": "亚洛瓦",
               "Kirklareli": "克尔克拉雷利", "Canakkale": "恰纳卡莱", "Rize": "里泽", "Bolu": "博卢",
               "Nevsehir": "内夫谢希尔", "Karaman": "卡拉曼", "Nigde": "尼代", "Amasya": "阿马西亚",
               "Kastamonu": "卡斯塔莫努", "Giresun": "吉雷松", "Burdur": "布尔杜尔", "Erzincan": "埃尔津詹",
               "Mus": "穆什", "Bitlis": "比特利斯", "Kirsehir": "克谢希尔", "Hakkari": "哈卡里",
               "Agri": "阿勒", "Kars": "卡尔斯", "Igdir": "伊迪尔", "Ardahan": "阿尔达汉",
               "Artvin": "阿尔特温", "Bayburt": "巴伊布尔特", "Gumushane": "古米什哈内",
               "Bingol": "宾格尔", "Tunceli": "通杰利", "Sirnak": "舍尔纳克", "Siirt": "锡尔特",
               "Mardin": "马尔丁", "Adiyaman": "阿德亚曼", "Kilis": "基利斯", "Yozgat": "约兹加特",
               "Cankiri": "昌克勒", "Karabuk": "卡拉比克", "Bartin": "巴尔滕", "Sinop": "锡诺普",
               "Bilecik": "比莱吉克"}
    COUNTRY_CN = {"SG": ("新加坡家宽", "新加坡"), "JP": ("日本家宽", "日本"),
                  "PH": ("菲律宾家宽", "菲律宾"),
                  "TR": ("土耳其家宽", "土耳其"), "US": ("美国家宽", "美国")}
    cc = (info.get("countryCode") or w.get("country") or COUNTRY).upper()
    if cc in COUNTRY_CN:
        prefix, country_cn = COUNTRY_CN[cc]
    else:
        country_cn = info.get("country") or cc
        prefix = f"{country_cn}家宽"
    city_cn = CITY_CN.get(city, city)
    if cc == "SG":
        city_cn = "新加坡"
    isp_short = isp.split()[0] if isp else 'Residential'
    low = isp.lower()
    for kw, short in [("pldt", "PLDT"), ("philippine long distance", "PLDT"),
                      ("converge", "Converge"), ("globe", "Globe"), ("smart communications", "Smart"),
                      ("dito", "DITO"), ("sky cable", "SkyCable"), ("skycable", "SkyCable"),
                      ("radius telecom", "Radius"), ("eastern communications", "Eastern"),
                      ("infinivan", "Infinivan"), ("red fiber", "RED Fiber"), ("bayantel", "Bayan"),
                      ("singtel", "Singtel"), ("singapore telecommunications", "Singtel"),
                      ("starhub", "StarHub"), ("mobileone", "M1"), ("m1 ", "M1"),
                      ("myrepublic", "MyRepublic"), ("viewqwest", "ViewQwest"),
                      ("simba", "SIMBA"), ("tpg", "SIMBA"), ("whizcomms", "WhizComms"),
                      ("ocn", "OCN"), ("ntt", "NTT"), ("kddi", "KDDI"), ("softbank", "SoftBank"),
                      ("rakuten", "Rakuten"), ("nuro", "NURO"), ("so-net", "So-net"),
                      ("sony network", "NURO"), ("biglobe", "BIGLOBE"), ("nifty", "nifty"),
                      ("plala", "Plala"), ("internet initiative", "IIJ"), ("iij", "IIJ"),
                      ("j:com", "J:COM"), ("jcom", "J:COM"), ("optage", "eo光"),
                      ("turk telekom", "TurkTelekom"), ("türk telekom", "TurkTelekom"),
                      ("telekomunikasyon", "TurkTelekom"), ("ttnet", "TurkTelekom"),
                      ("turkcell", "Turkcell"), ("superonline", "Superonline"),
                      ("turknet", "TurkNet"), ("türknet", "TurkNet"), ("kablonet", "Kablonet"),
                      ("turksat", "Kablonet"), ("d-smart", "D-Smart"), ("millenicom", "Millenicom"),
                      ("netspeed", "NetSpeed"), ("vodafone", "Vodafone")]:
        if kw in low:
            isp_short = short
            break
    suffix_cn = {"-phone2": "-二号机", "-phone3": "-三号机", "-phone4": "-四号机",
                 "-phone5": "-五号机"}.get(suffix, suffix)
    if suffix_cn:
        fraud = ipd.get("fraud_score")
        tier = "珍藏" if (fraud is not None and fraud <= 3) else "合格"
        label = f"{prefix}-{city_cn}{suffix_cn}-{tier}{fraud if fraud is not None else '查不到'}分-{isp_short}"
    else:
        label = f"{prefix}-{city_cn}-{isp_short}"
    kind = f"{country_cn}住宅出口"
    if cc == "SG" and ipd.get("is_residential") is False:
        kind = "新加坡运营商段出口（非家庭宽带）"
    remark = (f"# 备注: {kind} · {region} {city} · {isp} · 出口IP {w['exit_ip']}"
              f" · IPPure欺诈分 {ipd.get('fraud_score', '查不到')} · Scamalytics {sc.get('fraud_score', '查不到')}")
    standby = ""
    # 2026-12-07 the operator: 待激活占位条目去掉，配置文件只留活节点；替补名单由巡逻内部维护。
    flclash = f"""# URnetwork {kind} · FlClash (mihomo) 配置
{remark}
# 生成时间: {w['finalized_at']}
mixed-port: 7890
allow-lan: false
mode: rule
log-level: info
ipv6: false
proxies:
  - name: "{label}"
    type: http
    server: {w['auth_token'].lower()}.{w['proxy_host']}
    port: {w['https_proxy_port']}
    tls: true
    skip-cert-verify: false
{standby}proxy-groups:
  - name: PROXY
    type: select
    proxies:
      - "{label}"
rules:
  - MATCH,PROXY
"""
    yaml_name = f"{prefix}-{city_cn}{suffix_cn}.yaml"
    with open(os.path.join(files_dir, yaml_name), "w") as f:
        f.write(flclash)
    shadowrocket = f"""URnetwork {kind} · Shadowrocket 配置
{remark.replace('# ', '')}
生成时间: {w['finalized_at']}

添加方式：Shadowrocket → 右上角 + → 类型选 HTTPS，填：
  服务器: {w['proxy_host']}
  端口: {w['https_proxy_port']}
  用户名: {w['auth_token']}
  密码: (留空)
  TLS: 开

或直接导入链接:
{w.get('https_proxy_url') or f"https://{w['auth_token']}@{w['proxy_host']}:{w['https_proxy_port']}"}
"""
    sr_name = f"{prefix}-{city_cn}{suffix_cn}-shadowrocket.txt"
    with open(os.path.join(files_dir, sr_name), "w") as f:
        f.write(shadowrocket)
    if suffix_cn:
        # 清掉该账号旧国家/旧城市的过期配置，只留当前活节点配置
        import glob as _glob
        for pat in (f"*{suffix_cn}.yaml", f"*{suffix_cn}-shadowrocket.txt"):
            for p in _glob.glob(os.path.join(files_dir, pat)):
                if os.path.basename(p) not in (yaml_name, sr_name):
                    os.remove(p)
    log("configs_written", files=[yaml_name])

if __name__ == "__main__":
    if len(sys.argv) < 2 or sys.argv[1] not in ("setup", "enum", "screen", "finalize"):
        print("usage: FHL_COUNTRY=US|JP|SG|PH FHL_CREDS=scripts/creds-ph.json python3 scripts/screen.py <setup|enum|screen|finalize>")
        print("  setup    check creds and account state")
        print("  enum     enumerate candidate providers for FHL_COUNTRY")
        print("  screen   run the four-gate screening")
        print("  finalize bind the winner and write client configs")
        sys.exit(2)
    {"setup": setup, "enum": enum, "screen": screen, "finalize": finalize}[sys.argv[1]]()
