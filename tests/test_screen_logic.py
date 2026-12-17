import json
import os
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
import screen


class ScreenLogicTests(unittest.TestCase):
    def test_tier_rank(self):
        self.assertEqual(screen.tier_rank(0), 0)
        self.assertEqual(screen.tier_rank(10), 0)
        self.assertEqual(screen.tier_rank(11), 1)
        self.assertEqual(screen.tier_rank(51), 4)
        self.assertIsNone(screen.tier_rank(None))

    def test_downgrade_blocked(self):
        self.assertTrue(screen.downgrade_blocked(5, 30))
        self.assertFalse(screen.downgrade_blocked(5, 8))
        self.assertFalse(screen.downgrade_blocked(30, 45))
        self.assertFalse(screen.downgrade_blocked(5, 30, incumbent_gone=True))
        self.assertFalse(screen.downgrade_blocked(None, 30))

    def test_round2_gates(self):
        rec = {
            "ip_api": {"countryCode": "US"},
            "ip2location": {"ok": True, "is_proxy": False},
            "ippure": {"ok": True, "fraud_score": 3, "is_residential": True},
            "scamalytics": {"ok": True, "fraud_score": 2, "blacklist_hits": []},
            "ping0": {"ok": True, "class": "住宅IP", "risk_pct": 5},
        }
        self.assertTrue(screen.round2_ok(rec))
        self.assertTrue(rec["reputation_verified"])
        rec["ippure"] = {"ok": True, "fraud_score": 11, "is_residential": True}
        self.assertFalse(screen.round2_ok(rec))
        rec["ippure"] = {"ok": True, "fraud_score": 3, "is_residential": True}
        rec["ip2location"] = {"ok": True, "is_proxy": True}
        self.assertFalse(screen.round2_ok(rec))

    def test_round2_measurement_outage_is_unverified_not_rejected(self):
        rec = {"ip_api": {"countryCode": "US"}}
        self.assertTrue(screen.round2_ok(rec))
        self.assertFalse(rec["reputation_verified"])

    def test_country_ok(self):
        self.assertTrue(screen.country_ok({"countryCode": "PH"}, "PH"))
        self.assertFalse(screen.country_ok({"countryCode": "US"}, "PH"))
        self.assertFalse(screen.country_ok({}, "JP"))
        self.assertFalse(screen.country_ok(None, "SG"))

    def test_country_paths_are_tagged(self):
        self.assertTrue(screen.results_path("PH", "/x/creds-ph.json").endswith(
            "screen-results-ph-creds-ph.json"))
        self.assertTrue(screen.cands_path("JP", "/x/creds-jp.json").endswith(
            "candidates-jp-creds-jp.json"))
        self.assertTrue(screen.results_path("SG", "/x/creds-sg.json").endswith(
            "screen-results-sg-creds-sg.json"))

    def test_enum_country_level(self):
        calls = []

        def fake_api(path, body=None, token=None, method="POST"):
            calls.append((path, body))
            if path == "/network/find-provider-locations":
                return {"locations": [{"location_id": "ph-loc", "name": "Philippines",
                                       "location_type": "country", "provider_count": 42}]}
            if path == "/network/find-providers2":
                excluded = set(body.get("exclude_client_ids") or [])
                pool = [{"client_id": f"p{i}", "tier": 1, "estimated_bytes_per_second": 100 - i}
                        for i in range(5)]
                return {"providers": [p for p in pool if p["client_id"] not in excluded][:3]}
            return {}

        old_country, old_cands, old_log = screen.COUNTRY, screen.CANDS, screen.LOG
        old_api, old_token = screen.api, screen.token
        with tempfile.TemporaryDirectory() as tmp:
            screen.COUNTRY = "PH"
            screen.CANDS = os.path.join(tmp, "candidates.json")
            screen.LOG = os.path.join(tmp, "screen-log.jsonl")
            screen.api, screen.token = fake_api, lambda: "test-token"
            try:
                screen.enum()
            finally:
                screen.COUNTRY, screen.CANDS, screen.LOG = old_country, old_cands, old_log
                screen.api, screen.token = old_api, old_token
            with open(os.path.join(tmp, "candidates.json"), encoding="utf-8") as f:
                payload = json.load(f)
            self.assertEqual(payload["country"], "PH")
            self.assertEqual(payload["country_location_id"], "ph-loc")
            ids = [p["client_id"] for p in payload["providers"]]
            self.assertEqual(sorted(ids), ["p0", "p1", "p2", "p3", "p4"])
            provider_calls = [b for pth, b in calls if pth == "/network/find-providers2"]
            self.assertTrue(any(b.get("exclude_client_ids") for b in provider_calls))

    def test_write_configs_philippines(self):
        winner = {
            "exit_ip": "203.0.113.20", "auth_token": "TESTTOKEN", "country": "PH",
            "proxy_host": "edge.example.com", "https_proxy_port": 443,
            "https_proxy_url": "https://TESTTOKEN@edge.example.com:443",
            "finalized_at": "2026-12-17T00:00:00Z",
            "ip_api": {"countryCode": "PH", "country": "Philippines",
                       "city": "Manila", "regionName": "Metro Manila",
                       "isp": "PLDT Inc."},
            "ippure": {"fraud_score": 2, "is_residential": True},
            "scamalytics": {"fraud_score": 1},
        }
        old_here, old_log = screen.HERE, screen.LOG
        with tempfile.TemporaryDirectory() as tmp:
            screen.HERE = tmp
            screen.LOG = os.path.join(tmp, "screen-log.jsonl")
            try:
                screen.write_configs(winner, suffix="-ph1")
            finally:
                screen.HERE, screen.LOG = old_here, old_log
            files = os.listdir(os.path.join(tmp, "out"))
            yaml_files = [n for n in files if n.endswith(".yaml")]
            self.assertEqual(len(yaml_files), 1)
            self.assertIn("菲律宾家宽-马尼拉-ph1", yaml_files[0])
            with open(os.path.join(tmp, "out", yaml_files[0]), encoding="utf-8") as f:
                text = f.read()
            self.assertIn("PLDT", text)
            self.assertIn("菲律宾住宅出口", text)

    def test_token_accepts_api_key(self):
        original = screen.load_creds
        screen.load_creds = lambda: {"api_key": "test-key"}
        try:
            self.assertEqual(screen.token(), "test-key")
        finally:
            screen.load_creds = original

    def test_write_configs(self):
        winner = {
            "exit_ip": "203.0.113.10", "auth_token": "TESTTOKEN",
            "proxy_host": "edge.example.com", "https_proxy_port": 443,
            "https_proxy_url": "https://TESTTOKEN@edge.example.com:443",
            "finalized_at": "2026-12-17T00:00:00Z",
            "ip_api": {"countryCode": "US", "country": "United States",
                       "city": "Dallas", "regionName": "Texas", "isp": "Example ISP"},
            "ippure": {"fraud_score": 2, "is_residential": True},
            "scamalytics": {"fraud_score": 1},
        }
        old_here, old_log = screen.HERE, screen.LOG
        with tempfile.TemporaryDirectory() as tmp:
            screen.HERE = tmp
            screen.LOG = os.path.join(tmp, "screen-log.jsonl")
            try:
                screen.write_configs(winner)
            finally:
                screen.HERE, screen.LOG = old_here, old_log
            files = os.listdir(os.path.join(tmp, "out"))
            self.assertTrue(any(name.endswith(".yaml") for name in files))
            self.assertTrue(any(name.endswith("-shadowrocket.txt") for name in files))


if __name__ == "__main__":
    unittest.main()
