"""Keeping credentials out of what the model sees."""

from __future__ import annotations

import os
import re
from collections.abc import Iterable, Mapping
from fnmatch import fnmatch

MARK = "[redacted by tupai]"

_FILES = (
    ".env", ".env.*", "?*.pem", "?*.key", "?*.p12", "?*.pfx", "?*.keystore",
    "id_rsa*", "id_ed25519*", "id_ecdsa*", ".netrc", ".npmrc", ".pypirc", ".htpasswd",
    ".git-credentials", ".aws/credentials", ".docker/config.json", ".kube/config",
)  # fmt: skip
_HARMLESS = (".env.example", ".env.sample", ".env.template", ".env.dist", "*.pub")
_VARIABLE = re.compile(
    r"(^|_)(API_?KEY|ACCESS_KEY|SECRET|TOKEN|PASSWORD|PASSWD|PASSPHRASE|CREDENTIALS?|PRIVATE_KEY)"
    r"(_|$|S$)",
    re.IGNORECASE,
)
_VALUES = re.compile(
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?(?:-----END [A-Z ]*PRIVATE KEY-----|\Z)"
    r"|\b(?:sk|pk|rk)-(?=[a-z_-]*[A-Z\d])[A-Za-z0-9_-]{20,}"
    # Malibu keys are URL-safe base64, so an underscore or a dash can come at any point.
    r"|\bmp_(?:(?=[a-z\d_-]*[A-Z])[A-Za-z0-9_-]{40,}|[A-Za-z0-9]{24,})"
    r"|\bgh[pousr]_[A-Za-z0-9]{36,}"
    r"|\bgithub_pat_[A-Za-z0-9_]{40,}"
    r"|\bglpat-[A-Za-z0-9_-]{20,}"
    r"|\b(?:AKIA|ASIA)[0-9A-Z]{16}\b"
    r"|\bAIza[0-9A-Za-z_-]{35}"
    r"|\bxox[abprs]-[A-Za-z0-9-]{10,}"
    r"|\bnpm_[A-Za-z0-9]{36}\b",
    re.DOTALL,
)


def is_secret_file(relative: str) -> bool:
    """Whether a workspace-relative path names a file that usually holds credentials."""
    path = relative.replace(os.sep, "/").lower()
    name = path.rsplit("/", 1)[-1]
    if any(fnmatch(name, pattern) for pattern in _HARMLESS):
        return False
    return any(
        ("/" + path).endswith("/" + pattern) if "/" in pattern else fnmatch(name, pattern)
        for pattern in _FILES
    )


def redact(text: str, known: Iterable[str] = ()) -> str:
    """Blank out key-shaped strings, and any exact value in known."""
    for value in known:
        if len(value) >= 8:
            text = text.replace(value, MARK)
    return _VALUES.sub(MARK, text)


def clean_env(env: Mapping[str, str], keep: Iterable[str] = ()) -> dict[str, str]:
    """The environment for commands, without variables that look like credentials."""
    kept = set(keep)
    return {k: value for k, value in env.items() if k in kept or not _VARIABLE.search(k)}
