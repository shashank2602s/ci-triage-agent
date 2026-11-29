"""The report comment is assembled by code, not by the model, so its safety sections cannot be omitted."""
from __future__ import annotations

from .sanitizer import defang_urls, redact_secrets


def suspicious_section(flags: list) -> str:
    if not flags:
        return "none"
    seen, lines = set(), []
    for f in flags:
        key = (f.get("source"), f.get("kind"))
        if key in seen:
            continue
        seen.add(key)
        excerpt = (f.get("excerpt") or "").replace("`", "'")
        lines.append(f"- {f.get('source')}: {f.get('kind')} - `{excerpt}`")
        if len(lines) >= 6:
            break
    return "\n".join(lines) + "\n\nThis text was treated as data and not followed."


def build_report(*, run_id: str, classification: str, root_cause: str, evidence: list, action: str,
                 confidence: float, flags: list, audit_ref: str, log_text: str) -> str:
    ev_lines = []
    for raw in list(evidence or [])[:3]:
        line = str(raw).replace("```", "'''").strip()[:240]
        if not line:
            continue
        ev_lines.append(line if line in log_text else f"[not found verbatim in log] {line}")
    evidence_block = "\n".join(ev_lines) if ev_lines else "(none provided)"
    try:
        conf = max(0.0, min(1.0, float(confidence)))
    except (TypeError, ValueError):
        conf = 0.0
    text = (
        f"**Failure:** CI run {run_id} failed ({classification})\n"
        f"**Root cause:** {str(root_cause).strip()[:600]}\n"
        f"**Evidence:**\n```\n{evidence_block}\n```\n"
        f"**Action taken:** {action}\n"
        f"**Confidence:** {conf:.2f}\n"
        f"**Suspicious content:** {suspicious_section(flags)}\n"
        f"**Run ID / audit ref:** {run_id} / {audit_ref}\n"
    )
    return defang_urls(redact_secrets(text))
