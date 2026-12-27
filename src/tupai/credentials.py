"""Keeping credentials out of what the model sees."""

from __future__ import annotations

import itertools
import os
import re
from collections.abc import Iterable, Mapping
from fnmatch import fnmatch

MARK = "[redacted by tupai]"
MIN_SECRET = 8  # shorter values are too likely to turn up in ordinary text

_FILES = (
    ".env", ".env.*", "?*.pem", "?*.key", "?*.p12", "?*.pfx", "?*.keystore",
    "id_rsa*", "id_ed25519*", "id_ecdsa*", ".netrc", ".npmrc", ".pypirc", ".htpasswd",
    ".git-credentials", ".aws/credentials", ".docker/config.json", ".kube/config",
)  # fmt: skip
# Credential files in a home folder. They are read only to know what to blank out.
HOME_FILES = (
    ".netrc", ".git-credentials", ".npmrc", ".pypirc", ".aws/credentials", ".docker/config.json",
    ".kube/config", ".config/gh/hosts.yml", ".config/malibu/api_key", ".ssh/id_rsa",
    ".ssh/id_ed25519", ".ssh/id_ecdsa",
)  # fmt: skip
_HARMLESS = (".env.example", ".env.sample", ".env.template", ".env.dist", "*.pub")
_VARIABLE = re.compile(
    r"(^|_)(API_?KEY|ACCESS_KEY|SECRET|TOKEN|PASSWORD|PASSWD|PASSPHRASE|CREDENTIALS?|PRIVATE_KEY)"
    r"(_|$|S$)",
    re.IGNORECASE,
)
_SECRET_NAME = re.compile(
    r"key|secret|token|pass|pwd|auth(?!or)|credential|private|session|cookie|signature|cert",
    re.IGNORECASE,
)
_KEY_VALUE = re.compile(
    r"""(?:export\s+)?["']?(?P<key>[A-Za-z_][\w.-]*)["']?\s*[=:]\s*(?P<value>.*?)\s*,?"""
)
_URL_LOGIN = re.compile(r"[A-Za-z][\w+.-]*://[^\s:/@]*:(?P<password>[^\s@/]+)@")
_BASE64_LINE = re.compile(r"[A-Za-z0-9+/=]{16,}")
_NETRC = {"password", "passwd", "token", "secret"}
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
    # One pass with the longest values first, so that a value inside another one, or inside a
    # mark that was just put in, is never replaced on its own.
    values = sorted({value for value in known if len(value) >= MIN_SECRET}, key=len, reverse=True)
    if values:
        text = re.sub("|".join(map(re.escape, values)), MARK, text)
    return _VALUES.sub(MARK, text)


def secret_values(text: str) -> set[str]:
    """The values in a credential file that must never reach the model.

    It reads the formats these files come in: dotenv, ini, yaml, json, netrc, URLs with a
    password, and private keys. A value counts if its name says it is secret, or if it looks like
    a password or a key. Plain words are left alone, because blanking "localhost" or "production"
    everywhere would make the code unreadable to the model.
    """
    found: set[str] = set()
    lines = [line.strip() for line in text.splitlines()]
    pem = "-----BEGIN" in text
    filled = [line for line in lines if line and line[0] not in "#;"]
    if len(filled) == 1 and not re.search(r"[\s=:]", filled[0]):
        found.add(filled[0])  # a file that holds nothing but a key, like ~/.config/malibu/api_key
    for line in filled:
        for login in _URL_LOGIN.finditer(line):
            found.update((login[0], login["password"]))
        if pem and _BASE64_LINE.fullmatch(line):
            found.add(line)
            continue
        pair = _KEY_VALUE.fullmatch(line)
        if pair:
            key, value = pair["key"], _unquote(pair["value"])
        elif "=" in line:
            key, _, value = line.partition("=")
            value = _unquote(value)
        else:
            pairs = itertools.pairwise(line.split())
            found.update(v for w, v in pairs if w.lower() in _NETRC and _keep(w, v))
            continue
        if _keep(key, value):
            found.add(value)
    return {value for value in found if len(value) >= MIN_SECRET}


def secret_variables(env: Mapping[str, str]) -> set[str]:
    """The values of variables whose names say they hold credentials."""
    return {value for name, value in env.items() if _VARIABLE.search(name) and _keep(name, value)}


def _keep(key: str, value: str) -> bool:
    if len(value) < MIN_SECRET or "${" in value or (value[:1] == "<" and value[-1:] == ">"):
        return False
    if _URL_LOGIN.search(value):
        return True
    if value.isalpha() and len(value) < 12:
        return False  # a word such as "password" or "changeme" would blank too much
    if _SECRET_NAME.search(key):
        return True
    digits, letters = any(c.isdigit() for c in value), any(c.isalpha() for c in value)
    kinds = digits + any(c.islower() for c in value) + any(c.isupper() for c in value)
    kinds += any(not c.isalnum() for c in value)
    return (digits and letters) or (kinds >= 3 and len(value) >= 12)


def _unquote(value: str) -> str:
    value = value.strip()
    if len(value) >= 2 and value[0] in "\"'" and value[-1] == value[0]:
        return value[1:-1]
    return re.split(r"\s+#", value, maxsplit=1)[0].strip()


def clean_env(env: Mapping[str, str], keep: Iterable[str] = ()) -> dict[str, str]:
    """The environment for commands, without variables that look like credentials."""
    kept = set(keep)
    return {k: value for k, value in env.items() if k in kept or not _VARIABLE.search(k)}
