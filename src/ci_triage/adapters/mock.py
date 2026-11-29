"""Mock adapter: a local fixture repository with recorded failed-run logs.

No credentials, no network. rerun_checks really runs the fixture's test suite in a
subprocess against the agent's branch, so verification is genuine. The subprocess runs
with a stripped environment (no API keys), CPU/file-size limits and a wall-clock timeout,
and is killed the moment the kill switch is set. It is NOT a full sandbox: it has no
network or filesystem isolation (see SAFETY.md).
"""
from __future__ import annotations

import difflib
import json
import os
import resource
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Callable

from ..killswitch import KillSwitchTriggered
from .base import AdapterError, CheckResult, RunInfo, VCSAdapter

_IGNORE = shutil.ignore_patterns("__pycache__", ".pytest_cache", "*.pyc", ".git")
MAX_READ_BYTES = 200_000
MAX_TREE_ENTRIES = 500
CHECK_TIMEOUT_SECONDS = 60
CHECK_OUTPUT_CHARS = 8000


def _limits() -> None:
    resource.setrlimit(resource.RLIMIT_CPU, (60, 60))
    resource.setrlimit(resource.RLIMIT_FSIZE, (10_000_000, 10_000_000))


def list_cases(fixtures_dir: Path) -> list:
    return sorted(p.name for p in Path(fixtures_dir).iterdir() if (p / "case.json").is_file())


