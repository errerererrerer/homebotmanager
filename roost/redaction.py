"""Hiding of secrets in commit texts and recognition of secret file names."""

import re
from collections.abc import Sequence

HIDDEN = "[hidden]"

_TOKENS = re.compile(
    r"(?:(?<![A-Za-z0-9_])|(?<=\\[nrt]))sk-[A-Za-z0-9_-]{20,}"
    r"|AIza[A-Za-z0-9_-]{30,}"
    r"|gh[opusr]_[A-Za-z0-9]{20,}"
    r"|github_pat_[A-Za-z0-9_]{20,}"
    r"|xox[a-z]-[A-Za-z0-9-]{10,}"
    r"|hf_[A-Za-z0-9]{20,}"
    r"|AKIA[A-Z0-9]{16}"
    r"|(?<![0-9])[0-9]{6,12}:[A-Za-z0-9_-]{35,}"
)
_BEARER = re.compile(r"(\bbearer\s{1,8})[A-Za-z0-9._~+/=-]{16,}", flags=re.IGNORECASE)
_URL_PASSWORD = re.compile(r"(://[^\s/:@]{0,256}:)[^\s/@]+@")
_ASSIGNMENT = re.compile(
    r"((?:password|passwd|secret|token|api[_-]?key)[\"']?"
    r"(?:\s{0,8}:\s{0,8}[A-Za-z_][A-Za-z0-9_.\[\]| ]{0,40})?"
    r"\s{0,8}(?::=|==?|:)\s{0,8}[bfru]{0,2})"
    r"([\"'])(?:\\.|(?!\2)[^\\]){8,}(\2|\\?$)",
    flags=re.IGNORECASE,
)

_PEM_BEGIN = re.compile(r"-----BEGIN [A-Z0-9 ]{0,40}PRIVATE KEY(?: BLOCK)?-----")
_PEM_END = re.compile(r"-----END [A-Z0-9 ]{0,40}PRIVATE KEY(?: BLOCK)?-----")
_PEM_HEADER = re.compile(r"(?:Proc-Type|DEK-Info|Version|Comment):")
_BASE64 = re.compile(r"[A-Za-z0-9+/=]+")
_WRAPPING = " \t\r\"'`,;()#*\\"

_SECRET_SUFFIXES = (".env", ".pem", ".key", ".p12", ".pfx", ".jks", ".keystore")
_SECRET_NAMES = frozenset(("id_rsa", "id_ed25519", "id_ecdsa", "id_dsa"))


def _unwrapped(line: str) -> str:
    """Remove quotes, comment marks and string joins around one line of a key."""
    text = line.strip(_WRAPPING)
    for _ in range(3):
        text = text.removesuffix("\\n").removesuffix("\\r").removesuffix(" +").removeprefix("+ ").strip(_WRAPPING)
    return text


def _is_key_line(line: str) -> bool:
    """Return whether a line can belong to a key whose header or footer is visible."""
    text = _unwrapped(line)
    if not line.strip() or _PEM_HEADER.match(text):
        return True
    return _BASE64.fullmatch(text) is not None and (len(text) >= 40 or len(text) % 4 == 0)


def _is_lone_key_line(line: str) -> bool:
    """Recognize a full line from the middle of a key without its header or footer."""
    text = _unwrapped(line)
    return (
        60 <= len(text) <= 76
        and _BASE64.fullmatch(text) is not None
        and any(char.islower() for char in text)
        and any(char.isupper() for char in text)
        and any(char.isdigit() for char in text)
    )


def _hide_keys(lines: Sequence[str]) -> list[str]:
    """Hide private key blocks, also when only a part of a block is visible."""
    result = list(lines)
    inside = False
    for number, line in enumerate(lines):
        begin = _PEM_BEGIN.search(line)
        end = _PEM_END.search(line)
        if begin is not None:
            closed = end is not None and end.start() > begin.start()
            tail = line[end.end() :] if closed and end is not None else ""
            result[number] = line[: begin.start()] + HIDDEN + tail
            inside = not closed
        elif end is not None:
            result[number] = HIDDEN + line[end.end() :]
            previous = number - 1
            while not inside and previous >= 0 and _is_key_line(lines[previous]):
                result[previous] = HIDDEN
                previous -= 1
            inside = False
        elif inside and _is_key_line(line):
            result[number] = HIDDEN
        else:
            inside = False
            if _is_lone_key_line(line):
                result[number] = HIDDEN
    return result


def redact_lines(lines: Sequence[str]) -> list[str]:
    """Return consecutive lines with every recognized secret replaced."""
    result = []
    for line in _hide_keys(lines):
        text = _TOKENS.sub(HIDDEN, line)
        text = _BEARER.sub(rf"\1{HIDDEN}", text)
        text = _URL_PASSWORD.sub(rf"\1{HIDDEN}@", text)
        result.append(_ASSIGNMENT.sub(rf"\1\2{HIDDEN}\3", text))
    return result


def redact_text(text: str) -> str:
    """Return a multi-line text with every recognized secret replaced."""
    return "\n".join(redact_lines(text.split("\n")))


def is_secret_path(path: str) -> bool:
    """Return whether a file name or folder means that its content is secret."""
    *folders, name = path.lower().split("/")
    return "secrets" in folders or name in _SECRET_NAMES or name.startswith(".env.") or name.endswith(_SECRET_SUFFIXES)
