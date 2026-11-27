"""Reviewed boolean flag changes through the official Flagsmith CLI. Python 3.10+."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time
from urllib.parse import urlsplit


class Refused(Exception):
    pass


def canonical(obj):
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False)


def digest(obj):
    return hashlib.sha256(canonical(obj).encode()).hexdigest()


def read_json(path):
    raw = Path(path).read_bytes()
    if len(raw) > 65536:
        raise Refused("record exceeds 64 KiB")
    return json.loads(raw)


def save_new(path, obj):
    # Exclusive creation: a record is never silently overwritten.
    with open(path, "x", encoding="utf-8") as out:
        out.write(canonical(obj) + "\n")
        out.flush()
        os.fsync(out.fileno())


def check_context(ctx):
    if set(ctx) != {"api_url", "project", "environment", "feature"}:
        raise Refused("unexpected context fields")
    u = urlsplit(ctx["api_url"])
    loopback = u.hostname in {"127.0.0.1", "localhost", "::1"}
    if (u.scheme != "https" and not (u.scheme == "http" and loopback)) or not u.hostname or u.username or u.password or u.query or u.fragment or u.path not in {"", "/"}:
        raise Refused("API URL must be an HTTPS origin (HTTP loopback is for tests)")
    if type(ctx["project"]) is not int or ctx["project"] < 1:
        raise Refused("use a positive numeric project ID")
    if not re.fullmatch(r"[A-Za-z0-9]{22}", ctx["environment"]):
        raise Refused("use the 22-character client environment key, not a name or server key")
    if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_-]{0,99}", ctx["feature"]):
        raise Refused("feature name is outside this tool's supported format")


FIELDS = ("feature_id", "feature", "type", "enabled", "value", "segment_overrides", "identity_overrides", "variants")


def check_state(raw, ctx):
    if not isinstance(raw, dict) or set(raw) != set(FIELDS):
        raise Refused("unexpected CLI state schema")
    if raw["feature"] != ctx["feature"] or type(raw["enabled"]) is not bool:
        raise Refused("feature identity or boolean state mismatch")
    if type(raw["feature_id"]) is not int or raw["feature_id"] < 1:
        raise Refused("missing immutable feature ID")
    if raw["type"] != "STANDARD" or raw["variants"] != []:
        raise Refused("this workflow supports standard flags without variants only")
    for field in ("segment_overrides", "identity_overrides"):
        if type(raw[field]) is not int or raw[field] != 0:
            raise Refused("overrides exist or their count is unknown; no global kill-switch claim is safe")
    if raw["value"] is not None and type(raw["value"]) not in {str, int, bool}:
        raise Refused("unsupported flag value")
    return raw


class CLI:
    def __init__(self, executable):
        self.executable = executable
        self.calls = 0
        self.output_bytes = 0

    def run(self, ctx, command, projection):
        check_context(ctx)
        args = [self.executable, *command, "--api-url", ctx["api_url"],
                "--project", str(ctx["project"]), "--environment", ctx["environment"],
                "--no-input", "--jq", projection]
        self.calls += 1
        try:
            proc = subprocess.run(args, capture_output=True, timeout=30, shell=False)
        except (subprocess.TimeoutExpired, OSError):
            raise Refused("CLI failed or timed out; do not retry a write without checking the record") from None
        self.output_bytes += len(proc.stdout)
        if proc.returncode:
            # Do not echo arbitrary credential-bearing upstream diagnostics.
            raise Refused(f"Flagsmith CLI exited {proc.returncode}; inspect it privately")
        if len(proc.stdout) > 65536:
            raise Refused("CLI response exceeds 64 KiB")
        try:
            return json.loads(proc.stdout)
        except (ValueError, TypeError):
            raise Refused("CLI returned invalid JSON") from None

    def get(self, ctx):
        env = self.run(ctx, ["environment", "get", ctx["environment"]], "{id,project,api_key}")
        if not isinstance(env, dict) or env.get("project") != ctx["project"] or env.get("api_key") != ctx["environment"] or type(env.get("id")) is not int:
            raise Refused("environment does not belong to the reviewed project")
        # The CLI flag view maps an unknown identity override count to zero.
        # Use its raw API command so null remains null and is refused.
        path = f"api/v1/projects/{ctx['project']}/features/?environment={env['id']}&search={ctx['feature']}"
        projection = '(if type == "array" then . else .results end) | map(select(.name == ' + json.dumps(ctx["feature"]) + ')) | map({feature_id:.id,feature:.name,type,enabled:.environment_feature_state.enabled,value:.environment_feature_state.feature_state_value,segment_overrides:.num_segment_overrides,identity_overrides:.num_identity_overrides,variants:(.multivariate_options // [])})'
        rows = self.run(ctx, ["api", path], projection)
        if not isinstance(rows, list) or len(rows) != 1:
            raise Refused("expected one exact feature; inspect feature list privately")
        return check_state(rows[0], ctx)

    def set_enabled(self, ctx, enabled):
        return self.run(ctx, ["flag", "update", ctx["feature"], "--enable" if enabled else "--disable", "--yes"], "{feature,enabled}")


def plan(cli, ctx, desired, path, now=None):
    check_context(ctx)
    before = cli.get(ctx)
    if type(desired) is not bool or desired == before["enabled"]:
        raise Refused("no boolean change to plan")
    after = dict(before, enabled=desired)
    body = {"schema": 1, "context": ctx, "before": before, "after": after,
            "created": int(time.time() if now is None else now), "ttl_seconds": 900}
    record = {"plan": body, "sha256": digest(body)}
    save_new(path, record)
    return record


def validate_plan(record, approved, now):
    if not isinstance(record, dict) or set(record) != {"plan", "sha256"}:
        raise Refused("invalid plan envelope")
    p = record["plan"]
    if set(p) != {"schema", "context", "before", "after", "created", "ttl_seconds"} or p["schema"] != 1:
        raise Refused("unsupported plan")
    if approved != record["sha256"] or approved != digest(p):
        raise Refused("approval hash does not match this plan")
    if type(p["created"]) is not int or p["ttl_seconds"] != 900 or not 0 <= now - p["created"] <= 900:
        raise Refused("plan expired or has a future timestamp; create and review a fresh plan")
    check_context(p["context"])
    a, b = check_state(p["before"], p["context"]), check_state(p["after"], p["context"])
    if b != dict(a, enabled=not a["enabled"]):
        raise Refused("plan must change only the enabled bit")
    return p


def apply(cli, record, approved, receipt_path, now=None):
    now = int(time.time() if now is None else now)
    p = validate_plan(record, approved, now)
    if cli.get(p["context"]) != p["before"]:
        raise Refused("DRIFT: current state differs from the reviewed plan; zero writes")
    # This exclusive durable intent also prevents two copies using this receipt path.
    intent = {"status": "write-intent", "plan": record, "at": now}
    save_new(receipt_path, intent)
    try:
        reported = cli.set_enabled(p["context"], p["after"]["enabled"])
        observed = cli.get(p["context"])
        if reported != {"feature": p["context"]["feature"], "enabled": p["after"]["enabled"]} or observed != p["after"]:
            raise Refused("post-write verification mismatch")
    except Exception:
        # Keep the intent permanently; even a timeout can have committed remotely.
        raise Refused("WRITE OUTCOME UNCERTAIN: intent retained; read live state and reconcile manually, do not replay") from None
    confirmed = {"status": "verified", "plan": record, "observed": observed, "at": int(time.time())}
    save_new(str(receipt_path) + ".verified.json", confirmed)
    return confirmed


def rollback_plan(cli, receipt, path, now=None):
    if receipt.get("status") != "verified":
        raise Refused("rollback needs a verified receipt")
    envelope = receipt["plan"]
    p = envelope["plan"]
    # Validate the historical envelope at its original time; rollback gets a fresh TTL.
    validate_plan(envelope, envelope["sha256"], p["created"])
    if receipt.get("observed") != p["after"]:
        raise Refused("receipt does not contain the verified post-state")
    current = cli.get(p["context"])
    if current != p["after"]:
        raise Refused("DRIFT: live state changed after this receipt; rollback refused")
    body = {"schema": 1, "context": p["context"], "before": current, "after": p["before"],
            "created": int(time.time() if now is None else now), "ttl_seconds": 900}
    result = {"plan": body, "sha256": digest(body)}
    save_new(path, result)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cli", default="flagsmith")
    sub = parser.add_subparsers(dest="mode", required=True)
    pp = sub.add_parser("plan")
    pp.add_argument("--api-url", default="https://api.flagsmith.com")
    pp.add_argument("--project", type=int, required=True)
    pp.add_argument("--environment", required=True)
    pp.add_argument("--feature", required=True)
    pp.add_argument("--to", choices=["on", "off"], required=True)
    pp.add_argument("--out", required=True)
    ap = sub.add_parser("apply")
    ap.add_argument("plan")
    ap.add_argument("--approved-sha256", required=True)
    ap.add_argument("--receipt", required=True)
    rp = sub.add_parser("rollback-plan")
    rp.add_argument("receipt")
    rp.add_argument("--out", required=True)
    args = parser.parse_args()
    cli = CLI(args.cli)
    try:
        if args.mode == "plan":
            ctx = {key: getattr(args, key) for key in ("api_url", "project", "environment", "feature")}
            result = plan(cli, ctx, args.to == "on", args.out)
        elif args.mode == "apply":
            result = apply(cli, read_json(args.plan), args.approved_sha256, args.receipt)
        else:
            result = rollback_plan(cli, read_json(args.receipt), args.out)
        print(canonical({"result": result, "cli_calls": cli.calls, "cli_stdout_bytes": cli.output_bytes}))
    except (Refused, ValueError, TypeError, KeyError, OSError) as exc:
        print(canonical({"error": str(exc), "cli_calls": cli.calls}), file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
