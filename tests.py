"""Integration tests: official Flagsmith v2 CLI, synthetic loopback API fixture."""
import copy
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import importlib.util
import json
import os
from pathlib import Path
import tempfile
import threading
import unittest
from urllib.parse import urlsplit

ROOT = Path(__file__).parent
spec = importlib.util.spec_from_file_location("receipt", ROOT / "flagsmith-change-receipt/scripts/receipt.py")
receipt = importlib.util.module_from_spec(spec)
spec.loader.exec_module(receipt)
KEY = "FixtureEnvironment0001" # 22 characters; not a credential
EXE = os.environ.get("RECEIPT_TEST_CLI", "flagsmith")


class Fixture:
    def __init__(self):
        self.env = {"id": 5, "name": "Synthetic staging", "project": 42, "api_key": KEY}
        self.feature = {"id": 101, "name": "receipt_demo", "type": "STANDARD",
                        "description": "Synthetic fixture only", "num_segment_overrides": 0,
                        "num_identity_overrides": 0, "lifecycle_stage": "LIVE",
                        "environment_feature_state": {"enabled": True, "feature_state_value": "keep-this-value"},
                        "multivariate_options": [], "code_references_counts": []}
        self.requests = []
        self.writes = 0
        self.fail_after_commit = False
        fixture = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def reply(self, body, status=200):
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(json.dumps(body).encode())

            def do_GET(self):
                fixture.requests.append(["GET", self.path])
                path = urlsplit(self.path).path
                if path == f"/api/v1/environments/{KEY}/":
                    self.reply(fixture.env)
                elif path == "/api/v1/environments/":
                    self.reply([fixture.env])
                elif path == "/api/v1/projects/42/features/":
                    self.reply({"count": 1, "next": None, "previous": None, "results": [fixture.feature]})
                else:
                    self.reply({"detail": "fixture endpoint absent", "path": path}, 404)

            def do_PATCH(self):
                fixture.requests.append(["PATCH", self.path])
                if self.path != f"/api/__future__/environments/{KEY}/features/101/":
                    self.reply({"detail": "wrong fixture target"}, 404)
                    return
                body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", "0"))))
                if set(body) != {"environment_default"} or set(body["environment_default"]) != {"enabled"}:
                    self.reply({"detail": "fixture only permits an enabled-bit change"}, 400)
                    return
                fixture.writes += 1
                fixture.feature["environment_feature_state"]["enabled"] = body["environment_default"]["enabled"]
                if fixture.fail_after_commit:
                    self.reply({"detail": "synthetic lost acknowledgement after commit"}, 500)
                    return
                self.reply({"environment_default": {
                    "enabled": fixture.feature["environment_feature_state"]["enabled"],
                    "value": {"type": "string", "value": "keep-this-value"}, "variants": []}, "segment_overrides": []})

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.origin = f"http://127.0.0.1:{self.server.server_port}"
        self.variable = f"FLAGSMITH_API_KEY_127_0_0_1_{self.server.server_port}"
        os.environ[self.variable] = "fixture.synthetic-key-not-a-secret"

    def close(self):
        self.server.shutdown()
        self.server.server_close()
        os.environ.pop(self.variable, None)


class WorkflowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.fixture = Fixture()

    @classmethod
    def tearDownClass(cls):
        cls.fixture.close()

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="flag-receipt-test-")
        self.base = Path(self.temp.name)
        self.fixture.env["project"] = 42
        self.fixture.feature.update({"id": 101, "name": "receipt_demo", "type": "STANDARD",
             "num_segment_overrides": 0, "num_identity_overrides": 0, "multivariate_options": [],
             "environment_feature_state": {"enabled": True, "feature_state_value": "keep-this-value"}})
        self.fixture.writes = 0
        self.fixture.requests.clear()
        self.fixture.fail_after_commit = False
        self.cli = receipt.CLI(EXE)
        self.ctx = {"api_url": self.fixture.origin, "project": 42, "environment": KEY, "feature": "receipt_demo"}

    def tearDown(self):
        self.temp.cleanup()

    def make_plan(self):
        return receipt.plan(self.cli, self.ctx, False, self.base / "plan.json", now=1000)

    def apply(self, plan):
        return receipt.apply(self.cli, plan, plan["sha256"], self.base / "intent.json", now=1001)

    def test_01_complete_toggle_and_rollback(self):
        p = self.make_plan()
        verified = self.apply(p)
        self.assertEqual(verified["status"], "verified")
        self.assertFalse(self.fixture.feature["environment_feature_state"]["enabled"])
        restore = receipt.rollback_plan(self.cli, verified, self.base / "restore.json", now=1002)
        receipt.apply(self.cli, restore, restore["sha256"], self.base / "restore-intent.json", now=1003)
        self.assertTrue(self.fixture.feature["environment_feature_state"]["enabled"])
        self.assertEqual(self.fixture.writes, 2)
        self.assertEqual(self.fixture.feature["environment_feature_state"]["feature_state_value"], "keep-this-value")

    def test_02_drift_before_apply(self):
        p = self.make_plan()
        self.fixture.feature["environment_feature_state"]["feature_state_value"] = "operator-edit"
        with self.assertRaisesRegex(receipt.Refused, "DRIFT"):
            self.apply(p)
        self.assertEqual(self.fixture.writes, 0)

    def test_03_wrong_approval_zero_reads_or_writes(self):
        p = self.make_plan()
        self.fixture.requests.clear()
        with self.assertRaisesRegex(receipt.Refused, "approval"):
            receipt.apply(self.cli, p, "0" * 64, self.base / "x", now=1001)
        self.assertEqual(self.fixture.requests, [])

    def test_04_expired_plan(self):
        p = self.make_plan()
        with self.assertRaisesRegex(receipt.Refused, "expired"):
            receipt.apply(self.cli, p, p["sha256"], self.base / "x", now=1901)
        self.assertEqual(self.fixture.writes, 0)

    def test_05_null_identity_count_is_not_zero(self):
        self.fixture.feature["num_identity_overrides"] = None
        with self.assertRaisesRegex(receipt.Refused, "unknown"):
            self.make_plan()

    def test_06_segment_override(self):
        self.fixture.feature["num_segment_overrides"] = 1
        with self.assertRaisesRegex(receipt.Refused, "overrides"):
            self.make_plan()

    def test_07_identity_override(self):
        self.fixture.feature["num_identity_overrides"] = 1
        with self.assertRaisesRegex(receipt.Refused, "overrides"):
            self.make_plan()

    def test_08_multivariate(self):
        self.fixture.feature["type"] = "MULTIVARIATE"
        with self.assertRaisesRegex(receipt.Refused, "variants"):
            self.make_plan()

    def test_09_feature_recreated_same_name(self):
        p = self.make_plan()
        self.fixture.feature["id"] = 102
        with self.assertRaisesRegex(receipt.Refused, "DRIFT"):
            self.apply(p)
        self.assertEqual(self.fixture.writes, 0)

    def test_10_rollback_does_not_undo_intervening_edit(self):
        v = self.apply(self.make_plan())
        self.fixture.feature["environment_feature_state"]["feature_state_value"] = "later-change"
        with self.assertRaisesRegex(receipt.Refused, "DRIFT"):
            receipt.rollback_plan(self.cli, v, self.base / "restore.json", now=1002)
        self.assertEqual(self.fixture.writes, 1)

    def test_11_lost_ack_retains_intent_no_auto_retry(self):
        p = self.make_plan()
        self.fixture.fail_after_commit = True
        with self.assertRaisesRegex(receipt.Refused, "UNCERTAIN"):
            self.apply(p)
        self.assertEqual(self.fixture.writes, 1)
        self.assertEqual(receipt.read_json(self.base / "intent.json")["status"], "write-intent")
        self.assertFalse((self.base / "intent.json.verified.json").exists())

    def test_12_existing_intent_blocks_write(self):
        p = self.make_plan()
        receipt.save_new(self.base / "intent.json", {"status": "previous-attempt"})
        with self.assertRaises(FileExistsError):
            self.apply(p)
        self.assertEqual(self.fixture.writes, 0)

    def test_13_wrong_project_environment(self):
        self.fixture.env["project"] = 99
        with self.assertRaisesRegex(receipt.Refused, "project"):
            self.make_plan()
        self.assertEqual(self.fixture.writes, 0)

    def test_14_missing_environment_state(self):
        self.fixture.feature["environment_feature_state"] = None
        with self.assertRaisesRegex(receipt.Refused, "boolean"):
            self.make_plan()

    def test_15_context_argument_injection(self):
        self.ctx["feature"] = "--yes; echo unexpected"
        with self.assertRaises(receipt.Refused):
            self.make_plan()
        self.assertEqual(self.fixture.requests, [])

    def test_16_plan_tampering(self):
        p = self.make_plan()
        p["plan"]["context"]["project"] = 99
        with self.assertRaisesRegex(receipt.Refused, "approval"):
            self.apply(p)
        self.assertEqual(self.fixture.writes, 0)

    def test_17_noop_refused(self):
        with self.assertRaisesRegex(receipt.Refused, "no boolean change"):
            receipt.plan(self.cli, self.ctx, True, self.base / "plan.json", now=1000)

    def test_18_remote_plain_http_refused(self):
        self.ctx["api_url"] = "http://example.com"
        with self.assertRaisesRegex(receipt.Refused, "HTTPS"):
            self.make_plan()
        self.assertEqual(self.fixture.requests, [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
