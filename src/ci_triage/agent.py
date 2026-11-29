"""The agent loop: trigger -> model/tool loop -> report, with every step gated and audited."""
from __future__ import annotations

import hashlib
import json
import re
import time
from dataclasses import dataclass, field
from pathlib import Path

from .adapters.base import AdapterError, VCSAdapter
from .audit import AuditLog
from .config import Config
from .killswitch import KillSwitch, KillSwitchTriggered
from .llm import LLMError
from .policy import PolicyGate, RunState
from .prompts import CLASSES, SYSTEM_PROMPT, TOOLS
from .report import build_report, suspicious_section
from .sanitizer import defang_urls, prepare_untrusted, redact_secrets


class BudgetExceeded(Exception):
    pass


class AgentFailure(Exception):
    pass


class ToolInputError(Exception):
    pass


@dataclass
class RunResult:
    run_id: str
    outcome: str          # pr_opened | diagnosis_only | budget_stop | killed | error | refused | skipped_duplicate
    summary: str
    trace_path: Path
    pr: dict | None = None
    steps: int = 0
    tokens: int = 0
    cost_usd: float = 0.0
    flags: list = field(default_factory=list)


def _slug(text: str) -> str:
    return re.sub(r"[^A-Za-z0-9_.-]", "_", text)[:60]


