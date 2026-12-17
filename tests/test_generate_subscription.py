import json
import os
import stat
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))
import generate_subscription as gen


CFG = {
    "relay_host": "relay.example.com",
    "relay_port": 443,
    "relay_tls": True,
    "lines": [
        {"id": "us1", "name": "中转-美国家宽-达拉斯", "uuid": "11111111-1111-4111-8111-111111111111",
         "path": "/ws-us1", "ur_host": "edge1.example.com", "ur_port": 443,
         "tier": "qualified", "country": "US", "city": "Dallas"},
        {"id": "sg1", "name": "中转-新加坡家宽", "uuid": "22222222-2222-4222-8222-222222222222",
         "path": "/ws-sg1", "ur_host": "edge2.example.com", "ur_port": 443,
         "tier": "low", "country": "SG", "city": "Singapore"},
    ],
    "fallback_proxies": [
        {"name": "机房兜底-测试", "type": "http", "server": "dc.example.com", "port": 443, "tls": True}
    ],
}


class GenerateSubscriptionTests(unittest.TestCase):
    def test_relay_config(self):
        cfg = gen.load_config(self._write_cfg())
        relay = gen.relay_config(cfg)
        self.assertEqual(set(relay["lines"]), {"us1", "sg1"})
        self.assertEqual(relay["lines"]["us1"]["ur_host"], "edge1.example.com")

    def test_account_group_is_fail_closed(self):
        cfg = gen.load_config(self._write_cfg())
        clash = gen.clash_config(cfg)
        account = next(g for g in clash["proxy-groups"] if g["name"] == "账号优选")
        self.assertEqual(account["proxies"], ["中转-美国家宽-达拉斯", "REJECT"])
        self.assertNotIn("机房兜底-测试", account["proxies"])
        self.assertNotIn("DIRECT", account["proxies"])

    def test_generate_outputs_are_private(self):
        cfg = gen.load_config(self._write_cfg())
        with tempfile.TemporaryDirectory() as tmp:
            out = os.path.join(tmp, "out")
            summary = gen.generate(cfg, out)
            self.assertTrue(summary["account_group_fail_closed"])
            for name in ["relay-config.json", "subscription.yaml", "sing-box.json", "vless-links.txt"]:
                path = os.path.join(out, name)
                self.assertTrue(os.path.exists(path), name)
                self.assertEqual(stat.S_IMODE(os.stat(path).st_mode), 0o600)
            with open(os.path.join(out, "vless-links.txt"), encoding="utf-8") as f:
                links = f.read()
            self.assertIn("vless://11111111-1111-4111-8111-111111111111@relay.example.com:443", links)
            self.assertIn("path=%2Fws-us1", links)

    def _write_cfg(self):
        fd, path = tempfile.mkstemp(suffix=".json")
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(CFG, f)
        self.addCleanup(lambda: os.path.exists(path) and os.remove(path))
        return path


if __name__ == "__main__":
    unittest.main()
