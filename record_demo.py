"""Capture actual CLI workflow outputs; no live cloud service or credentials."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from tests import Fixture, KEY, EXE

ROOT = Path(__file__).parent
SCRIPT = ROOT / "flagsmith-change-receipt/scripts/receipt.py"


def record():
    fixture = Fixture()
    scenes = []
    with tempfile.TemporaryDirectory(prefix="flag-receipt-demo-") as directory:
        working = Path(directory)
        def run(title, explanation, command, expected=0):
            proc = subprocess.run([sys.executable, str(SCRIPT), "--cli", EXE, *command],
                                  capture_output=True, text=True, encoding="utf-8", cwd=working)
            if proc.returncode != expected:
                raise RuntimeError(proc.stderr)
            raw = proc.stdout or proc.stderr
            scenes.append({"title": title, "explanation": explanation, "command": command,
                           "exit_code": proc.returncode, "output": json.loads(raw),
                           "patches_total": fixture.writes})
        common = ["--project", "42", "--environment", KEY, "--feature", "receipt_demo", "--api-url", fixture.origin]
        try:
            run("01 / Review before changing", "A real Flagsmith CLI reads a synthetic staging flag. The plan expires after 15 minutes.",
                ["plan", *common, "--to", "off", "--out", "change.json"])
            plan = json.loads((working / "change.json").read_text())
            run("02 / Wrong approval is refused", "An approval hash for another plan cannot authorize this change. No PATCH request.",
                ["apply", "change.json", "--approved-sha256", "0" * 64, "--receipt", "wrong.intent"], 2)
            run("03 / Apply and read back", "The demo harness approves this synthetic change. One write, then an independent server read.",
                ["apply", "change.json", "--approved-sha256", plan["sha256"], "--receipt", "change.intent"])
            fixture.feature["environment_feature_state"]["feature_state_value"] = "intervening-operator-edit"
            run("04 / Preserve an operator's edit", "The fixture simulates a later edit. Restoring an old receipt must not overwrite it.",
                ["rollback-plan", "change.intent.verified.json", "--out", "refused-restore.json"], 2)
            fixture.feature["environment_feature_state"]["feature_state_value"] = "keep-this-value"
            run("05 / Prepare a reviewed restore", "For the next scenario, the fixture is reset to the verified post-state. Rollback is a new plan.",
                ["rollback-plan", "change.intent.verified.json", "--out", "restore.json"])
            restore = json.loads((working / "restore.json").read_text())
            run("06 / Restore and verify", "A second synthetic approval restores only the enabled bit. The flag value remains unchanged.",
                ["apply", "restore.json", "--approved-sha256", restore["sha256"], "--receipt", "restore.intent"])
            fixture.feature["num_identity_overrides"] = None
            run("07 / Unknown is not zero", "The raw API preserves an unknown override count. The workflow refuses to claim a global kill switch.",
                ["plan", *common, "--to", "off", "--out", "unknown.json"], 2)
            evidence = {"scope": "Official Flagsmith CLI v2.0.0 against a local synthetic API fixture. Not a deployed Flagsmith instance.",
                        "scenes": scenes, "http_requests": fixture.requests,
                        "patch_count": fixture.writes, "model_token_count": None,
                        "token_note": "No isolated model-token telemetry. CLI stdout byte counts are not model token counts."}
            (ROOT / "demo-run.json").write_text(json.dumps(evidence, indent=2) + "\n", encoding="utf-8")
            print(json.dumps({"scenes": len(scenes), "actual_patch_requests": fixture.writes,
                              "output": str(ROOT / "demo-run.json")}))
        finally:
            fixture.close()


if __name__ == "__main__":
    record()
