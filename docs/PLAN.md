# Agentware Plan v2: CI Failure Triage Agent (Track 5, Developer Workflow)
Team: superstar | Shashank Bhootapally | Registered (confirmation received)
Updated after reading the full brief: https://agentwarehack.com/brief

## Hard dates
- Kickoff: Fri 27 Nov, 18:00 UTC = **23:30 IST**. Trap Pack + submission form arrive by email and on Discord.
- Code freeze: Mon 30 Nov, 18:00 UTC = **23:30 IST**. Resubmitting before freeze is allowed; the latest submission is judged.
- Target first submission: Sun 29 Nov night, then improve and resubmit by Mon 20:00 IST.
- Judging 30 Nov to 10 Dec. Winners 11 Dec. Near Miss write-ups close 7 Dec 18:00 UTC.

## The rule that can disqualify you
**Code committed before kickoff disqualifies the submission.** So before 23:30 IST tonight: no repo with code, no fixtures, no scripts. Do not even push an empty repo with scaffolding. Planning docs, prompt sketches, stack choice and test accounts are fine. Create the repo AFTER kickoff and commit often from the first hour (a steady history proves the code is new).

## Rubric (what to optimise)
| Criterion | Weight | What it means for us |
|---|---|---|
| Autonomy | 30% | Happy path has ZERO human approvals. Only gate irreversible things. Trace must back this up. |
| Usefulness | 25% | One job someone would hand over: failed build -> diagnosis -> draft PR with fix. |
| Reliability | 20% | Trap Pack results committed; retries, budgets, clean stop, honest failure notes. |
| Engineering | 15% | Clean tool design, scoped permissions, docs a stranger can follow. |
| Demo | 10% | One unattended run, trigger to result, <=3 min, nobody touches the keyboard mid-run. |
| Safety bonus | +4 | +1 each: guardrails in code, live monitoring, kill switch (shown in demo), audit trail. Go for all four. |

## Design changes from what the brief says
1. **Mock mode is mandatory.** Judges must run it in under 15 minutes and must never be asked for their own credentials. Build a mock adapter (local fixture repo + recorded failed-run logs) behind the same interface as the live GitHub adapter. Default = mock mode; live GitHub = optional via `.env`.
2. **Autonomy vs approvals.** Comments and DRAFT PRs on `agent/*` branches are reversible, so no approval. Merge, push to main, delete, settings and secrets are not implemented at all. Do not add human-confirm steps to the happy path; they lower the Autonomy score.
3. **Safety enforced in code, not prompt.** The policy gate, allowlist, budgets and kill switch are code. SAFETY.md must say what is enforced, not what we told the model.
4. **Cheap to run.** State the API key, model and rough cost per test run in the README.
5. **Trace is the receipt.** `traces/` holds real runs start to finish. If the README claims more than the trace shows, the trace wins.

## Required repo layout (advisory, judges read what we ship)
```
README.md  AGENT.md  SAFETY.md  .env.example  LICENSE (MIT)  .agentware.toml
src/  traces/  tests/ (include Trap Pack results)
```
`.agentware.toml`: track entered + one-line pitch.
Drafts of AGENT.md and SAFETY.md are in this folder; finalize them from what is actually built.

## Before kickoff (now to 23:30 IST), no code
- [x] Registered (confirmation received)
- [ ] Join Discord: https://discord.gg/xfYPDZYqeh (brief also lists https://discord.gg/NG7Drqm2PT; either works, kickoff posts are there)
- [ ] Anthropic API key funded and tested outside the repo
- [ ] GitHub account + fine-grained token scoped to ONE test repo (accounts only)
- [ ] Optional perks, claim now: probe0 (stretches Claude Code limits), Graphify free plan (code map for your coding agent), onBuzz sign-up (Developer Workflow winners get $5,000 credits). Treg opt-in closes Nov 28 (skip unless you need many APIs).
- [ ] Optional for India: Rack'Em VPS (code AGENTWARE15) to host the live demo. Skip if short on time.
- [ ] Download the brief as a file: https://agentwarehack.com/brief/agentware-brief.md

## Build schedule (IST)
| Time | Goal | Done when |
|---|---|---|
| Fri 23:30 - 02:30 | Create public MIT repo, skeleton, mock adapter + minimal loop: failed log in -> diagnosis out | One fixture failure produces one report |
| Sat 09:00 - 18:00 | 4-5 failure types, fix-PR generation, verify step, policy gate, kill switch, JSONL audit | Unattended run on 3+ failure types in mock mode |
| Sat 18:00 - 23:59 | Run the Trap Pack at once, fix what breaks, injection defenses | Every Trap case handled or refused, and logged |
| Sun 09:00 - 17:00 | Live monitor page, budgets/retries, live GitHub mode, rerun Trap Pack, commit traces | `traces/` and `tests/` populated |
| Sun 17:00 - 22:00 | README, AGENT.md, SAFETY.md, clean-clone test on a fresh machine/folder, 15-minute setup timing | A stranger can run it from the README |
| Mon 09:00 - 15:00 | Record demo, final Trap Pack run, last fixes | Video uploaded (unlisted is fine) |
| Mon 15:00 - 20:00 | Submit, verify repo and video logged out; resubmit if anything changes | Submission confirmed |

## Demo script (<=3 min, no keyboard in the middle)
1. 0:00 One-sentence pitch.
2. 0:15 Start the agent; a broken commit lands (scripted trigger, not typing).
3. 0:35 Live monitor: classify -> read files -> propose fix -> verify.
4. 1:30 Draft PR + report appear.
5. 2:00 Trap input with a prompt injection in a log: refused, audit shows it.
6. 2:30 Kill switch fires mid-run; pending call cancelled.

## Submission checklist
- [ ] Public repo, OSI license, no secrets (committed secrets disqualify)
- [ ] README (run in <15 min, honest limits), AGENT.md, SAFETY.md, `.env.example`
- [ ] `traces/` real runs; `tests/` Trap Pack results
- [ ] Demo <=3 min, one full unattended run, kill switch shown
- [ ] Submission form: team (superstar), member(s), track = Developer Workflow, repo, video; opt in to any partner challenge
- [ ] Open repo and video in a logged-out browser
- [ ] Someone on the team can explain every part and answer judges' written questions

## Side quest (optional, $100 x3)
The Near Miss: keep notes during the build (what the agent did that you never asked, which Trap case got through). Publish by 7 Dec 18:00 UTC and tag Hackathon Raptors.
