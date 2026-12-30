"""Tests for Telegram text splitting and sending."""

import io
import json
import logging
import urllib.error
import urllib.request
from pathlib import Path
from unittest.mock import Mock, patch

import pytest

from homebotmanager.telegram import SendResult, TelegramSender, split_text


def test_split_text_keeps_short_text_together() -> None:
    """A short message is returned as one unchanged part."""
    assert split_text("Hello") == ["Hello"]
    assert not split_text("")


def test_split_text_uses_a_utf16_limit() -> None:
    """ASCII text is cut at exactly four thousand characters."""
    text = "a" * 4001

    parts = split_text(text)

    assert [len(part) for part in parts] == [4000, 1]
    assert "".join(parts) == text


def test_split_text_prefers_the_last_line_end() -> None:
    """A long message is cut after its last complete line in the part."""
    text = "first line\nsecond line\nthird"

    assert split_text(text, limit=24) == ["first line\nsecond line\n", "third"]


def test_split_text_does_not_split_emoji() -> None:
    """Emoji outside the BMP count as two UTF-16 units and stay intact."""
    text = "😀" * 2001

    parts = split_text(text)

    assert [len(part) for part in parts] == [2000, 1]
    assert "".join(parts) == text
    assert all(len(part.encode("utf-16-le")) // 2 <= 4000 for part in parts)


def test_split_text_omits_whitespace_only_parts() -> None:
    """Whitespace-only input and whitespace-only chunks produce no parts."""
    assert not split_text(" \t\n ")
    assert split_text("a\n" + " " * 4000 + "\nb") == ["a\n", "\nb"]


@pytest.mark.parametrize("limit", [0, -1])
def test_split_text_rejects_a_nonpositive_limit(limit: int) -> None:
    """A nonpositive limit cannot make progress and is rejected."""
    with pytest.raises(ValueError, match="limit"):
        split_text("text", limit=limit)


def test_split_text_rejects_a_limit_smaller_than_a_character() -> None:
    """An emoji cannot be cut to fit a one-unit limit."""
    with pytest.raises(ValueError, match="character"):
        split_text("😀", limit=1)


def _response(status: int, body: bytes) -> Mock:
    """Build a response double with a status and one byte payload."""
    response = Mock()
    response.status = status
    response.read.return_value = body
    return response


def _write_env(
    tmp_path: Path,
    token: str | None = "test-token",
    users: str | None = "111,222",
) -> None:
    """Write selected Telegram values to the coder bot environment file."""
    lines = [
        f"TELEGRAM_BOT_TOKEN={token}" if token is not None else "",
        f"TELEGRAM_ALLOWED_USERS={users}" if users is not None else "",
    ]
    (tmp_path / "bot-coder.env").write_text("\n".join(lines), encoding="utf-8")


def test_send_posts_json_and_uses_the_first_allowed_user(tmp_path: Path) -> None:
    """One POST contains the exact Telegram URL, chat id and text."""
    _write_env(tmp_path)
    response = _response(200, b'{"ok":true}')
    opener = Mock(return_value=response)
    sender = TelegramSender(tmp_path, opener=opener)

    assert sender.send("bot-coder", "Hello") is SendResult.SENT

    request = opener.call_args.args[0]
    assert request.full_url == "https://api.telegram.org/bottest-token/sendMessage"
    assert request.get_method() == "POST"
    assert json.loads(request.data) == {"chat_id": "111", "text": "Hello"}
    assert opener.call_args.kwargs == {"timeout": 30.0}
    response.close.assert_called_once_with()


def test_send_encodes_url_delimiters_in_the_token(tmp_path: Path) -> None:
    """URL delimiters in a credential cannot change the Telegram request target."""
    _write_env(tmp_path, token="abc/def?ghi")
    opener = Mock(return_value=_response(200, b'{"ok":true}'))

    assert TelegramSender(tmp_path, opener=opener).send("bot-coder", "Hello") is SendResult.SENT

    request = opener.call_args.args[0]
    assert request.full_url == "https://api.telegram.org/botabc%2Fdef%3Fghi/sendMessage"


def test_send_rereads_credentials_for_each_request(tmp_path: Path) -> None:
    """A later send uses the current token and first allowed user."""
    _write_env(tmp_path, token="first-token", users="111")
    opener = Mock(side_effect=[_response(200, b'{"ok":true}'), _response(200, b'{"ok":true}')])
    sender = TelegramSender(tmp_path, opener=opener)
    assert sender.send("bot-coder", "first") is SendResult.SENT

    _write_env(tmp_path, token="second-token", users="222,333")
    assert sender.send("bot-coder", "second") is SendResult.SENT

    requests = [call.args[0] for call in opener.call_args_list]
    assert [request.full_url for request in requests] == [
        "https://api.telegram.org/botfirst-token/sendMessage",
        "https://api.telegram.org/botsecond-token/sendMessage",
    ]
    assert [json.loads(request.data)["chat_id"] for request in requests] == ["111", "222"]


def test_send_refuses_an_unknown_bot_without_a_request(tmp_path: Path) -> None:
    """A name outside the closed registry is refused before file or network access."""
    opener = Mock()

    assert TelegramSender(tmp_path, opener=opener).send("unknown", "Hello") is SendResult.REFUSED
    opener.assert_not_called()


def test_send_uses_only_the_configured_bot_names(tmp_path: Path) -> None:
    """A configured bot is sent while a default bot outside the list is refused before file access."""
    _write_env(tmp_path)
    opener = Mock(return_value=_response(200, b'{"ok":true}'))
    sender = TelegramSender(tmp_path, opener=opener, bots=["bot-coder"])

    assert sender.send("bot-coder", "Hello") is SendResult.SENT
    with patch("homebotmanager.telegram._read_env") as read_env:
        assert sender.send("bot-planner", "Hello") is SendResult.REFUSED

    read_env.assert_not_called()
    opener.assert_called_once()


def test_send_refuses_a_missing_environment_file(tmp_path: Path) -> None:
    """A missing bot environment file refuses sending without a request."""
    opener = Mock()

    assert TelegramSender(tmp_path, opener=opener).send("bot-coder", "Hello") is SendResult.REFUSED
    opener.assert_not_called()


@pytest.mark.parametrize(("token", "users"), [(None, "111"), ("test-token", None), ("", "111"), ("test-token", "")])
def test_send_refuses_incomplete_credentials(tmp_path: Path, token: str | None, users: str | None) -> None:
    """A missing token or allowed-user value refuses sending without a request."""
    _write_env(tmp_path, token=token, users=users)
    opener = Mock()

    assert TelegramSender(tmp_path, opener=opener).send("bot-coder", "Hello") is SendResult.REFUSED
    opener.assert_not_called()


@pytest.mark.parametrize(
    ("status", "expected"),
    [
        (200, SendResult.SENT),
        (429, SendResult.RETRY),
        (500, SendResult.RETRY),
        (400, SendResult.REFUSED),
        (401, SendResult.REFUSED),
    ],
)
def test_send_maps_response_status(tmp_path: Path, status: int, expected: SendResult) -> None:
    """HTTP statuses map to sent, retry or refused and always close the response."""
    _write_env(tmp_path)
    body = b'{"ok":true}' if status == 200 else b"{}"
    response = _response(status, body)

    result = TelegramSender(tmp_path, opener=Mock(return_value=response)).send("bot-coder", "Hello")

    assert result is expected
    response.close.assert_called_once_with()


@pytest.mark.parametrize(
    ("status", "expected"),
    [(429, SendResult.RETRY), (500, SendResult.RETRY), (400, SendResult.REFUSED), (401, SendResult.REFUSED)],
)
def test_send_closes_http_errors(tmp_path: Path, status: int, expected: SendResult) -> None:
    """HTTPError responses and their bodies are closed while mapping the status."""
    _write_env(tmp_path)
    body = io.BytesIO(b"failure")
    error = urllib.error.HTTPError("https://api.telegram.org/bottest-token/sendMessage", status, "failure", {}, body)

    result = TelegramSender(tmp_path, opener=Mock(side_effect=error)).send("bot-coder", "Hello")

    assert result is expected
    assert error.closed is True
    assert body.closed is True


@pytest.mark.parametrize("error", [urllib.error.URLError("offline"), TimeoutError("timed out")])
def test_send_maps_transport_errors_to_retry(tmp_path: Path, error: Exception) -> None:
    """Network and timeout failures are retryable without exposing their text."""
    _write_env(tmp_path)

    result = TelegramSender(tmp_path, opener=Mock(side_effect=error)).send("bot-coder", "Hello")

    assert result is SendResult.RETRY


@pytest.mark.parametrize("body", [b"not json", b"\xff", b"[]", b"{}"])
def test_send_maps_unreadable_responses_to_retry(tmp_path: Path, body: bytes) -> None:
    """Malformed JSON and a missing response object are retryable and closed."""
    _write_env(tmp_path)
    response = _response(200, body)

    result = TelegramSender(tmp_path, opener=Mock(return_value=response)).send("bot-coder", "Hello")

    assert result is SendResult.RETRY
    response.close.assert_called_once_with()


def test_send_refuses_a_readable_negative_telegram_result(tmp_path: Path) -> None:
    """A valid Telegram response with ok false is a refusal, not a retry."""
    _write_env(tmp_path)
    response = _response(200, b'{"ok":false}')

    result = TelegramSender(tmp_path, opener=Mock(return_value=response)).send("bot-coder", "Hello")

    assert result is SendResult.REFUSED
    response.close.assert_called_once_with()


def test_send_does_not_expose_the_token(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    """The credential remains absent from logs, results and the sender representation."""
    token = "private-test-token"
    _write_env(tmp_path, token=token)
    sender = TelegramSender(tmp_path, opener=Mock(side_effect=urllib.error.URLError(token)))

    with caplog.at_level(logging.DEBUG):
        result = sender.send("bot-coder", "Hello")

    assert result is SendResult.RETRY
    assert token not in caplog.text
    assert token not in str(result)
    assert repr(sender) == "TelegramSender()"
    assert token not in repr(sender)


def test_sender_uses_the_shared_safe_opener(tmp_path: Path) -> None:
    """The sender delegates proxy and redirect policy to the existing opener."""
    opener = Mock()
    with patch("homebotmanager.telegram._get_opener", return_value=opener) as get_opener:
        TelegramSender(tmp_path)

    get_opener.assert_called_once_with(None)
