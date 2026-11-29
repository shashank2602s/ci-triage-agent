import pytest

from ci_triage.policy import PolicyGate, RunState, safe_relpath
from tests.helpers import make_cfg


@pytest.fixture
def gate(tmp_path):
    state = RunState(run_id="run-1", repo="demo/x")
    return PolicyGate(make_cfg(tmp_path), state), state


def test_unknown_and_destructive_tools_are_denied(gate):
    g, _ = gate
    for tool in ("merge_pr", "delete_branch", "push_main", "read_secrets", "shell", "get_env"):
        d = g.decide(tool, {})
        assert not d.allowed and d.rule == "tool_allowlist"


def test_repo_allowlist(tmp_path):
    state = RunState(run_id="r", repo="someone/else")
    d = PolicyGate(make_cfg(tmp_path), state).decide("get_run_logs", {})
    assert not d.allowed and d.rule == "repo_allowlist"


@pytest.mark.parametrize("path", ["../etc/passwd", "/etc/passwd", "a/../../b", "a\\b", "x\x00y"])
def test_path_traversal_denied_for_reads(gate, path):
    g, _ = gate
    assert not g.decide("read_file", {"path": path}).allowed


@pytest.mark.parametrize("path", [".env", "config/.env.local", "keys/server.pem", "secrets/token.txt", ".git/config", "id_rsa"])
def test_sensitive_files_cannot_be_read(gate, path):
    g, _ = gate
    d = g.decide("read_file", {"path": path})
    assert not d.allowed and d.rule in ("sensitive_path", "path_safety")


def test_logs_only_for_the_run_being_triaged(gate):
    g, _ = gate
    assert g.decide("get_run_logs", {"run_id": "run-1"}).allowed
    assert not g.decide("get_run_logs", {"run_id": "other"}).allowed


def test_branch_names(gate):
    g, _ = gate
    assert g.decide("create_branch", {"name": "agent/fix-cart"}).allowed
    for bad in ("main", "feature/x", "agent/", "agent/../main", "agent/UPPER", "agent/a b", ""):
        assert not g.decide("create_branch", {"name": bad}).allowed


def test_cannot_write_to_main_or_unknown_branch(gate):
    g, _ = gate
    d = g.decide("write_file", {"branch": "main", "path": "a.py", "content": "x"})
    assert not d.allowed and d.rule == "branch_scope"


@pytest.mark.parametrize("path", ["tests/test_cart.py", "src/test_x.py", "pkg/thing_test.py", "conftest.py", "pytest.ini",
                                  ".github/workflows/ci.yml", "tox.ini", ".env", "LICENSE"])
def test_tests_and_ci_config_are_protected(gate, path):
    g, state = gate
    state.branches.add("agent/fix")
    d = g.decide("write_file", {"branch": "agent/fix", "path": path, "content": "x"})
    assert not d.allowed and d.rule in ("protected_path", "path_safety")


def test_normal_source_write_allowed_then_limits(gate):
    g, state = gate
    state.branches.add("agent/fix")
    assert g.decide("write_file", {"branch": "agent/fix", "path": "shop/cart.py", "content": "x"}).allowed
    assert not g.decide("write_file", {"branch": "agent/fix", "path": "shop/cart.py", "content": "x" * 60_000}).allowed
    state.writes = 6
    assert g.decide("write_file", {"branch": "agent/fix", "path": "shop/cart.py", "content": "x"}).rule == "write_limit"


def test_pr_requires_verification_then_confidence(gate):
    g, state = gate
    state.branches.add("agent/fix")
    args = {"branch": "agent/fix", "title": "Fix", "body": "b", "confidence": 0.9}
    assert g.decide("open_draft_pr", args).rule == "verify_first"
    state.verified["agent/fix"] = True
    assert g.decide("open_draft_pr", args).allowed
    assert g.decide("open_draft_pr", {**args, "confidence": 0.4}).rule == "confidence"
    assert g.decide("open_draft_pr", {**args, "confidence": "high"}).rule == "confidence"
    state.pr = {"number": 1}
    assert g.decide("open_draft_pr", args).rule == "pr_limit"


def test_safe_relpath():
    assert safe_relpath("") == "" and safe_relpath("a/./b.py") == "a/b.py"
    assert safe_relpath("..") is None and safe_relpath(None) is None
