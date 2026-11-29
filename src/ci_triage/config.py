"""Configuration: .env + environment variables, with hard safety limits."""
from __future__ import annotations

import os
from dataclasses import dataclass, replace
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def load_dotenv(path: Path) -> None:
    """Minimal .env loader. Existing environment variables win."""
    if not path.is_file():
        return
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = value


def _num(name: str, default: float) -> float:
    raw = os.environ.get(name, "").strip()
    return float(raw) if raw else float(default)


@dataclass(frozen=True)
class Config:
    api_key: str
    provider: str
    base_url: str
    model: str
    mode: str
    max_steps: int
    max_cost_usd: float
    max_total_tokens: int
    timeout_seconds: int
    pr_min_confidence: float
    price_in_per_mtok: float
    price_out_per_mtok: float
    allowed_repos: tuple
    stop_file: Path
    trace_dir: Path
    out_dir: Path
    fixtures_dir: Path
    root: Path

    @classmethod
    def load(cls, root: Path | None = None, read_dotenv: bool = True, **overrides) -> "Config":
        root = Path(root) if root else ROOT
        if read_dotenv:
            load_dotenv(root / ".env")
        stop = Path(os.environ.get("CITRIAGE_STOP_FILE", "STOP"))
        cfg = cls(
            api_key=(os.environ.get("LLM_API_KEY", "") if os.environ.get("CITRIAGE_PROVIDER", "anthropic") == "openai"
                     else os.environ.get("ANTHROPIC_API_KEY", "")),
            provider=os.environ.get("CITRIAGE_PROVIDER", "anthropic"),
            base_url=os.environ.get("CITRIAGE_BASE_URL", ""),
            model=os.environ.get("CITRIAGE_MODEL", "claude-sonnet-5-5"),
            mode=os.environ.get("CITRIAGE_MODE", "mock"),
            max_steps=int(_num("CITRIAGE_MAX_STEPS", 25)),
            max_cost_usd=_num("CITRIAGE_MAX_COST_USD", 1.00),
            max_total_tokens=int(_num("CITRIAGE_MAX_TOTAL_TOKENS", 150_000)),
            timeout_seconds=int(_num("CITRIAGE_TIMEOUT_SECONDS", 300)),
            pr_min_confidence=_num("CITRIAGE_PR_MIN_CONFIDENCE", 0.7),
            price_in_per_mtok=_num("CITRIAGE_PRICE_IN_PER_MTOK", 3.0),
            price_out_per_mtok=_num("CITRIAGE_PRICE_OUT_PER_MTOK", 15.0),
            allowed_repos=tuple(
                p.strip() for p in os.environ.get("CITRIAGE_ALLOWED_REPOS", "demo/*").split(",") if p.strip()
            ),
            stop_file=stop if stop.is_absolute() else root / stop,
            trace_dir=root / "traces",
            out_dir=root / "out",
            fixtures_dir=root / "fixtures",
            root=root,
        )
        return replace(cfg, **overrides) if overrides else cfg
