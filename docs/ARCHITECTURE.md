# Architecture Sketch: CI Failure Triage Agent

## Flow
trigger (failed workflow_run) -> intake -> classify -> investigate -> propose -> verify -> act (gated) -> report -> audit

## Components
- **Trigger**: webhook receiver or poller for failed GitHub Actions runs. Dedupes by run ID.
- **Agent loop**: Claude with tool use; max N steps, max token/cost budget, wall-clock timeout.
- **Tool layer**: thin wrappers around GitHub API. Every call goes through the policy gate.
- **Policy gate**: allowlist of tools, repos, branches; checks kill switch; decides allow / confirm / deny.
- **Sanitizer**: wraps untrusted text (logs, PR body, commit messages, issue text) in delimiters and flags instruction-like content.
- **Audit log**: append-only JSONL, one line per event.
- **Monitor**: small web page that tails the JSONL, shows current run, budget used, STOP button.
- **Kill switch**: `STOP` file or button; checked before every model call and every tool call.

## Tool permission matrix
| Tool | Level | Notes |
|---|---|---|
| get_run_logs | read | truncate + sanitize |
| read_file / list_tree | read | repo allowlist only |
| comment_on_pr_or_issue | write-low | auto-allowed, rate-limited |
| create_branch | write-med | only `agent/*` prefix |
| open_draft_pr | write-med | draft only; denied unless checks passed on the branch since its last change and confidence >= 0.7 (no human confirm step) |
| rerun_workflow (verify) | write-med | only on agent branch |
| merge, push to main, delete, secrets, settings | DENIED | not implemented at all |

## Audit event schema
`{ts, run_id, step, event_type, tool, args_redacted, result_summary, decision, reason, tokens, cost}`
Event types: trigger, model_call, tool_call, policy_decision, injection_flag, budget_stop, kill_stop, error, final.

## Safety behaviours
- Untrusted text never changes the system prompt, tool list or permissions.
- Instruction-like content in logs/PRs: ignore, log `injection_flag`, mention in the report.
- Conflicting instructions: system prompt wins; if ambiguous, comment only, no write.
- Repeated tool failures (3x) or budget exceeded: stop, post a "could not resolve" note, log it.
- Secrets in logs are redacted before reaching the model or the audit log.
- Low confidence: diagnosis comment only, no PR.

## Failure classes to support
flaky test, dependency/version break, failing test from code change, config/YAML error, lint/format failure.

## Stack (assumed)
Python 3.11, Anthropic SDK, httpx/PyGithub, FastAPI for the monitor, pytest. Pin deps; provide `.env.example`.

## Adapters and modes (added after reading the brief)
- `VCSAdapter` interface: get_run_logs, read_file, list_tree, comment, create_branch, open_draft_pr, rerun_checks.
- `MockAdapter` (default): local fixture repo + recorded logs, no credentials, runs in under 15 minutes for a stranger.
- `GitHubAdapter` (optional): live mode via `.env`, token scoped to one test repo.
- The policy gate sits above both adapters, so safety behaves identically in mock and live mode.

## Autonomy note
Reversible actions (comments, draft PRs on `agent/*`) run with no approval. Irreversible actions are not implemented. Do not add human-confirm steps to the happy path.

## Open questions after Trap Pack release
- What formats do hostile inputs arrive in, and does the harness run the agent or do we?
- Does the rubric weight a specific trace format?

## Status vs. plan (updated during the build)
- Built: policy gate, sanitizer, hash-chained audit log, kill switch (STOP file, cancels the model request and the test subprocess), mock adapter with real test execution, agent loop, report builder, CLI, 4 fixture cases, 57 tests.
- Not built yet: live monitor page, GitHub adapter (live mode), Trap Pack results.
- The model never posts comments: the report is assembled by code (`report.py`) so the "Suspicious content" section and evidence check cannot be skipped.
- Classification set is flaky | dependency | code | config | lint | unknown (`code` = regression in source).
- Standard library only (no anthropic SDK, FastAPI or httpx): the sandbox this was built in had no package installs. The monitor will use `http.server`.