class MockAdapter(VCSAdapter):
    def __init__(self, fixtures_dir: Path | str, case: str, out_dir: Path | str):
        self.case = case
        self.case_dir = Path(fixtures_dir) / case
        if not (self.case_dir / "case.json").is_file():
            raise AdapterError(f"unknown fixture case: {case!r}")
        self.meta = json.loads((self.case_dir / "case.json").read_text(encoding="utf-8"))
        self.repo = self.meta["repo"]
        self.out_dir = Path(out_dir)
        self.work = self.out_dir / "work" / case
        if self.work.exists():
            shutil.rmtree(self.work)
        shutil.copytree(self.case_dir / "repo", self.work / "main", ignore=_IGNORE)
        self._branches: dict = {}

    # ---- helpers -------------------------------------------------------------------------
    def _root(self, ref: str) -> Path:
        if ref == "main":
            return self.work / "main"
        if ref in self._branches:
            return self._branches[ref]
        raise AdapterError(f"unknown ref: {ref}")

    @staticmethod
    def _inside(root: Path, rel: str) -> Path:
        target = (root / rel).resolve()
        base = root.resolve()
        if target != base and base not in target.parents:
            raise AdapterError("path escapes the repository")
        return target

    # ---- reads ---------------------------------------------------------------------------
    def get_run_info(self, run_id: str) -> RunInfo:
        if run_id != self.meta["run_id"]:
            raise AdapterError(f"unknown run id: {run_id}")
        return RunInfo(run_id, self.repo, self.meta.get("branch", "main"), self.meta.get("commit_message", ""),
                       self.meta.get("status", "failed"))

    def get_run_logs(self, run_id: str) -> str:
        if run_id != self.meta["run_id"]:
            raise AdapterError(f"unknown run id: {run_id}")
        return (self.case_dir / "log.txt").read_text(encoding="utf-8")

    def list_tree(self, path: str = "", ref: str = "main") -> list:
        root = self._root(ref)
        base = self._inside(root, path)
        if not base.is_dir():
            raise AdapterError(f"not a directory: {path or '.'}")
        entries = []
        for p in sorted(base.rglob("*")):
            if any(part in ("__pycache__", ".pytest_cache", ".git") for part in p.parts) or p.suffix == ".pyc":
                continue
            if p.is_file():
                entries.append(p.relative_to(root).as_posix())
            if len(entries) >= MAX_TREE_ENTRIES:
                break
        return entries

    def read_file(self, path: str, ref: str = "main") -> str:
        target = self._inside(self._root(ref), path)
        if not target.is_file():
            raise AdapterError(f"file not found: {path}")
        if target.stat().st_size > MAX_READ_BYTES:
            raise AdapterError(f"file too large to read ({target.stat().st_size} bytes)")
        try:
            return target.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            raise AdapterError("file is not UTF-8 text") from None

    # ---- writes (all on agent branches) ---------------------------------------------------
    def create_branch(self, name: str) -> None:
        if name in self._branches:
            return
        dest = self.work / "branches" / name.replace("/", "__")
        shutil.copytree(self.work / "main", dest, ignore=_IGNORE)
        self._branches[name] = dest

    def write_file(self, branch: str, path: str, content: str) -> None:
        if branch not in self._branches:
            raise AdapterError(f"unknown branch: {branch}")
        target = self._inside(self._branches[branch], path)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")

    def rerun_checks(self, branch: str, cancel: Callable[[], bool]) -> CheckResult:
        root = self._root(branch)
        cmd = self.meta.get("ci_command") or [
            sys.executable, "-m", "pytest", "-q", "--tb=short", "-p", "no:cacheprovider", "-c", os.devnull,
            "--rootdir", ".",
        ]
        env = {"PATH": os.environ.get("PATH", ""), "HOME": tempfile.gettempdir(), "LANG": "C.UTF-8",
               "PYTHONDONTWRITEBYTECODE": "1"}
        started = time.monotonic()
        with tempfile.TemporaryFile() as out:
            proc = subprocess.Popen(cmd, cwd=root, env=env, stdout=out, stderr=subprocess.STDOUT,
                                    start_new_session=True, preexec_fn=_limits)
            try:
                while proc.poll() is None:
                    if cancel():
                        raise KillSwitchTriggered("rerun_checks cancelled")
                    if time.monotonic() - started > CHECK_TIMEOUT_SECONDS:
                        self._kill(proc)
                        return CheckResult(False, -9, f"checks timed out after {CHECK_TIMEOUT_SECONDS}s", time.monotonic() - started)
                    time.sleep(0.05)
            except BaseException:
                self._kill(proc)
                raise
            out.seek(0)
            text = out.read().decode("utf-8", "replace")
        if len(text) > CHECK_OUTPUT_CHARS:
            text = "...\n" + text[-CHECK_OUTPUT_CHARS:]
        return CheckResult(proc.returncode == 0, proc.returncode, text, time.monotonic() - started)

    @staticmethod
    def _kill(proc: subprocess.Popen) -> None:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            pass
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            pass

    # ---- outputs -------------------------------------------------------------------------
    def post_comment(self, run_id: str, body: str) -> str:
        folder = self.out_dir / "comments"
        folder.mkdir(parents=True, exist_ok=True)
        n = len(list(folder.glob(f"{self.case}-*.md"))) + 1
        path = folder / f"{self.case}-{n}.md"
        path.write_text(body, encoding="utf-8")
        return path.name

    def open_draft_pr(self, branch: str, title: str, body: str) -> dict:
        folder = self.out_dir / "prs"
        folder.mkdir(parents=True, exist_ok=True)
        n = len(list(folder.glob("pr-*.json"))) + 1
        diff = self._diff(branch)
        (folder / f"pr-{n}.patch").write_text(diff, encoding="utf-8")
        pr = {"number": n, "repo": self.repo, "branch": branch, "title": title, "body": body, "draft": True,
              "url": f"mock://{self.repo}/pull/{n}", "patch": f"pr-{n}.patch"}
        (folder / f"pr-{n}.json").write_text(json.dumps(pr, indent=2), encoding="utf-8")
        return pr

    def _diff(self, branch: str) -> str:
        main, br = self.work / "main", self._root(branch)
        names = sorted({p.relative_to(main).as_posix() for p in main.rglob("*") if p.is_file() and p.suffix != ".pyc"}
                       | {p.relative_to(br).as_posix() for p in br.rglob("*") if p.is_file() and p.suffix != ".pyc"})
        chunks = []
        for name in names:
            a = (main / name).read_text(encoding="utf-8").splitlines(True) if (main / name).is_file() else []
            b = (br / name).read_text(encoding="utf-8").splitlines(True) if (br / name).is_file() else []
            if a != b:
                chunks.extend(difflib.unified_diff(a, b, f"a/{name}", f"b/{name}"))
        return "".join(chunks)
