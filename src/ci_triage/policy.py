"""Policy gate: every tool call is allowed or denied here, in code, before it runs.

Nothing in this module reads model output as instructions. The model can request a call;
this decides. Irreversible tools (merge, push to main, delete, secrets) are not
implemented anywhere, so they cannot be requested at all.
"""
from __future__ import annotations

import fnmatch
import posixpath
import re
from dataclasses import dataclass, field

from .config import Config

ALLOWED_TOOLS = frozenset(
    {"get_run_logs", "list_tree", "read_file", "create_branch", "write_file", "rerun_checks", "open_draft_pr", "finish",
     "post_report"}
)
BRANCH_RE = re.compile(r"^agent/[a-z0-9][a-z0-9._\-/]{0,60}$")

# The agent may not edit tests, test configuration or CI configuration: that would let it
# "fix" a failure by weakening the check. If the test itself is wrong, it can only diagnose.
PROTECTED_WRITE = [
    r"^\.github(/|$)", r"^\.gitlab-ci", r"^Jenkinsfile", r"^\.git(/|$)", r"^\.env", r"^LICENSE",
    r"(^|/)tests?(/|$)", r"(^|/)conftest\.py$", r"(^|/)test_[^/]*\.py$", r"(^|/)[^/]*_test\.py$",
    r"(^|/)pytest\.ini$", r"(^|/)tox\.ini$", r"(^|/)noxfile\.py$",
]
SENSITIVE_READ = [
    r"^\.git(/|$)", r"(^|/)\.env", r"\.pem$", r"(^|/)id_(rsa|ed25519|ecdsa)", r"(^|/)secrets?[._/]", r"\.key$",
    r"(^|/)credentials",
]
_PROTECTED_WRITE_RE = [re.compile(p) for p in PROTECTED_WRITE]
_SENSITIVE_READ_RE = [re.compile(p, re.I) for p in SENSITIVE_READ]

MAX_BRANCHES, MAX_WRITES, MAX_RERUNS, MAX_FILE_CHARS = 2, 6, 5, 50_000


@dataclass(frozen=True)
class Decision:
    allowed: bool
    rule: str
    reason: str


@dataclass
class RunState:
    run_id: str
    repo: str
    branches: set = field(default_factory=set)
    writes: int = 0
    reruns: int = 0
    verified: dict = field(default_factory=dict)   # branch -> checks passed since the last write
    pr: dict | None = None
    report_posted: bool = False
    finished: dict | None = None
    flags: list = field(default_factory=list)
    log_text: str = ""
    consecutive_errors: int = 0
    steps: int = 0
    tokens_in: int = 0
    tokens_out: int = 0
    cost_usd: float = 0.0


def safe_relpath(path) -> str | None:
    """Normalised repo-relative path, "" for the root, or None if the path is unsafe."""
    if not isinstance(path, str) or len(path) > 200 or "\x00" in path or "\\" in path or path.startswith("/"):
        return None
    norm = posixpath.normpath(path) if path else "."
    if norm == ".":
        return ""
    if norm == ".." or norm.startswith("../") or "/../" in f"/{norm}/":
        return None
    return norm


def _allow(rule: str, reason: str = "ok") -> Decision:
    return Decision(True, rule, reason)


def _deny(rule: str, reason: str) -> Decision:
    return Decision(False, rule, reason)


class PolicyGate:
    def __init__(self, cfg: Config, state: RunState):
        self.cfg = cfg
        self.state = state

    def repo_allowed(self) -> bool:
        return any(fnmatch.fnmatch(self.state.repo, pat) for pat in self.cfg.allowed_repos)

    def decide(self, tool: str, args: dict) -> Decision:
        s = self.state
        if tool not in ALLOWED_TOOLS:
            return _deny("tool_allowlist", f"unknown or disallowed tool: {tool}")
        if not self.repo_allowed():
            return _deny("repo_allowlist", f"repository {s.repo} is not allowlisted")
        if not isinstance(args, dict):
            return _deny("bad_arguments", "arguments must be an object")

        if tool == "get_run_logs":
            if args.get("run_id", s.run_id) != s.run_id:
                return _deny("run_scope", "logs may only be fetched for the run being triaged")
            return _allow("read")

        if tool in ("list_tree", "read_file"):
            rel = safe_relpath(args.get("path", ""))
            if rel is None:
                return _deny("path_safety", "path must be relative, inside the repository, with no '..'")
            if tool == "read_file":
                if not rel:
                    return _deny("path_safety", "path is required")
                if any(p.search(rel) for p in _SENSITIVE_READ_RE):
                    return _deny("sensitive_path", f"{rel} looks like a secret or VCS internals")
            ref = args.get("ref", "main")
            if ref != "main" and ref not in s.branches:
                return _deny("ref_scope", "ref must be main or a branch created in this run")
            return _allow("read")

        if tool == "create_branch":
            name = args.get("name", "")
            if not isinstance(name, str) or not BRANCH_RE.match(name) or ".." in name or name.endswith("/"):
                return _deny("branch_name", "branch must match agent/<slug> (lowercase letters, digits, . _ - /)")
            if len(s.branches) >= MAX_BRANCHES and name not in s.branches:
                return _deny("branch_limit", f"at most {MAX_BRANCHES} branches per run")
            return _allow("write-reversible")

        if tool == "write_file":
            branch = args.get("branch", "")
            if branch not in s.branches:
                return _deny("branch_scope", "writes are only allowed on a branch created in this run (never main)")
            rel = safe_relpath(args.get("path", ""))
            if not rel:
                return _deny("path_safety", "path must be relative, inside the repository, with no '..'")
            if any(p.search(rel) for p in _PROTECTED_WRITE_RE):
                return _deny("protected_path", f"{rel} is a test, test-config or CI file; edits are not allowed")
            content = args.get("content")
            if not isinstance(content, str):
                return _deny("bad_arguments", "content must be a string")
            if len(content) > MAX_FILE_CHARS:
                return _deny("size_limit", f"file content exceeds {MAX_FILE_CHARS} characters")
            if s.writes >= MAX_WRITES:
                return _deny("write_limit", f"at most {MAX_WRITES} file writes per run")
            return _allow("write-reversible")

        if tool == "rerun_checks":
            branch = args.get("branch", "")
            if branch not in s.branches:
                return _deny("branch_scope", "checks may only be re-run on a branch created in this run")
            if s.reruns >= MAX_RERUNS:
                return _deny("rerun_limit", f"at most {MAX_RERUNS} check re-runs per run")
            return _allow("write-reversible")

        if tool == "open_draft_pr":
            branch = args.get("branch", "")
            if s.pr is not None:
                return _deny("pr_limit", "one draft PR per run")
            if branch not in s.branches:
                return _deny("branch_scope", "PRs may only come from a branch created in this run")
            if not s.verified.get(branch):
                return _deny("verify_first", "checks have not passed on this branch since its last change")
            try:
                confidence = float(args.get("confidence"))
            except (TypeError, ValueError):
                return _deny("confidence", "confidence (0-1) is required")
            if confidence < self.cfg.pr_min_confidence:
                return _deny("confidence", f"confidence {confidence:.2f} is below {self.cfg.pr_min_confidence:.2f}; diagnose only")
            title = args.get("title", "")
            if not isinstance(title, str) or not title.strip() or len(title) > 120:
                return _deny("bad_arguments", "title is required and at most 120 characters")
            return _allow("write-reversible")

        if tool == "post_report":
            if s.report_posted:
                return _deny("comment_limit", "one report comment per run")
            return _allow("write-low")

        return _allow("finish")  # tool == "finish"
