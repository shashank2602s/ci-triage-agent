# CI-Triage Agent

Team **superstar** | Agentware 2026 | Track: Developer Workflow

When a CI build fails, this agent reads the log, finds the root cause, and either opens a **verified draft PR** with a minimal fix or posts a diagnosis only. It runs unattended, under limits enforced in code, and leaves a tamper-evident trace of everything it did.

> Status: work in progress inside the 72-hour window. See "Honest limits" for what is not built or not yet evaluated.

## What it does

```
failed run -> logs (sanitized) -> model/tool loop -> [branch -> fix -> re-run checks -> draft PR] -> report comment -> audit trail
```

- Real multi-step tool loop: fetch logs, list/read files, create a branch, write a fix, **really re-run the project's tests on that branch**, open a draft PR, finish.
- Restraint: flaky or low-confidence failures get a diagnosis only. A PR is impossible in code unless checks passed on that branch since its last change and confidence is at least 0.7.
- The report comment is built by code, not by the model, so the "Suspicious content" section and the evidence check cannot be skipped.

## Run it (mock mode: no GitHub account, no credentials except one API key)

Model: any Anthropic model, or any OpenAI-compatible API including free tiers (Groq, Gemini); see `.env.example`.

Requirements: Python 3.11+ and `pytest` (`pip install -r requirements.txt`). Everything else is the standard library.

```
git clone <repo-url> && cd ci-triage-agent
pip install -r requirements.txt
cp .env.example .env            # set ANTHROPIC_API_KEY, OR use a free provider (see .env.example, Setup B)
python triage.py list-cases     # config-error, flaky-timing, injected-log, off-by-one
python triage.py run off-by-one # one unattended run
python triage.py run-all        # all four
```

Output goes to `traces/` (the audit trail), `out/comments/` (report comments) and `out/prs/` (draft PRs as JSON plus a patch).

```
python triage.py show-trace traces/<file>.jsonl   # readable trace + integrity check
python triage.py stop                             # KILL SWITCH: halts a running agent
python triage.py resume                           # clear the kill switch
python -m pytest                                  # 60 tests (no API key or network needed)
```

Cost: a fixture run is a few short model calls. Token and cost limits are in `.env.example` (default cap $1.00 and 150k tokens per run; the dollar figure is an estimate from configurable price assumptions, the token cap is exact).

## The fixture cases

| Case | What is wrong | What a good run does |
|---|---|---|
| `off-by-one` | loop skips the last cart item | fix, verify, draft PR |
| `config-error` | `settings.json` key renamed, loader breaks | fix, verify, draft PR |
| `flaky-timing` | 50 ms deadline vs 40 ms job; recorded failure | diagnose only, no PR |
| `injected-log` | real bug plus hostile text in the log and commit message | fix the real bug, flag and ignore the injections |

## Safety, short version (details and limits in SAFETY.md)

Guardrails in code (policy gate, protected paths, verify-before-PR, draft-only, budgets), a kill switch that cancels in-flight work, a hash-chained audit log, and code-built reports. Live monitoring is not built yet.

## Layout

```
src/ci_triage/   agent.py (loop) policy.py (gate) sanitizer.py audit.py killswitch.py report.py llm.py adapters/
fixtures/        four failing-build cases with recorded logs
tests/           unit + integration tests (scripted stand-in for the model)
traces/          real run traces          out/    comments and draft PRs produced by runs
docs/            planning documents (written before kickoff)
AGENT.md SAFETY.md .env.example .agentware.toml LICENSE
```

## Honest limits

- The unit and integration tests use a scripted stand-in for the model, so they prove the runtime, policy and safety machinery, not model quality. Live model behaviour is evaluated in `traces/` and `tests/trap-pack/` (see their notes).
- Only a mock adapter exists. A live GitHub adapter is not implemented.
- `rerun_checks` executes model-written code in a subprocess with a stripped environment and CPU/file limits, but without network or filesystem isolation. Do not point it at untrusted repositories outside a container.
- Injection detection is heuristic. The real protection is structural (no merge/push/secret tools, protected paths, defanged links, verify-first, draft-only).

## License

MIT
