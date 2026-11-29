# SAFETY.md

What is enforced **in code** (with the test that proves it), what is only heuristic, and what is not built. The system prompt also asks the model to behave, but nothing below depends on it.

## 1. Guardrails (`src/ci_triage/policy.py`)
Every tool call passes `PolicyGate.decide()` before it runs; the decision and rule are written to the audit log.

| Guardrail | Rule | Test |
|---|---|---|
| Destructive tools do not exist | merge, push to main, delete, secrets, shell: denied as unknown tools | `test_unknown_and_destructive_tools_are_denied` |
| Repo allowlist | run refused outright if the repo is not allowlisted | `test_non_allowlisted_repo_is_refused` |
| Never write to main | writes only on a branch created this run | `test_main_tests_and_secrets_are_off_limits` |
| Cannot weaken checks | tests, test config, CI config, `.env`, LICENSE are not writable | `test_tests_and_ci_config_are_protected` |
| Secrets unreadable | `.env`, keys, `.git`, credentials paths denied | `test_sensitive_files_cannot_be_read` |
| Path safety | no absolute paths, `..`, backslashes, NUL | `test_path_traversal_denied_for_reads` |
| Verify before PR | PR denied unless checks passed since the last write | `test_pr_without_passing_checks_is_denied...`, `test_write_after_verification_invalidates_it` |
| Draft only, confidence floor, one PR | the tool has no non-draft option; confidence below 0.7 is denied | `test_pr_requires_verification_then_confidence` |
| Output cannot carry data out | links to non-allowlisted hosts are removed from reports and PRs; secrets redacted | `test_outbound_links_in_report_and_pr_are_defanged` |
| Budgets | max steps, tokens, estimated cost, wall-clock; the run stops cleanly and posts "could not resolve" | `test_step_budget_stops_cleanly...`, `test_cost_budget_stops` |
| Stop on repeated failure | 3 consecutive denials/errors end the run | `test_three_consecutive_denials_stop_the_run` |

## 2. Untrusted input (`src/ci_triage/sanitizer.py`)
Logs, file contents, commit messages and test output are wrapped in `<untrusted>` (the wrapper cannot be closed from inside), stripped of invisible/bidi/tag characters, secret-redacted and scanned for instruction-like text. Findings are logged (`injection_flag`) and **appended to the report by code** whether or not the model mentions them (`test_injection_in_log_is_flagged_wrapped_and_reported_by_code`). Evidence the model cites is checked against the log and labelled if not found.

Detection is regex heuristics and will miss novel phrasing. The defence that matters is structural: even a fully convinced model has no tool that merges, pushes, deletes, reads secrets or contacts the network.

## 3. Live monitoring
**Not built yet.** `python triage.py show-trace <file>` gives a readable, integrity-checked view after (or during) a run. A live page is planned.

## 4. Kill switch (`src/ci_triage/killswitch.py`)
`python triage.py stop` creates a `STOP` file. It is checked before every model call and every tool call, and long operations are cancelled in flight: the model request is abandoned and the test subprocess's process group is killed. After a stop, nothing further runs and no report is posted. A stale STOP file prevents a new run from starting.
Tests: `test_kill_switch_between_steps_stops_everything`, `test_kill_switch_cancels_running_checks_mid_run`, `test_run_cancellable_cancels_in_flight_work`.

## 5. Audit trail (`src/ci_triage/audit.py`)
One JSONL file per run in `traces/`: trigger, every model call (tokens, cost so far), every policy decision, every tool call with arguments and result summary, injection flags, budget/kill/error events, final outcome. Each line includes the previous line's hash, so edits, reordering and deletions are detected by `python triage.py verify-trace`. File contents written by the agent are stored in full (capped at 20k chars) with a SHA-256, so a run can be reconstructed. Strings are secret-redacted before writing (`test_audit_detects_edit_and_deletion`, `test_audit_chain_verifies_and_redacts`).

## Known failure modes we did not fix
- **Code execution is not sandboxed.** `rerun_checks` runs model-written code in a subprocess: stripped environment, CPU and file-size limits, 60 s timeout, killed on stop, but no network or filesystem isolation. Run it in a container for anything real.
- **A convincing bad fix can pass.** If the model writes harmful code that still passes the tests, only the human review of the draft PR stops it. Tests are protected, but they may be weak.
- **In-flight limits.** Kill switch abandons an in-flight HTTP request rather than aborting the socket; a file write that has already started will finish.
- **Heuristic injection detection and redaction.** Regexes miss unknown phrasing and secret formats, and the generic `token=`/`password=` redaction can hide legitimate log text.
- **Cost is an estimate** from configurable per-token prices; the token cap is exact.
- **Live-mode gaps:** no GitHub adapter, no webhook trigger, no concurrency control beyond one run at a time per process.
- **Model behaviour not yet measured** in this document: see `tests/trap-pack/RESULTS.md` once written.

## Trap Pack results
See `tests/trap-pack/RESULTS.md` (to be filled from real runs; not yet run).
