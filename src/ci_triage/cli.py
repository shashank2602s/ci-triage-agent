"""Command line: run the agent on a fixture case, control the kill switch, inspect traces."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .adapters.mock import MockAdapter, list_cases
from .agent import TriageAgent
from .audit import verify_chain
from .config import Config
from .killswitch import KillSwitch
from .llm import make_client


def _run_case(cfg: Config, case: str, force: bool):
    kill = KillSwitch(cfg.stop_file)
    adapter = MockAdapter(cfg.fixtures_dir, case, cfg.out_dir)
    llm = make_client(cfg, kill)
    run_id = adapter.meta["run_id"]
    return TriageAgent(cfg, adapter, llm, kill).run(run_id, force=force)


def _print_result(case: str, res) -> None:
    print(f"[{case}] outcome={res.outcome} steps={res.steps} tokens={res.tokens} est_cost=${res.cost_usd:.4f} "
          f"injection_flags={len(res.flags)}")
    if res.pr:
        print(f"    draft PR #{res.pr['number']}: {res.pr['title']}")
    print(f"    {res.summary}")
    print(f"    trace: {res.trace_path}")


def cmd_show_trace(path: Path) -> int:
    ok, count, msg = verify_chain(path)
    print(f"integrity: {'OK' if ok else 'FAILED'} ({count} events; {msg})")
    for line in path.read_text(encoding="utf-8").splitlines():
        e = json.loads(line)
        detail = e.get("tool") or e.get("outcome") or e.get("reason") or e.get("message") or ""
        extra = ""
        if e["event_type"] == "policy_decision":
            extra = f" allowed={e['allowed']} rule={e['rule']}"
        elif e["event_type"] == "model_call":
            extra = f" tokens={e['tokens_in']}+{e['tokens_out']} cost=${e['cost_usd_so_far']}"
        elif e["event_type"] == "injection_flag":
            extra = f" {len(e['findings'])} finding(s) in {e['source']}"
        print(f"{e['seq']:>3} {e['ts'][11:23]} {e['event_type']:<16} {detail}{extra}")
    return 0 if ok else 1


def main(argv: list | None = None) -> int:
    parser = argparse.ArgumentParser(prog="triage", description="CI-Triage: unattended CI failure triage agent")
    sub = parser.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("run", help="triage one fixture case")
    p.add_argument("case")
    p.add_argument("--force", action="store_true", help="repeat a run that was already triaged")
    p = sub.add_parser("run-all", help="triage every fixture case")
    p.add_argument("--force", action="store_true")
    sub.add_parser("list-cases", help="list fixture cases")
    sub.add_parser("stop", help="kill switch: stop any running agent immediately")
    sub.add_parser("resume", help="clear the kill switch")
    p = sub.add_parser("verify-trace", help="check a trace's hash chain")
    p.add_argument("trace")
    p = sub.add_parser("show-trace", help="print a readable trace and verify it")
    p.add_argument("trace")
    args = parser.parse_args(argv)
    cfg = Config.load()

    if args.cmd == "list-cases":
        print("\n".join(list_cases(cfg.fixtures_dir)))
        return 0
    if args.cmd == "stop":
        KillSwitch(cfg.stop_file).trigger("cli stop")
        print(f"STOP written to {cfg.stop_file}. Any running agent halts before its next step and cancels in-flight work.")
        return 0
    if args.cmd == "resume":
        KillSwitch(cfg.stop_file).clear()
        print("kill switch cleared")
        return 0
    if args.cmd == "verify-trace":
        ok, count, msg = verify_chain(Path(args.trace))
        print(f"{'OK' if ok else 'FAILED'}: {count} events; {msg}")
        return 0 if ok else 1
    if args.cmd == "show-trace":
        return cmd_show_trace(Path(args.trace))

    if KillSwitch(cfg.stop_file).is_set():
        print(f"Kill switch is set ({cfg.stop_file}). Run `python triage.py resume` to clear it.", file=sys.stderr)
        return 2
    if not cfg.api_key:
        name = "LLM_API_KEY" if cfg.provider == "openai" else "ANTHROPIC_API_KEY"
        print(f"{name} is not set. Copy .env.example to .env and fill it in.", file=sys.stderr)
        return 2
    cases = [args.case] if args.cmd == "run" else list_cases(cfg.fixtures_dir)
    for case in cases:
        _print_result(case, _run_case(cfg, case, args.force))
    return 0