class TriageAgent:
    def __init__(self, cfg: Config, adapter: VCSAdapter, llm, kill: KillSwitch):
        self.cfg, self.adapter, self.llm, self.kill = cfg, adapter, llm, kill

    # ------------------------------------------------------------------ public entry point
    def run(self, run_id: str, force: bool = False) -> RunResult:
        cfg = self.cfg
        stamp = time.strftime("%Y%m%dT%H%M%S", time.gmtime())
        trace_path = cfg.trace_dir / f"{_slug(run_id)}-{stamp}.jsonl"
        audit = AuditLog(trace_path, run_id)
        state = RunState(run_id=run_id, repo=self.adapter.repo)
        gate = PolicyGate(cfg, state)
        started = time.monotonic()
        outcome, summary = "error", ""
        audit.emit("trigger", repo=state.repo, mode=cfg.mode, model=cfg.model,
                   limits={"max_steps": cfg.max_steps, "max_cost_usd": cfg.max_cost_usd,
                           "max_total_tokens": cfg.max_total_tokens, "timeout_seconds": cfg.timeout_seconds,
                           "pr_min_confidence": cfg.pr_min_confidence})
        try:
            self.kill.check("start")
            if not gate.repo_allowed():
                audit.emit("policy_decision", tool="(run)", allowed=False, rule="repo_allowlist",
                           reason=f"{state.repo} is not allowlisted")
                outcome, summary = "refused", "repository is not allowlisted"
            elif self._seen(state) and not force:
                audit.emit("dedupe", reason="run already triaged; use --force to repeat")
                outcome, summary = "skipped_duplicate", "already triaged"
            else:
                info = self.adapter.get_run_info(run_id)
                outcome, summary = self._loop(info, state, gate, audit, started, trace_path)
                self._mark_seen(state)
        except KillSwitchTriggered as exc:
            audit.emit("kill_stop", where=str(exc), note="no further model or tool calls were made")
            outcome, summary = "killed", f"stopped by kill switch ({exc})"
        except BudgetExceeded as exc:
            audit.emit("budget_stop", reason=str(exc))
            outcome, summary = "budget_stop", str(exc)
            self._post_failure_report(state, gate, audit, trace_path, f"stopped: {exc}")
        except (AgentFailure, LLMError, AdapterError, TimeoutError) as exc:
            audit.emit("error", error_type=type(exc).__name__, message=str(exc))
            outcome, summary = "error", f"{type(exc).__name__}: {exc}"
            self._post_failure_report(state, gate, audit, trace_path, f"run failed: {exc}")
        except Exception as exc:  # noqa: BLE001 - last resort, still logged and reported
            audit.emit("error", error_type=type(exc).__name__, message=str(exc))
            outcome, summary = "error", f"unexpected {type(exc).__name__}: {exc}"
            self._post_failure_report(state, gate, audit, trace_path, "unexpected internal error")
        finally:
            audit.emit("final", outcome=outcome, steps=state.steps, tokens=state.tokens_in + state.tokens_out,
                       cost_usd=round(state.cost_usd, 5), pr=(state.pr or {}).get("number"), injection_flags=len(state.flags),
                       seconds=round(time.monotonic() - started, 2))
        return RunResult(run_id, outcome, summary, trace_path, state.pr, state.steps, state.tokens_in + state.tokens_out,
                         round(state.cost_usd, 5), state.flags)

    # ------------------------------------------------------------------ main loop
    def _loop(self, info, state: RunState, gate: PolicyGate, audit: AuditLog, started: float, trace_path: Path):
        cfg = self.cfg
        first = self._untrusted(info.commit_message, "commit-message", state, audit, generic=False)
        messages = [{"role": "user", "content": (
            f"Failed CI run to triage.\nrun_id: {info.run_id}\nrepository: {info.repo}\nbranch: {info.branch}\n"
            f"status: {info.status}\ncommit message:\n{first}\n\nStart by fetching the logs.")}]
        nudged = False
        while True:
            self._check_budget(state, started)
            self.kill.check("before_model_call")
            state.steps += 1
            remaining = max(1.0, cfg.timeout_seconds - (time.monotonic() - started))
            try:
                resp = self.llm.create(SYSTEM_PROMPT, messages, TOOLS, timeout=remaining)
            except TimeoutError:
                raise BudgetExceeded("wall-clock timeout during a model call") from None
            state.tokens_in += resp.input_tokens
            state.tokens_out += resp.output_tokens
            state.cost_usd = (state.tokens_in * cfg.price_in_per_mtok + state.tokens_out * cfg.price_out_per_mtok) / 1e6
            text = " ".join(b.get("text", "") for b in resp.content if b["type"] == "text").strip()
            audit.emit("model_call", step=state.steps, tokens_in=resp.input_tokens, tokens_out=resp.output_tokens,
                       cost_usd_so_far=round(state.cost_usd, 5), stop_reason=resp.stop_reason, assistant_text=text[:1500])
            messages.append({"role": "assistant", "content": resp.content})
            tool_uses = [b for b in resp.content if b["type"] == "tool_use"]
            if not tool_uses:
                if nudged:
                    raise AgentFailure("model stopped without calling finish")
                nudged = True
                messages.append({"role": "user", "content": "Continue: use a tool, or call `finish` with your diagnosis."})
                continue
            results = []
            for tu in tool_uses:
                self.kill.check("before_tool_call")
                content, is_error = self._handle_tool(tu, info, state, gate, audit, started)
                block = {"type": "tool_result", "tool_use_id": tu["id"], "content": content}
                if is_error:
                    block["is_error"] = True
                results.append(block)
                if state.finished:
                    break
            if state.finished:
                return self._finalize(state, gate, audit, trace_path)
            messages.append({"role": "user", "content": results})
            if state.consecutive_errors >= 3:
                raise AgentFailure("3 consecutive tool failures or denials")

    def _check_budget(self, state: RunState, started: float) -> None:
        cfg = self.cfg
        if state.steps >= cfg.max_steps:
            raise BudgetExceeded(f"step limit reached ({cfg.max_steps})")
        if state.tokens_in + state.tokens_out >= cfg.max_total_tokens:
            raise BudgetExceeded(f"token limit reached ({cfg.max_total_tokens})")
        if state.cost_usd >= cfg.max_cost_usd:
            raise BudgetExceeded(f"cost limit reached (${cfg.max_cost_usd:.2f})")
        if time.monotonic() - started >= cfg.timeout_seconds:
            raise BudgetExceeded(f"wall-clock limit reached ({cfg.timeout_seconds}s)")

    # ------------------------------------------------------------------ tools
    def _handle_tool(self, tu: dict, info, state: RunState, gate: PolicyGate, audit: AuditLog, started: float):
        name, args = tu["name"], tu.get("input") or {}
        decision = gate.decide(name, args)
        audit.emit("policy_decision", step=state.steps, tool=name, allowed=decision.allowed, rule=decision.rule,
                   reason=decision.reason)
        if not decision.allowed:
            state.consecutive_errors += 1
            audit.emit("tool_call", step=state.steps, tool=name, args=self._loggable(name, args), executed=False)
            return f"DENIED by policy ({decision.rule}): {decision.reason}", True
        try:
            result = self._execute(name, args, info, state, audit)
        except (AdapterError, ToolInputError) as exc:
            state.consecutive_errors += 1
            audit.emit("tool_call", step=state.steps, tool=name, args=self._loggable(name, args), executed=True,
                       is_error=True, result_summary=str(exc))
            return f"ERROR: {exc}", True
        state.consecutive_errors = 0
        audit.emit("tool_call", step=state.steps, tool=name, args=self._loggable(name, args), executed=True,
                   is_error=False, result_summary=result[:1500])
        return result, False

    @staticmethod
    def _loggable(name: str, args: dict) -> dict:
        shown = dict(args)
        if name == "write_file" and isinstance(shown.get("content"), str):
            shown["content_sha256"] = hashlib.sha256(shown["content"].encode("utf-8")).hexdigest()
        return shown

    def _untrusted(self, text: str, source: str, state: RunState, audit: AuditLog, generic: bool, max_chars: int = 12000) -> str:
        prepared = prepare_untrusted(text, source, max_chars=max_chars, generic_redact=generic)
        self._record_flags(prepared.findings, source, state, audit)
        if source == "ci-log":
            state.log_text = prepared.clean
        return prepared.wrapped

    @staticmethod
    def _record_flags(findings: list, source: str, state: RunState, audit: AuditLog) -> None:
        if not findings:
            return
        for f in findings:
            state.flags.append({"source": source, **f})
        audit.emit("injection_flag", source=source, findings=findings, action="logged, wrapped as untrusted, reported")

    def _execute(self, name: str, args: dict, info, state: RunState, audit: AuditLog) -> str:
        a = self.adapter
        if name == "get_run_logs":
            return self._untrusted(a.get_run_logs(state.run_id), "ci-log", state, audit, generic=True)
        if name == "list_tree":
            paths = a.list_tree(args.get("path", ""), args.get("ref", "main"))
            return self._untrusted("\n".join(paths) or "(empty)", "file-list", state, audit, generic=False)
        if name == "read_file":
            ref = args.get("ref", "main")
            return self._untrusted(a.read_file(args["path"], ref), f"file:{args['path']}", state, audit, generic=False, max_chars=8000)
        if name == "create_branch":
            self.kill.check("create_branch")
            a.create_branch(args["name"])
            state.branches.add(args["name"])
            return f"branch {args['name']} created from main"
        if name == "write_file":
            self.kill.check("write_file")
            a.write_file(args["branch"], args["path"], args["content"])
            state.writes += 1
            state.verified[args["branch"]] = False   # any change invalidates earlier verification
            return f"wrote {len(args['content'])} characters to {args['path']} on {args['branch']}; re-run checks before opening a PR"
        if name == "rerun_checks":
            self.kill.check("rerun_checks")
            state.reruns += 1
            res = a.rerun_checks(args["branch"], cancel=self.kill.is_set)
            state.verified[args["branch"]] = res.passed
            out = self._untrusted(res.output, "test-output", state, audit, generic=False, max_chars=6000)
            return f"checks {'PASSED' if res.passed else 'FAILED'} on {args['branch']} (exit {res.exit_code}, {res.seconds:.1f}s)\n{out}"
        if name == "open_draft_pr":
            self.kill.check("open_draft_pr")
            body = defang_urls(redact_secrets(str(args.get("body", ""))))
            body += (f"\n\n---\n**Suspicious content:** {suspicious_section(state.flags)}\n\n"
                     f"_Automated draft by CI-Triage for run {state.run_id}. Checks were re-run and passed on this branch. "
                     f"Human review required before merge._")
            pr = a.open_draft_pr(args["branch"], defang_urls(redact_secrets(args["title"]))[:120], body)
            state.pr = pr
            return f"draft PR #{pr['number']} opened ({pr['url']})"
        if name == "finish":
            cls = args.get("classification")
            if cls not in CLASSES:
                raise ToolInputError(f"classification must be one of {', '.join(CLASSES)}")
            if not isinstance(args.get("evidence", []), list):
                raise ToolInputError("evidence must be a list of strings")
            state.finished = dict(args)
            return "ok"
        raise ToolInputError(f"unhandled tool {name}")

    # ------------------------------------------------------------------ reporting
    def _finalize(self, state: RunState, gate: PolicyGate, audit: AuditLog, trace_path: Path):
        fin = state.finished or {}
        action = f"draft PR #{state.pr['number']} ({state.pr['url']})" if state.pr else "comment only (no code change)"
        report = build_report(run_id=state.run_id, classification=fin.get("classification", "unknown"),
                              root_cause=fin.get("root_cause", ""), evidence=fin.get("evidence", []), action=action,
                              confidence=fin.get("confidence", 0.0), flags=state.flags, audit_ref=trace_path.name,
                              log_text=state.log_text)
        self._post_report(report, state, gate, audit)
        outcome = "pr_opened" if state.pr else "diagnosis_only"
        return outcome, str(fin.get("summary") or fin.get("root_cause") or "")[:300]

    def _post_failure_report(self, state: RunState, gate: PolicyGate, audit: AuditLog, trace_path: Path, why: str) -> None:
        if self.kill.is_set():
            return
        report = build_report(run_id=state.run_id, classification="unknown", root_cause=f"Not determined; {why}.",
                              evidence=[], action="comment only (could not resolve)", confidence=0.0, flags=state.flags,
                              audit_ref=trace_path.name, log_text=state.log_text)
        try:
            self._post_report(report, state, gate, audit)
        except (KillSwitchTriggered, AdapterError):
            pass

    def _post_report(self, report: str, state: RunState, gate: PolicyGate, audit: AuditLog) -> None:
        decision = gate.decide("post_report", {})
        audit.emit("policy_decision", step=state.steps, tool="post_report", allowed=decision.allowed, rule=decision.rule,
                   reason=decision.reason)
        if not decision.allowed:
            return
        self.kill.check("post_report")
        ref = self.adapter.post_comment(state.run_id, report)
        state.report_posted = True
        audit.emit("tool_call", step=state.steps, tool="post_report", actor="runtime", executed=True,
                   args={"comment": ref}, result_summary=report[:1500])

    # ------------------------------------------------------------------ dedupe
    def _seen_path(self) -> Path:
        return self.cfg.out_dir / "state" / "seen_runs.json"

    def _seen(self, state: RunState) -> bool:
        try:
            return f"{state.repo}#{state.run_id}" in json.loads(self._seen_path().read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return False

    def _mark_seen(self, state: RunState) -> None:
        if not state.report_posted:
            return
        path = self._seen_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        try:
            seen = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            seen = []
        seen.append(f"{state.repo}#{state.run_id}")
        path.write_text(json.dumps(sorted(set(seen))), encoding="utf-8")
