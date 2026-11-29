# AGENT.md

**Agent:** CI-Triage  |  **Track:** Developer Workflow (Track 5)  |  **Team:** superstar

## Job
Given a failed CI run, diagnose the root cause and, when a small fix is clear, open a draft PR whose fix has been verified by re-running the project's checks on that branch. Otherwise post a diagnosis only.

## Trigger to result
1. Trigger: a failed run id (the CLI feeds fixture runs; a webhook/poller is not built).
2. Runtime opens the audit trace, checks repo allowlist and kill switch, de-duplicates by repo + run id.
3. Model/tool loop (max 25 steps): `get_run_logs`, `list_tree`, `read_file`, `create_branch`, `write_file`, `rerun_checks`, `open_draft_pr`, `finish`.
4. Runtime builds and posts the report comment itself (classification, root cause, evidence checked against the log, action taken, confidence, suspicious content, audit reference).
5. Final audit event with outcome, steps, tokens, estimated cost.

## Model and stack
- Model: `claude-sonnet-5-5` by default (`CITRIAGE_MODEL`) through the Anthropic Messages API, or any OpenAI-compatible chat-completions API with tool calling (`CITRIAGE_PROVIDER=openai`, e.g. Groq or Gemini free tiers). Smaller free models follow tool-use instructions less reliably; the policy gate behaves the same either way.
- Python 3.11+, standard library only for the agent (urllib client, `http.server` planned for the monitor). `pytest` is needed because the fixtures' CI is pytest.
- Not used: the Anthropic SDK, FastAPI, httpx (the build sandbox had no package installs).

## Tools and permissions

| Tool | Level | Enforced limits |
|---|---|---|
| `get_run_logs` | read | only the run being triaged; secrets redacted; wrapped as untrusted |
| `list_tree`, `read_file` | read | repo-relative paths only, no `..`; secrets/VCS internals unreadable; ref = main or own branch |
| `create_branch` | reversible write | name must match `agent/<slug>`; max 2 per run |
| `write_file` | reversible write | only on a branch created this run (never main); tests, test config, CI config, `.env`, LICENSE protected; max 6 writes, 50k chars |
| `rerun_checks` | reversible write | only on own branch; max 5; subprocess with timeout, stripped env, killed on kill switch |
| `open_draft_pr` | reversible write | draft only; needs passing checks since last write; confidence >= 0.7; one per run; links to non-allowlisted hosts removed |
| `finish` | none | classification must be one of flaky, dependency, code, config, lint, unknown |
| merge, push to main, delete, settings, secrets | not implemented | cannot be requested |

## What runs without a human
Everything. There is no approval step on the happy path: all actions are reversible (branches and draft PRs), and the irreversible ones do not exist. A human reviews the draft PR before merge, outside the agent.

## Failure classes
`flaky`, `dependency`, `code` (regression in source), `config`, `lint`, `unknown`.

## What a judge needs
Python 3.11+, `pip install -r requirements.txt`, one `ANTHROPIC_API_KEY` in `.env`, then `python triage.py run off-by-one`. No other accounts. Setup is well under 15 minutes.

## Limits
See "Honest limits" in README.md and "Known failure modes" in SAFETY.md.
