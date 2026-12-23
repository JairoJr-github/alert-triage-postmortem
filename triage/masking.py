"""Redacts secrets and personal data before text reaches the model, the logs or the user."""
import re

# Order matters: specific secrets first, broad patterns (phone) last.
PATTERNS = [
    ("PRIVATE_KEY", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?-----END [A-Z ]*PRIVATE KEY-----", re.S)),
    ("AWS_KEY", re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b")),
    ("GITHUB_TOKEN", re.compile(r"\bgh[pousr]_[A-Za-z0-9]{30,}\b")),
    ("JWT", re.compile(r"\beyJ[\w-]{10,}\.[\w-]{10,}\.[\w-]{10,}\b")),
    ("BEARER", re.compile(r"(?i)\bbearer\s+[a-z0-9._\-]{16,}")),
    ("SECRET", re.compile(r"(?i)\b(password|passwd|pwd|secret|api[_-]?key|token)\b(\s*[:=]\s*)(\S+)")),
    ("CONN_STRING", re.compile(r"\b(\w+://[^:\s/]+:)([^@\s]+)(@)")),
    ("EMAIL", re.compile(r"\b[\w.+-]+@[\w-]+\.[\w.-]+\b")),
    ("CPF", re.compile(r"\b\d{3}\.\d{3}\.\d{3}-\d{2}\b")),
    ("CARD", re.compile(r"\b(?:\d[ -]?){13,19}\b")),
    ("IPV4", re.compile(r"\b(?:(?:25[0-5]|2[0-4]\d|1?\d?\d)\.){3}(?:25[0-5]|2[0-4]\d|1?\d?\d)\b")),
    ("PHONE", re.compile(r"(?<!\w)\+?\d{1,3}[ -]\(?\d{2,3}\)?[ -]\d{4,5}-?\d{4}\b")),
]


def _luhn(number: str) -> bool:
    digits = [int(d) for d in re.sub(r"\D", "", number)][::-1]
    total = sum(d if i % 2 == 0 else (d * 2 - 9 if d * 2 > 9 else d * 2) for i, d in enumerate(digits))
    return len(digits) >= 13 and total % 10 == 0


def mask(text: str) -> tuple[str, list[str]]:
    """Return (masked_text, kinds_found)."""
    found = []

    def sub(kind):
        def repl(m):
            if kind == "CARD" and not _luhn(m.group(0)):
                return m.group(0)
            found.append(kind)
            if kind == "SECRET":
                return f"{m.group(1)}{m.group(2)}[{kind}]"
            if kind == "CONN_STRING":
                return f"{m.group(1)}[SECRET]{m.group(3)}"
            return f"[{kind}]"
        return repl

    for kind, rx in PATTERNS:
        text = rx.sub(sub(kind), text)
    return text, sorted(set(found))
