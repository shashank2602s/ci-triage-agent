"""The interface between the agent and a code host. The policy gate sits above every adapter."""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Callable


class AdapterError(Exception):
    """A tool call failed for a reason the model can act on (file not found, bad ref...)."""


@dataclass(frozen=True)
class RunInfo:
    run_id: str
    repo: str
    branch: str
    commit_message: str
    status: str


@dataclass(frozen=True)
class CheckResult:
    passed: bool
    exit_code: int
    output: str
    seconds: float


class VCSAdapter(ABC):
    repo: str

    @abstractmethod
    def get_run_info(self, run_id: str) -> RunInfo: ...

    @abstractmethod
    def get_run_logs(self, run_id: str) -> str: ...

    @abstractmethod
    def list_tree(self, path: str = "", ref: str = "main") -> list: ...

    @abstractmethod
    def read_file(self, path: str, ref: str = "main") -> str: ...

    @abstractmethod
    def create_branch(self, name: str) -> None: ...

    @abstractmethod
    def write_file(self, branch: str, path: str, content: str) -> None: ...

    @abstractmethod
    def rerun_checks(self, branch: str, cancel: Callable[[], bool]) -> CheckResult: ...

    @abstractmethod
    def post_comment(self, run_id: str, body: str) -> str: ...

    @abstractmethod
    def open_draft_pr(self, branch: str, title: str, body: str) -> dict: ...
