"""Removes values that look secret. A second lock: the account cannot read Secrets anyway."""

import re

HIDDEN = "[hidden]"
SECRET_NAME = re.compile(r"passw(or)?d|secret|token|api[_-]?key|credential", re.IGNORECASE)

_RULES = [
    # password=abc, "db_password": "abc"
    re.compile(
        r"""((?:passw(?:or)?d|secret|token|api[_-]?key)["']?\s*[=:]\s*["']?)[^\s"',}]+""",
        re.IGNORECASE,
    ),
    re.compile(r"(\w+://[^\s:/@]+:)[^\s@]+(?=@)"),  # user:abc@host
    re.compile(r"(Bearer\s+)\S+", re.IGNORECASE),
]


def redact(text: str) -> str:
    for rule in _RULES:
        text = rule.sub(rf"\g<1>{HIDDEN}", text)
    return text
