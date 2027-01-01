"""Tests for hiding secrets in commit texts; every sample is joined from pieces."""

import time

import pytest

from roost.redaction import HIDDEN, is_secret_path, redact_lines, redact_text

_BEGIN = "-----BEGIN " + "PRIVATE KEY-----"
_END = "-----END " + "PRIVATE KEY-----"
_KEY_LINE = "MIIEvQIBADANBgkqhkiG9w0BAQEFAASCBKcwggSjAgEAAoIBAQC7" + "VJTUt9Us"


@pytest.mark.parametrize(
    "secret",
    [
        "sk-" + "a1B2" * 10,
        "sk-ant-" + "api03-" + "x" * 30,
        "sk-or-v1-" + "0f" * 32,
        "AIza" + "Sy" * 18,
        *(prefix + "_" + "Ab1" * 12 for prefix in ("ghp", "gho", "ghu", "ghs", "ghr", "github_pat")),
        "xoxb-" + "123456-" + "abcdef",
        "hf_" + "Qw3" * 11,
        "AKIA" + "ABCD1234" * 2,
        "1234567890:" + "AAb-_" * 7,
    ],
)
def test_known_tokens_are_hidden(secret: str) -> None:
    """Each known token disappears and the text around it stays."""
    assert redact_text(f"key {secret}, next") == f"key {HIDDEN}, next"
    assert redact_text(f"line\\n{secret}") == f"line\\n{HIDDEN}"


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Authorization: Bearer " + "abcd" * 5, f"Authorization: Bearer {HIDDEN}"),
        ("the Bearer token is checked", "the Bearer token is checked"),
        ("git clone https://user:" + "pass@host/x", f"git clone https://user:{HIDDEN}@host/x"),
        ("http://127.0.0.1:8650/v1", "http://127.0.0.1:8650/v1"),
        ('DB_PASSWORD = "' + 'long-value"', f'DB_PASSWORD = "{HIDDEN}"'),
        ("api_key: '" + "12345678'", f"api_key: '{HIDDEN}'"),
        ("api_key: '1234567'", "api_key: '1234567'"),
        ('{"access_token": "' + 'abcdefgh", "a": 1}', f'{{"access_token": "{HIDDEN}", "a": 1}}'),
        ('val botToken: String = "' + 'abcdefgh"', f'val botToken: String = "{HIDDEN}"'),
        ('secret = b"' + 'abc\\"defgh" # x', f'secret = b"{HIDDEN}" # x'),
        ('token = "' + "unfinished value", f'token = "{HIDDEN}'),
        ("token = read_token(path)", "token = read_token(path)"),
        ('tokens_label = "Long visible label"', 'tokens_label = "Long visible label"'),
        ("task" + "-with-a-really-long-name-here", "task" + "-with-a-really-long-name-here"),
        ("0f" * 32, "0f" * 32),
    ],
)
def test_contexts_are_recognized(text: str, expected: str) -> None:
    """Values are hidden by context, and ordinary code stays visible."""
    assert redact_text(text) == expected


@pytest.mark.parametrize(
    ("lines", "expected"),
    [
        (["a = 1", _BEGIN, _KEY_LINE, "", "abcd", _END, "b = 2"], ["a = 1", *[HIDDEN] * 5, "b = 2"]),
        ([_BEGIN, "Proc-Type: 4,ENCRYPTED", "DEK-Info: AES", _KEY_LINE], [HIDDEN] * 4),
        (["x = 1", "abcd", "QUJD", _END], ["x = 1", *[HIDDEN] * 3]),
        (["x = 1", _KEY_LINE, "y = 2"], ["x = 1", HIDDEN, "y = 2"]),
        ([f'  "{_KEY_LINE}\\n" +'], [HIDDEN]),
        ([f'KEY = "{_BEGIN}\\n{_KEY_LINE}\\n{_END}"'], [f'KEY = "{HIDDEN}"']),
        ([f'if text.startswith("{_BEGIN}"):', "    parse(text)", "abcd"], None),
    ],
)
def test_private_keys_are_hidden_also_in_parts(lines: list[str], expected: list[str] | None) -> None:
    """Every visible part of a key is hidden, but a mention does not hide later code."""
    result = redact_lines(lines)
    if expected is None:
        assert result == [f'if text.startswith("{HIDDEN}', *lines[1:]]
    else:
        assert result == expected


@pytest.mark.parametrize("filler", ["a", "a:", "token=", "://", "+", "'", " ", "\\", "sk-", "://a:"])
def test_long_lines_are_processed_quickly(filler: str) -> None:
    """A very long line does not slow the patterns and its secret is still hidden."""
    secret = "ghp_" + "Ab1" * 12
    line = filler * (100_000 // len(filler)) + " " + secret
    started = time.monotonic()
    result = redact_text(line)
    assert time.monotonic() - started < 2
    assert secret not in result


@pytest.mark.parametrize(
    "path",
    [
        *(".env", "a/.env.local", "bot.env", "a/b.pem", "x.key", "x.p12", "x.pfx", "x.jks", "debug.keystore"),
        *("id_rsa", "ssh/id_ed25519", "secrets/readme.txt", "a/secrets/b/c", "A/Server.PEM"),
    ],
)
def test_secret_files_are_recognized(path: str) -> None:
    """Names and folders that hold secrets are recognized anywhere in a path."""
    assert is_secret_path(path) is True


@pytest.mark.parametrize("path", ["README.md", "secrets.py", "environment.py", "keys/public.txt", "a.envelope", "env"])
def test_ordinary_files_stay_visible(path: str) -> None:
    """Similar names are not treated as secret files."""
    assert is_secret_path(path) is False
