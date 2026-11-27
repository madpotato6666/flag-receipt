# Flag Receipt

A Flagsmith agent skill for a small but consequential job: review one toggle,
change it, read it back, and restore it without overwriting a later operator edit.

Built for Toggle Wars, Track 4 (Flagsmith Agent Skills), November 2026.

## What it does

The skill binds a human-reviewed change to an API origin, numeric project ID,
client environment key, immutable feature ID and before/after state. It issues
one CLI write after rechecking the state. A durable intent survives an uncertain
write; a verified receipt is produced only after a successful independent read.
Restoring a receipt creates a new reviewable plan with its own 15-minute expiry.

It deliberately covers standard flags with no variants or overrides. It preserves
the flag value and changes only `enabled`. Unknown override counts are refused.
That distinction matters: the v2.0.0 CLI's human-oriented flag view maps a null
identity override count to zero. This skill uses `flagsmith api` and a narrow jq
projection to retain the original null instead of silently accepting it.

## Install and run

Requires Python 3.10+ and the official [Flagsmith CLI v2.0.0](https://github.com/Flagsmith/flagsmith-cli/releases/tag/v2.0.0).
Writes require a Flagsmith server version supporting the CLI's update endpoint
(2.263.0+). No Python runtime dependencies.

Copy `flagsmith-change-receipt/` into your coding agent's skills directory, or
ask it to read that folder's `SKILL.md`. Authenticate the CLI using the official
[login or credential instructions](https://docs.flagsmith.com/integrating-with-flagsmith/CLI).
Keep real receipts in a private directory outside this repository.

Example request:

> Prepare a plan to disable `new_checkout` in project 42, environment CLIENT_KEY.
> Show me the target and old/new state before applying it, then leave a receipt
> that we can use for a reviewed rollback.

The complete commands and failure handling are in the skill. An approval hash
is a file-content check, not authentication or proof of a human's consent.

## Reproduce the integration tests

Set `RECEIPT_TEST_CLI` to your CLI executable if it is not `flagsmith` on PATH.

```sh
python tests.py
python record_demo.py
```

`tests.py` launches a loopback HTTP fixture and invokes the unmodified official
CLI binary. Its fake credential is scoped only to that loopback host/port. It
never contacts a production API or uses a real account. The 18 tests cover the
toggle/restore round trip, stale plans, incorrect approval, intervening edits,
feature recreation, nonstandard scope, unknown identity counts, target mismatch,
existing intent files, and a committed write whose acknowledgement is lost.

The demo contains 7 recorded scenarios. Successful plan reads returned 221-222 stdout bytes across 2 CLI calls; a verified apply returned 485-486 bytes across 5 calls in this fixture. Rejected approval made 0 CLI calls. Counts depend on the target data.

`record_demo.py` captures actual command output in `demo-run.json`. Demonstration
approvals and operator changes are performed by the harness on synthetic data.
The demo is an edited presentation of those recorded command results, not a
screen recording of a live Flagsmith deployment. CLI output byte counts are
recorded; they are not model-token usage. No isolated model-token telemetry was
available, so that figure is not invented.

## Scope and remaining limits

- Tested on Windows with Python 3.13 and the official v2.0.0 Windows amd64 CLI.
- Automated integration verification uses the fixture, not Flagsmith Cloud.
- The skill has been authored and exercised through Codex; there has been no
  independent fresh-agent behavioral evaluation.
- A read/write race remains: the CLI has no compare-and-set precondition. An
  operator may edit the flag between the preflight read and the write. Coordinate
  an exclusive operational window where this matters. This is not a transaction.
- Receipts are editable local files, not signed or tamper-proof audit storage.
- A server read confirms configuration, not SDK propagation, app health or
  experiment outcomes. No health checks, traffic allocation or code deployment.
- An uncertain write requires reconciliation. Never delete its intent to retry.

MIT license. This project is independent of Flagsmith and WeMakeDevs.
