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
