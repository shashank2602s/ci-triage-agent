"""Append-only JSONL audit trail with a hash chain.

Every event is one line. Each line carries the hash of the previous line, so deleting or
editing an event is detectable with verify_chain(). Strings are redacted for secrets and
capped in length before they are written.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import threading
from pathlib import Path
from typing import Callable

from .sanitizer import redact_secrets

GENESIS = "0" * 64


def _now() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="milliseconds")


def _clean(value, redact: Callable[[str], str], cap: int):
    if isinstance(value, str):
        text = redact(value)
        if len(text) > cap:
            text = f"{text[:cap]}...[truncated {len(text) - cap} chars]"
        return text
    if isinstance(value, dict):
        return {str(k): _clean(v, redact, cap) for k, v in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [_clean(v, redact, cap) for v in value]
    if isinstance(value, (bool, int, float)) or value is None:
        return value
    return _clean(str(value), redact, cap)


def _digest(prev: str, body: str) -> str:
    return hashlib.sha256((prev + body).encode("utf-8")).hexdigest()


class AuditLog:
    def __init__(self, path: Path | str, run_id: str, redact: Callable[[str], str] = redact_secrets, cap: int = 20000):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.run_id = run_id
        self._redact = redact
        self._cap = cap
        self._seq = 0
        self._prev = GENESIS
        self._lock = threading.Lock()

    def emit(self, event_type: str, **fields) -> dict:
        with self._lock:
            record = {
                "ts": _now(),
                "seq": self._seq,
                "run_id": self.run_id,
                "event_type": event_type,
                **{k: _clean(v, self._redact, self._cap) for k, v in fields.items()},
                "prev": self._prev,
            }
            body = json.dumps(record, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
            record["hash"] = _digest(self._prev, body)
            with self.path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(record, sort_keys=True, ensure_ascii=False) + "\n")
                fh.flush()
            self._prev = record["hash"]
            self._seq += 1
            return record


def verify_chain(path: Path | str) -> tuple:
    """Return (ok, events, message). Detects edited, reordered or removed lines."""
    prev, count = GENESIS, 0
    try:
        lines = Path(path).read_text(encoding="utf-8").splitlines()
    except OSError as exc:
        return False, 0, f"cannot read trace: {exc}"
    for lineno, line in enumerate(lines, start=1):
        if not line.strip():
            continue
        try:
            record = json.loads(line)
        except json.JSONDecodeError:
            return False, count, f"line {lineno}: not valid JSON"
        claimed = record.pop("hash", None)
        if record.get("prev") != prev:
            return False, count, f"line {lineno}: chain broken (previous hash does not match)"
        if record.get("seq") != count:
            return False, count, f"line {lineno}: sequence number {record.get('seq')} expected {count}"
        body = json.dumps(record, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
        if _digest(prev, body) != claimed:
            return False, count, f"line {lineno}: contents were modified"
        prev, count = claimed, count + 1
    return True, count, "ok"
