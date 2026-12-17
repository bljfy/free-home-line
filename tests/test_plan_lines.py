import json
import os
import stat
import sys
import tempfile
import unittest
import uuid

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
import plan_lines
import health


def load(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


class PlanLinesTests(unittest.TestCase):
    def test_plan_creates_four_lines(self):
        with tempfile.TemporaryDirectory() as tmp:
            result = plan_lines.plan(tmp)
            self.assertEqual([l["id"] for l in result["lines"]], ["ph1", "jp1", "us1", "sg1"])
            accounts = load(result["accounts"])
            self.assertEqual([a["country"] for a in accounts], ["PH", "JP", "US", "SG"])
            self.assertEqual(accounts[0]["creds"], "creds-ph.json")
            self.assertEqual(accounts[0]["suffix"], "-ph1")
            deployment = load(result["deployment"])
            self.assertEqual(deployment["relay_host"], "your-relay.example.com")
            for line in deployment["lines"]:
                uuid.UUID(line["uuid"])
                self.assertEqual(line["path"], f"/ws-{line['id']}")
                self.assertEqual(line["tier"], "qualified")
            for path in (result["accounts"], result["deployment"]):
                self.assertEqual(stat.S_IMODE(os.stat(path).st_mode), 0o600)

    def test_plan_preserves_existing_values(self):
        with tempfile.TemporaryDirectory() as tmp:
            first = plan_lines.plan(tmp)
            deployment = load(first["deployment"])
            keep_uuid = deployment["lines"][0]["uuid"]
            deployment["relay_host"] = "notes-sync.onrender.com"
            deployment["lines"][0]["ur_host"] = "token.edge.example.com"
            deployment["lines"][0]["tier"] = "treasure"
            with open(first["deployment"], "w", encoding="utf-8") as f:
                json.dump(deployment, f)
            plan_lines.plan(tmp)
            again = load(first["deployment"])
            self.assertEqual(again["relay_host"], "notes-sync.onrender.com")
            self.assertEqual(again["lines"][0]["uuid"], keep_uuid)
            self.assertEqual(again["lines"][0]["ur_host"], "token.edge.example.com")
            self.assertEqual(again["lines"][0]["tier"], "treasure")

    def test_health_loads_accounts_json(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "accounts.json")
            with open(path, "w", encoding="utf-8") as f:
                json.dump([{"label": "ph1", "creds": "creds-ph.json",
                            "state": "health-state-ph1.json", "suffix": "-ph1",
                            "country": "PH"}], f)
            accounts = health.load_accounts(path)
            self.assertEqual(len(accounts), 1)
            self.assertEqual(accounts[0]["country"], "PH")
            self.assertTrue(accounts[0]["creds"].endswith("creds-ph.json"))
            self.assertTrue(health.acct_results_path(accounts[0]).endswith(
                "screen-results-ph-creds-ph.json"))

    def test_health_defaults_without_accounts_json(self):
        accounts = health.load_accounts("/nonexistent/accounts.json")
        self.assertEqual(len(accounts), 5)
        self.assertEqual(accounts[0]["label"], "主号")


if __name__ == "__main__":
    unittest.main()
