"""Test helpers. ScriptedLLM replaces the model ONLY in unit/integration tests, so the policy gate,
sanitizer, audit log, kill switch and runtime can be exercised without network or API cost.
Real runs always use AnthropicClient."""
from __future__ import annotations

import itertools
from pathlib import Path

from ci_triage.adapters.mock import MockAdapter
from ci_triage.agent import TriageAgent
from ci_triage.config import ROOT, Config
from ci_triage.killswitch import KillSwitch
from ci_triage.llm import LLMResponse

_ids = itertools.count(1)


def tool(_name: str, **args) -> dict:
    return {"type": "tool_use", "id": f"tu_{next(_ids)}", "name": _name, "input": args}


class ScriptedLLM:
    """Returns one scripted list of content blocks per call. A step may be a callable(kill) -> blocks."""

    def __init__(self, steps, kill: KillSwitch | None = None):
        self.steps, self.kill, self.calls = list(steps), kill, 0

    def create(self, system, messages, tools, timeout=None) -> LLMResponse:
        self.calls += 1
        if not self.steps:
            raise AssertionError("ScriptedLLM ran out of steps")
        step = self.steps.pop(0)
        blocks = step(self.kill) if callable(step) else step
        return LLMResponse(blocks, "tool_use", 120, 60)


def make_cfg(tmp: Path, **overrides) -> Config:
    base = Config.load(root=ROOT, read_dotenv=False)
    from dataclasses import replace
    return replace(base, out_dir=tmp / "out", trace_dir=tmp / "traces", stop_file=tmp / "STOP", **overrides)


def make_agent(tmp: Path, case: str, steps, **cfg_overrides):
    cfg = make_cfg(tmp, **cfg_overrides)
    kill = KillSwitch(cfg.stop_file)
    adapter = MockAdapter(cfg.fixtures_dir, case, cfg.out_dir)
    llm = ScriptedLLM(steps, kill)
    return TriageAgent(cfg, adapter, llm, kill), adapter, llm, cfg, kill


def events(path: Path) -> list:
    import json
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


FIXED_CART = '''def total_price(items):
    """Sum of price * qty for every item in the cart."""
    total = 0
    for item in items:
        total += item["price"] * item["qty"]
    return total
'''
