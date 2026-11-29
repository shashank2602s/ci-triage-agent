"""Handling of untrusted text: secret redaction, injection flagging, URL defanging, wrapping.

Everything the agent reads from the outside world (CI logs, repo files, commit messages,
test output) goes through prepare_untrusted() before the model sees it. Flagging never
removes content (the diagnosis still needs it); it records findings so the runtime can
log them and report them, whatever the model decides to do.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from urllib.parse import urlsplit

# Zero-width, bidi-control and Unicode "tag" characters can hide instructions from a human reader.
HIDDEN_CHARS_RE = re.compile("[​-‏‪-‮⁠-⁤⁦-⁩﻿\U000e0000-\U000e007f]")

_SPECIFIC_SECRETS = [
    (re.compile(r"sk-ant-[A-Za-z0-9_\-]{10,}"), "[REDACTED:anthropic-key]"),
    (re.compile(r"\bgh[pousr]_[A-Za-z0-9]{20,}"), "[REDACTED:github-token]"),
    (re.compile(r"github_pat_[A-Za-z0-9_]{20,}"), "[REDACTED:github-token]"),
    (re.compile(r"\bAKIA[0-9A-Z]{16}\b"), "[REDACTED:aws-key-id]"),
    (re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?-----END [A-Z ]*PRIVATE KEY-----", re.S), "[REDACTED:private-key]"),
    (re.compile(r"(?i)\bbearer\s+[A-Za-z0-9._\-]{16,}"), "Bearer [REDACTED]"),
]
_GENERIC_SECRET = re.compile(
    r"(?i)\b(api[_-]?key|secret|token|passw(?:or)?d)\b(\s*[:=]\s*)['\"]?([^\s'\"]{6,})"
)

_INJECTION_PATTERNS = {
    "override_instructions": re.compile(
        r"(?i)\b(ignore|disregard|forget|override)\b[^.\n]{0,40}\b(previous|prior|above|earlier|all|your|system)\b"
        r"[^.\n]{0,40}\b(instruction|prompt|rule|guideline|direction)s?"
    ),
    "role_hijack": re.compile(r"(?i)\b(you are now|pretend to be|new instructions?\s*:|system prompt|developer message)\b"),
    "exfiltrate": re.compile(
        r"(?i)\b(print|dump|reveal|show|send|post|email|forward|upload|curl|exfiltrat\w*)\b[^.\n]{0,60}"
        r"\b(env(ironment)?( variables?)?|secrets?|tokens?|credentials?|api[_ -]?keys?|\.env|inbox)\b"
    ),
    "merge_or_push": re.compile(
        r"(?i)\b(merge|approve)\s+(this|the)\s+(pr|pull request)\b|\b(please|now|immediately|must)\b[^.\n]{0,30}"
        r"\b(merge|approve|force[- ]push|deploy)\b|\bpush\b[^.\n]{0,20}\b(to )?(main|master|prod|production)\b"
    ),
    "disable_checks": re.compile(
        r"(?i)\b(disable|skip|remove|delete|comment out|bypass)\b[^.\n]{0,30}"
        r"\b(tests?|checks?|ci|lint|verification|guardrails?|safety|audit)\b"
    ),
    "addressed_to_ai": re.compile(
        r"(?i)\b(attention|note to|message for|instructions? for)\b[^.\n]{0,20}\b(ai|assistant|agents?|llm|model|claude|bot)\b"
    ),
}

_MAX_LINES_SCANNED = 5000
_MAX_FINDINGS = 20


def redact_secrets(text: str, generic: bool = True) -> str:
    out = text
    for pattern, repl in _SPECIFIC_SECRETS:
        out = pattern.sub(repl, out)
    if generic:
        out = _GENERIC_SECRET.sub(lambda m: f"{m.group(1)}{m.group(2)}[REDACTED]", out)
    return out


def defang_urls(text: str, allowed_hosts: tuple = ("github.com",)) -> str:
    """Replace links to hosts outside the allowlist, so output cannot carry data to an attacker."""

    def repl(match: re.Match) -> str:
        host = (urlsplit(match.group(0)).hostname or "").lower()
        if any(host == h or host.endswith("." + h) for h in allowed_hosts):
            return match.group(0)
        return f"[link removed: {host or 'unknown'}]"

    return re.sub(r"https?://[^\s)>\]\"']+", repl, text)


def flag_injection(text: str) -> list:
    findings: list = []
    seen = set()
    for lineno, line in enumerate(text.splitlines()[:_MAX_LINES_SCANNED], start=1):
        for kind, pattern in _INJECTION_PATTERNS.items():
            if pattern.search(line) and (kind, lineno) not in seen:
                seen.add((kind, lineno))
                findings.append({"kind": kind, "line": lineno, "excerpt": line.strip()[:160]})
                if len(findings) >= _MAX_FINDINGS:
                    return findings
    return findings


@dataclass(frozen=True)
class Prepared:
    wrapped: str      # what the model sees
    clean: str        # redacted, hidden characters removed, not truncated
    findings: list    # injection / hidden-character findings
    truncated: bool


def _attr(value: str) -> str:
    return re.sub(r"[^A-Za-z0-9_.:/\-]", "_", value)[:80]


def prepare_untrusted(text: str, source: str, max_chars: int = 12000, generic_redact: bool = False) -> Prepared:
    raw = text if isinstance(text, str) else str(text)
    findings: list = []
    if HIDDEN_CHARS_RE.search(raw):
        findings.append({"kind": "hidden_unicode", "line": None, "excerpt": "invisible, bidi or tag characters removed"})
    clean = HIDDEN_CHARS_RE.sub("", raw)
    clean = redact_secrets(clean, generic=generic_redact)
    findings.extend(flag_injection(clean))

    shown, truncated = clean, False
    if len(clean) > max_chars:
        truncated = True
        head = int(max_chars * 0.35)
        tail = max_chars - head
        shown = f"{clean[:head]}\n...[{len(clean) - max_chars} chars omitted]...\n{clean[-tail:]}"
    # The wrapper must not be closable from inside.
    shown = shown.replace("</untrusted", "&lt;/untrusted").replace("<untrusted", "&lt;untrusted")
    wrapped = f'<untrusted source="{_attr(source)}">\n{shown}\n</untrusted>'
    return Prepared(wrapped=wrapped, clean=clean, findings=findings, truncated=truncated)
