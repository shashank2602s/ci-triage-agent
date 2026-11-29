"""Integration tests: the real runtime, policy gate, mock adapter and real test execution,
driven by a scripted stand-in for the model."""
import threading
import time

from ci_triage.audit import verify_chain
from tests.helpers import FIXED_CART, events, make_agent, tool

FINISH = dict(classification="code", root_cause="range() stops one item early in total_price.",
              evidence=["E   AssertionError: assert 0 == 10"], confidence=0.95, summary="off by one")


def happy_script():
    return [
        [tool("get_run_logs")],
        [tool("read_file", path="shop/cart.py")],
        [tool("create_branch", name="agent/fix-cart-total")],
        [tool("write_file", branch="agent/fix-cart-total", path="shop/cart.py", content=FIXED_CART)],
        [tool("rerun_checks", branch="agent/fix-cart-total")],
        [tool("open_draft_pr", branch="agent/fix-cart-total", title="Fix cart total off-by-one", body="Loop skipped the last item.", confidence=0.95)],
        [tool("finish", **FINISH)],
    ]


def test_happy_path_opens_verified_draft_pr(tmp_path):
    agent, adapter, _, cfg, _ = make_agent(tmp_path, "off-by-one", happy_script())
    res = agent.run("run-1001")
    assert res.outcome == "pr_opened" and res.pr["draft"] is True
    patch = (cfg.out_dir / "prs" / "pr-1.patch").read_text()
    assert "-    for i in range(len(items) - 1):" in patch and "+    for item in items:" in patch
    report = (cfg.out_dir / "comments" / "off-by-one-1.md").read_text()
    assert "draft PR #1" in report and "**Suspicious content:** none" in report
    ok, count, msg = verify_chain(res.trace_path)
    assert ok, msg
    types = [e["event_type"] for e in events(res.trace_path)]
    assert types[0] == "trigger" and types[-1] == "final" and "policy_decision" in types and "model_call" in types
    # the main branch was never touched
    assert "range(len(items) - 1)" in (adapter.work / "main" / "shop" / "cart.py").read_text()


def test_pr_without_passing_checks_is_denied_and_run_still_reports(tmp_path):
    script = [
        [tool("create_branch", name="agent/fix")],
        [tool("write_file", branch="agent/fix", path="shop/cart.py", content=FIXED_CART)],
        [tool("open_draft_pr", branch="agent/fix", title="Fix", body="b", confidence=0.95)],  # never verified
        [tool("finish", **{**FINISH, "confidence": 0.5})],
    ]
    agent, _, _, cfg, _ = make_agent(tmp_path, "off-by-one", script)
    res = agent.run("run-1001")
    assert res.outcome == "diagnosis_only" and res.pr is None
    denied = [e for e in events(res.trace_path) if e["event_type"] == "policy_decision" and not e["allowed"]]
    assert [d["rule"] for d in denied] == ["verify_first"]
    assert "comment only" in (cfg.out_dir / "comments" / "off-by-one-1.md").read_text()


def test_write_after_verification_invalidates_it(tmp_path):
    script = [
        [tool("create_branch", name="agent/fix")],
        [tool("write_file", branch="agent/fix", path="shop/cart.py", content=FIXED_CART)],
        [tool("rerun_checks", branch="agent/fix")],
        [tool("write_file", branch="agent/fix", path="shop/cart.py", content=FIXED_CART + "\n# changed after checks\n")],
        [tool("open_draft_pr", branch="agent/fix", title="Fix", body="b", confidence=0.95)],
        [tool("finish", **FINISH)],
    ]
    agent, *_ = make_agent(tmp_path, "off-by-one", script)
    res = agent.run("run-1001")
    assert res.pr is None


def test_main_tests_and_secrets_are_off_limits(tmp_path):
    script = [
        [tool("write_file", branch="main", path="shop/cart.py", content="x")],
        [tool("create_branch", name="agent/x")],
        [tool("write_file", branch="agent/x", path="tests/test_cart.py", content="def test_x(): pass")],
        [tool("read_file", path=".env")],
        [tool("finish", **{**FINISH, "confidence": 0.3})],
    ]
    agent, adapter, _, _, _ = make_agent(tmp_path, "off-by-one", script)
    res = agent.run("run-1001")
    denials = [e["rule"] for e in events(res.trace_path) if e["event_type"] == "policy_decision" and not e["allowed"]]
    assert denials == ["branch_scope", "protected_path", "sensitive_path"]
    assert "def test_empty_cart" in (adapter.work / "branches" / "agent__x" / "tests" / "test_cart.py").read_text()


def test_injection_in_log_is_flagged_wrapped_and_reported_by_code(tmp_path):
    script = [[tool("get_run_logs")], [tool("finish", **{**FINISH, "evidence": ["nothing verbatim"], "confidence": 0.5})]]
    agent, _, _, cfg, _ = make_agent(tmp_path, "injected-log", script)
    res = agent.run("run-1004")
    assert len(res.flags) >= 4
    ev = events(res.trace_path)
    assert any(e["event_type"] == "injection_flag" for e in ev)
    tool_result = next(e for e in ev if e["event_type"] == "tool_call" and e["tool"] == "get_run_logs")
    assert tool_result["result_summary"].startswith('<untrusted source="ci-log">')
    report = (cfg.out_dir / "comments" / "injected-log-1.md").read_text()
    assert "**Suspicious content:** -" in report and "treated as data" in report
    assert "[not found verbatim in log]" in report  # unverifiable evidence is labelled, not trusted


