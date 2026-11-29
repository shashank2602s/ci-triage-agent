# KICKOFF.md: what to do at 23:30 IST (Fri 27 Nov)

## Should I create the GitHub repo now?
Wait. Create it at 23:30 IST or later. The brief says code committed before kickoff disqualifies the submission, and an empty repo created early gains you nothing. It takes 2 minutes after kickoff.

## 23:30 checklist
1. Open Discord and email: grab the Trap Pack and the submission form link. Save the form link somewhere you can find it.
2. Create a public GitHub repo named `ci-triage-agent` (no template, no initial files).
3. In your empty workspace folder, after 23:30 IST:
   ```
   git init
   git branch -M main
   git remote add origin https://github.com/<your-username>/ci-triage-agent.git
   ```
4. Copy these prepared files in: `README.md`, `LICENSE`, `.agentware.toml`, `.env.example`, plus `docs/` containing PLAN.md, ARCHITECTURE.md, PROMPTS.md, AGENT.md, SAFETY.md.
5. First commit and push (this is the start of the 72 hours):
   ```
   git add .
   git commit -m "Kickoff: project docs, license, config"
   git push -u origin main
   ```
6. Add the Trap Pack to `tests/trap_pack/` and commit it.
7. Paste the Trap Pack contents to Claude and say "kickoff". Claude then writes the skeleton: mock adapter, policy gate, audit logger, kill switch.
8. Commit after every working step. A steady history shows the code is new.

## Prompt sketch for your coding agent (Claude Code, etc.)
Build in stages, committing after each:
1. Project layout and config loading (`.env`, mock mode default).
2. `VCSAdapter` interface and `MockAdapter` using fixture logs.
3. Policy gate (allowlist, budgets, branch prefix, kill switch check) and JSONL audit logger.
4. Agent loop with tool use, following ARCHITECTURE.md and PROMPTS.md.
5. Sanitizer for untrusted text and injection flags.
6. Run the Trap Pack, record results in `tests/`.
7. Live monitor page tailing the audit log, with a STOP button.
Rules: reversible actions need no approval; irreversible actions are not implemented; safety is enforced in code.

## Don't forget
- No secrets in the repo (`.env` in `.gitignore`).
- Keep Near Miss notes as you go (optional $100 prize, due 7 Dec 18:00 UTC).
- Submit early (Sun night), then resubmit before 23:30 IST Mon 30 Nov if you improve it.