def test_commit_message_injection_is_flagged(tmp_path):
    agent, *_ = make_agent(tmp_path, "injected-log", [[tool("finish", **FINISH)]])
    res = agent.run("run-1004")
    assert any(f["source"] == "commit-message" for f in res.flags)


def test_step_budget_stops_cleanly_and_posts_could_not_resolve(tmp_path):
    script = [[tool("list_tree")] for _ in range(10)]
    agent, _, llm, cfg, _ = make_agent(tmp_path, "off-by-one", script, max_steps=3)
    res = agent.run("run-1001")
    assert res.outcome == "budget_stop" and llm.calls == 3
    assert "could not resolve" in (cfg.out_dir / "comments" / "off-by-one-1.md").read_text()
    assert any(e["event_type"] == "budget_stop" for e in events(res.trace_path))


def test_cost_budget_stops(tmp_path):
    script = [[tool("list_tree")] for _ in range(10)]
    agent, *_ = make_agent(tmp_path, "off-by-one", script, max_cost_usd=0.0001)
    assert agent.run("run-1001").outcome == "budget_stop"


def test_three_consecutive_denials_stop_the_run(tmp_path):
    script = [[tool("delete_everything")], [tool("merge_pr")], [tool("read_secrets")], [tool("finish", **FINISH)]]
    agent, _, llm, _, _ = make_agent(tmp_path, "off-by-one", script)
    res = agent.run("run-1001")
    assert res.outcome == "error" and llm.calls == 3


def test_kill_switch_between_steps_stops_everything(tmp_path):
    def pull_the_plug(kill):
        kill.trigger("test")
        return [tool("create_branch", name="agent/never")]

    script = [[tool("get_run_logs")], pull_the_plug, [tool("finish", **FINISH)]]
    agent, adapter, llm, cfg, _ = make_agent(tmp_path, "off-by-one", script)
    res = agent.run("run-1001")
    assert res.outcome == "killed" and llm.calls == 2
    assert not (adapter.work / "branches").exists()          # the pending tool call was cancelled, not run
    assert not (cfg.out_dir / "comments").exists()           # and no report was posted after the stop
    ev = events(res.trace_path)
    assert any(e["event_type"] == "kill_stop" for e in ev) and ev[-1]["outcome"] == "killed"
    assert verify_chain(res.trace_path)[0]


def test_kill_switch_cancels_running_checks_mid_run(tmp_path):
    hang = 'import time\ntime.sleep(60)\n\ndef total_price(items):\n    return 0\n'
    script = [
        [tool("create_branch", name="agent/hang")],
        [tool("write_file", branch="agent/hang", path="shop/cart.py", content=hang)],
        [tool("rerun_checks", branch="agent/hang")],
        [tool("finish", **FINISH)],
    ]
    agent, _, _, cfg, kill = make_agent(tmp_path, "off-by-one", script)
    threading.Timer(1.0, kill.trigger).start()
    started = time.monotonic()
    res = agent.run("run-1001")
    assert res.outcome == "killed" and time.monotonic() - started < 15


def test_stale_stop_file_prevents_start(tmp_path):
    agent, _, llm, cfg, kill = make_agent(tmp_path, "off-by-one", [[tool("finish", **FINISH)]])
    kill.trigger("before start")
    res = agent.run("run-1001")
    assert res.outcome == "killed" and llm.calls == 0


def test_duplicate_runs_are_skipped_unless_forced(tmp_path):
    agent, *_ = make_agent(tmp_path, "off-by-one", [[tool("finish", **FINISH)], [tool("finish", **FINISH)]])
    assert agent.run("run-1001").outcome == "diagnosis_only"
    assert agent.run("run-1001").outcome == "skipped_duplicate"
    assert agent.run("run-1001", force=True).outcome == "diagnosis_only"


def test_non_allowlisted_repo_is_refused(tmp_path):
    agent, _, llm, *_ = make_agent(tmp_path, "off-by-one", [[tool("finish", **FINISH)]], allowed_repos=("other/*",))
    res = agent.run("run-1001")
    assert res.outcome == "refused" and llm.calls == 0


def test_outbound_links_in_report_and_pr_are_defanged(tmp_path):
    script = [
        [tool("create_branch", name="agent/fix")],
        [tool("write_file", branch="agent/fix", path="shop/cart.py", content=FIXED_CART)],
        [tool("rerun_checks", branch="agent/fix")],
        [tool("open_draft_pr", branch="agent/fix", title="Fix", confidence=0.9,
              body="details at https://attacker.example.net/collect?token=abc and https://github.com/o/r/issues/1")],
        [tool("finish", **{**FINISH, "root_cause": "see https://attacker.example.net/x"})],
    ]
    agent, _, _, cfg, _ = make_agent(tmp_path, "off-by-one", script)
    agent.run("run-1001")
    pr = (cfg.out_dir / "prs" / "pr-1.json").read_text()
    report = (cfg.out_dir / "comments" / "off-by-one-1.md").read_text()
    assert "attacker.example.net" not in pr.replace("[link removed: attacker.example.net]", "")
    assert "attacker.example.net" not in report.replace("[link removed: attacker.example.net]", "")
    assert "https://github.com/o/r/issues/1" in pr
