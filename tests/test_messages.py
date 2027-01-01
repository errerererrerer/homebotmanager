"""Tests for read-only Telegram message pages and their signed endpoint."""

import base64
import sqlite3
import time
from contextlib import closing
from pathlib import Path
from unittest.mock import Mock, patch

import pytest
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
from fastapi import FastAPI
from fastapi.testclient import TestClient

from roost.app import create_app
from roost.config import DEFAULT_BOTS, BotConfig, RepoConfig, Settings
from roost.messages import (
    NOTE_INTRO,
    BotMessage,
    MessagePage,
    NoticeMessagePage,
    NoteStyle,
    read_messages,
    read_notice_messages,
    create_router,
    _fetch_rows,
)
from roost.security import (
    DEVICE_HEADER,
    KEY_HEADER,
    NONCE_HEADER,
    SIGNATURE_HEADER,
    TIME_HEADER,
    canonical_request,
)
from roost.store import Phone, save_phone


def _row(identifier: int, role: str, content: str | None, **options: object) -> tuple[object, ...]:
    """Build one message row with concise defaults for optional columns."""
    return (
        identifier,
        options.get("session", "telegram-session"),
        role,
        content,
        options.get("timestamp", 100.0),
        options.get("platform"),
        options.get("summary", 0),
        options.get("active", 1),
        options.get("compacted", 0),
        options.get("uid"),
    )


def _create_database(path: Path, sessions: list[tuple[str, str]], messages: list[tuple[object, ...]]) -> None:
    """Create a real SQLite bot database with the planned schema."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(path)) as connection:
        connection.executescript("""
            CREATE TABLE sessions (id TEXT PRIMARY KEY, source TEXT NOT NULL);
            CREATE TABLE messages (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                session_id TEXT NOT NULL,
                role TEXT NOT NULL,
                content TEXT,
                timestamp REAL NOT NULL,
                platform_message_id TEXT,
                _compressed_summary INTEGER NOT NULL DEFAULT 0,
                active INTEGER NOT NULL DEFAULT 1,
                compacted INTEGER NOT NULL DEFAULT 0,
                message_uid TEXT
            );
            """)
        connection.executemany("INSERT INTO sessions (id, source) VALUES (?, ?)", sessions)
        connection.executemany(
            """
            INSERT INTO messages (
                id, session_id, role, content, timestamp, platform_message_id,
                _compressed_summary, active, compacted, message_uid
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            messages,
        )
        connection.commit()


def _insert_message(database: Path, identifier: int, content: str) -> None:
    """Add one committed assistant row to exercise a concurrent notice read."""
    with closing(sqlite3.connect(database)) as connection:
        connection.execute(
            """
            INSERT INTO messages (id, session_id, role, content, timestamp)
            VALUES (?, 'telegram-session', 'assistant', ?, 200.0)
            """,
            (identifier, content),
        )
        connection.commit()


def _message_app(
    tmp_path: Path, bots: tuple[BotConfig, ...] = DEFAULT_BOTS
) -> tuple[FastAPI, ec.EllipticCurvePrivateKey]:
    """Create the composed application with one signed phone and note settings."""
    settings = Settings("127.0.0.1", 8650, tmp_path / "bots", tmp_path / "state", "NOTE: ", " ASIDE", bots=bots)
    device_key = ec.generate_private_key(ec.SECP256R1())
    approval_key = ec.generate_private_key(ec.SECP256R1())
    device_public = base64.b64encode(
        device_key.public_key().public_bytes(Encoding.DER, PublicFormat.SubjectPublicKeyInfo)
    ).decode("ascii")
    approval_public = base64.b64encode(
        approval_key.public_key().public_bytes(Encoding.DER, PublicFormat.SubjectPublicKeyInfo)
    ).decode("ascii")
    save_phone(
        settings.state_dir,
        Phone("message-phone", device_public, approval_public, "Message phone"),
    )
    return create_app(settings), device_key


def _message_headers(private_key: ec.EllipticCurvePrivateKey, path: str, nonce: str) -> dict[str, str]:
    """Sign one empty-body GET using the exact path and query sent by the client."""
    timestamp = int(time.time())
    signature = private_key.sign(
        canonical_request("GET", path, timestamp, nonce, b""),
        ec.ECDSA(hashes.SHA256()),
    )
    return {
        DEVICE_HEADER: "message-phone",
        KEY_HEADER: "device",
        TIME_HEADER: str(timestamp),
        NONCE_HEADER: nonce,
        SIGNATURE_HEADER: base64.b64encode(signature).decode("ascii"),
    }


def _stats_request(tmp_path: Path, response_stats: Mock, now: float, style: NoteStyle) -> dict[str, object]:
    """Request one unsigned test router page with a controlled message age."""
    app = FastAPI()
    app.include_router(
        create_router(
            tmp_path / "bots",
            style,
            bots=("bot-coder",),
            response_stats=response_stats,
        )
    )
    with patch("roost.messages.time.time", return_value=now), TestClient(app) as client:
        response = client.get("/v1/messages/bot-coder")
    assert response.status_code == 200
    return response.json()


def test_messages_endpoint_returns_three_authors_with_integer_times(tmp_path: Path) -> None:
    """The signed endpoint exposes the public message shape and integer epoch times."""
    _create_database(
        tmp_path / "bots" / "bot-coder" / "state.db",
        [("telegram-session", "telegram")],
        [
            _row(1, "assistant", "bot answer", timestamp=10.9),
            _row(2, "user", "telegram question", platform="tg-2", timestamp=20.9),
            _row(3, "user", "NOTE: report ASIDE hidden", timestamp=30.9),
        ],
    )
    app, private_key = _message_app(tmp_path)
    path = "/v1/messages/bot-coder"

    with TestClient(app) as client:
        response = client.get(path, headers=_message_headers(private_key, path, "messages-full-0001"))

    assert response.status_code == 200
    assert response.json() == {
        "messages": [
            {"id": 1, "author": "bot", "text": "bot answer", "time": 10},
            {"id": 2, "author": "user", "text": "telegram question", "time": 20},
            {"id": 3, "author": "script", "text": "report", "time": 30},
        ],
        "last_id": 3,
        "more": False,
    }


def test_messages_endpoint_applies_after_and_limit(tmp_path: Path) -> None:
    """The signed query selects one numeric page and preserves pagination state."""
    _create_database(
        tmp_path / "bots" / "bot-coder" / "state.db",
        [("telegram-session", "telegram")],
        [_row(identifier, "assistant", f"message {identifier}") for identifier in range(1, 6)],
    )
    app, private_key = _message_app(tmp_path)
    path = "/v1/messages/bot-coder?after=1&limit=2"

    with TestClient(app) as client:
        response = client.get(path, headers=_message_headers(private_key, path, "messages-page-0001"))

    assert response.status_code == 200
    assert response.json() == {
        "messages": [
            {"id": 2, "author": "bot", "text": "message 2", "time": 100},
            {"id": 3, "author": "bot", "text": "message 3", "time": 100},
        ],
        "last_id": 3,
        "more": True,
    }


def test_messages_endpoint_requires_signature(tmp_path: Path) -> None:
    """The messages route remains behind the global device-key authentication."""
    app, _ = _message_app(tmp_path)

    with TestClient(app) as client:
        response = client.get("/v1/messages/bot-coder")

    assert (response.status_code, response.json()) == (401, {"detail": "unauthorized"})


def test_messages_endpoint_rejects_signature_for_different_query(tmp_path: Path) -> None:
    """A signature for another after value cannot authorize this request."""
    app, private_key = _message_app(tmp_path)
    signed_path = "/v1/messages/bot-coder?after=1&limit=2"
    requested_path = "/v1/messages/bot-coder?after=2&limit=2"

    with TestClient(app) as client:
        response = client.get(
            requested_path,
            headers=_message_headers(private_key, signed_path, "messages-query-0001"),
        )

    assert (response.status_code, response.json()) == (401, {"detail": "unauthorized"})


def test_messages_endpoint_rejects_unknown_bot(tmp_path: Path) -> None:
    """A bot outside the closed registry receives the generic not-found response."""
    app, private_key = _message_app(tmp_path)
    path = "/v1/messages/unknown-bot"

    with TestClient(app) as client:
        response = client.get(path, headers=_message_headers(private_key, path, "messages-unknown-0001"))

    assert (response.status_code, response.json()) == (404, {"detail": "unknown bot"})


def test_messages_endpoint_accepts_a_bot_from_configured_list(tmp_path: Path) -> None:
    """The signed messages route reads a bot present only in settings."""
    _create_database(
        tmp_path / "bots" / "bot-alpha" / "state.db",
        [("telegram-session", "telegram")],
        [_row(1, "assistant", "configured answer")],
    )
    bots = (BotConfig(name="bot-alpha", port=8651, label="Alpha"),)
    app, private_key = _message_app(tmp_path, bots=bots)
    path = "/v1/messages/bot-alpha"

    with TestClient(app) as client:
        response = client.get(path, headers=_message_headers(private_key, path, "messages-configured-0001"))

    assert response.status_code == 200
    assert response.json() == {
        "messages": [{"id": 1, "author": "bot", "text": "configured answer", "time": 100}],
        "last_id": 1,
        "more": False,
    }


def test_messages_endpoint_rejects_a_default_bot_outside_configured_list(tmp_path: Path) -> None:
    """A default bot outside the configured list is refused before reading its database."""
    bots = (BotConfig(name="bot-alpha", port=8651, label="Alpha"),)
    app, private_key = _message_app(tmp_path, bots=bots)
    path = "/v1/messages/bot-coder"

    with TestClient(app) as client:
        response = client.get(path, headers=_message_headers(private_key, path, "messages-outside-0001"))

    assert (response.status_code, response.json()) == (404, {"detail": "unknown bot"})


def test_messages_endpoint_reports_missing_database(tmp_path: Path) -> None:
    """An unavailable bot database becomes a sanitized service-unavailable response."""
    app, private_key = _message_app(tmp_path)
    path = "/v1/messages/bot-coder"

    with TestClient(app) as client:
        response = client.get(path, headers=_message_headers(private_key, path, "messages-missing-0001"))

    assert (response.status_code, response.json()) == (503, {"detail": "unavailable"})


@pytest.mark.parametrize("query", ["limit=0", "limit=51", "after=-1"])
def test_messages_endpoint_rejects_invalid_pagination(tmp_path: Path, query: str) -> None:
    """Query boundaries use the application's generic validation response."""
    app, private_key = _message_app(tmp_path)
    path = f"/v1/messages/bot-coder?{query}"

    with TestClient(app) as client:
        response = client.get(path, headers=_message_headers(private_key, path, "messages-invalid-0001"))

    assert (response.status_code, response.json()) == (422, {"detail": "invalid request"})


def test_read_messages_returns_three_authors_and_cleans_script_text(tmp_path: Path) -> None:
    """Assistant, Telegram user and prefixed script rows have distinct authors."""
    database = tmp_path / "bot-coder" / "state.db"
    _create_database(
        database,
        [("telegram-session", "telegram")],
        [
            _row(1, "assistant", "bot answer", timestamp=10.0),
            _row(2, "user", "telegram question", platform="tg-2", timestamp=20.0),
            _row(3, "user", "NOTE: report ASIDE hidden", timestamp=30.0),
        ],
    )
    before = database.read_bytes()

    page = read_messages(tmp_path, "bot-coder", None, 10, NoteStyle("NOTE: ", " ASIDE"))

    assert page == MessagePage(
        messages=[
            BotMessage(1, "bot", "bot answer", 10.0),
            BotMessage(2, "user", "telegram question", 20.0),
            BotMessage(3, "script", "report", 30.0),
        ],
        last_id=3,
        more=False,
    )
    assert database.read_bytes() == before


def test_read_messages_filters_internal_rows_and_deduplicates_uid(tmp_path: Path) -> None:
    """Only public Telegram rows survive source, role, content and dedup filters."""
    database = tmp_path / "bot-coder" / "state.db"
    _create_database(
        database,
        [("telegram-session", "telegram"), ("api-session", "api_server")],
        [
            _row(1, "assistant", "visible", active=0, compacted=1),
            _row(2, "tool", "internal", platform="tg-2"),
            _row(3, "session_meta", "internal"),
            _row(4, "user", "   ", platform="tg-4"),
            _row(5, "user", None, platform="tg-5"),
            _row(6, "assistant", "compressed", summary=1),
            _row(7, "assistant", "old duplicate", uid="same"),
            _row(8, "assistant", "new duplicate", uid="same"),
            _row(9, "assistant", "other source", session="api-session"),
        ],
    )

    page = read_messages(tmp_path, "bot-coder", None, 20, NoteStyle("NOTE: ", ""))

    assert page == MessagePage(
        messages=[
            BotMessage(1, "bot", "visible", 100.0),
            BotMessage(7, "bot", "old duplicate", 100.0),
        ],
        last_id=7,
        more=False,
    )


def test_read_messages_latest_limit_is_oldest_first(tmp_path: Path) -> None:
    """The latest two rows are returned in chronological order."""
    database = tmp_path / "bot-coder" / "state.db"
    _create_database(
        database,
        [("telegram-session", "telegram")],
        [_row(identifier, "assistant", f"message {identifier}") for identifier in range(1, 6)],
    )

    page = read_messages(tmp_path, "bot-coder", None, 2, NoteStyle("", ""))

    assert page == MessagePage(
        messages=[
            BotMessage(4, "bot", "message 4", 100.0),
            BotMessage(5, "bot", "message 5", 100.0),
        ],
        last_id=5,
        more=False,
    )


def test_read_messages_after_pages_and_empty_page(tmp_path: Path) -> None:
    """Numeric pages advance from after and report a full page with more."""
    database = tmp_path / "bot-coder" / "state.db"
    _create_database(
        database,
        [("telegram-session", "telegram")],
        [_row(identifier, "assistant", f"message {identifier}") for identifier in range(1, 6)],
    )
    style = NoteStyle("", "")

    first = read_messages(tmp_path, "bot-coder", 1, 2, style)
    second = read_messages(tmp_path, "bot-coder", 3, 2, style)
    empty = read_messages(tmp_path, "bot-coder", 5, 2, style)

    assert first == MessagePage(
        [BotMessage(2, "bot", "message 2", 100.0), BotMessage(3, "bot", "message 3", 100.0)],
        last_id=3,
        more=True,
    )
    assert second == MessagePage(
        [BotMessage(4, "bot", "message 4", 100.0), BotMessage(5, "bot", "message 5", 100.0)],
        last_id=5,
        more=True,
    )
    assert empty == MessagePage([], last_id=5, more=False)


def test_read_messages_after_beyond_sequence_uses_latest(tmp_path: Path) -> None:
    """An after value beyond sqlite_sequence restarts from the latest page."""
    database = tmp_path / "bot-coder" / "state.db"
    _create_database(database, [("telegram-session", "telegram")], [_row(1, "assistant", "latest")])

    page = read_messages(tmp_path, "bot-coder", 99, 1, NoteStyle("", ""))

    assert page == MessagePage([BotMessage(1, "bot", "latest", 100.0)], last_id=1, more=False)


def test_read_messages_empty_database_has_zero_last_id(tmp_path: Path) -> None:
    """A schema-valid database without rows has an empty page at zero."""
    database = tmp_path / "bot-coder" / "state.db"
    _create_database(database, [("telegram-session", "telegram")], [])

    page = read_messages(tmp_path, "bot-coder", None, 2, NoteStyle("", ""))

    assert page == MessagePage([], last_id=0, more=False)
    assert read_messages(tmp_path, "bot-coder", 99, 2, NoteStyle("", "")) == MessagePage([], last_id=0, more=False)


def test_read_messages_cleans_last_aside_and_hides_internal_scripts(tmp_path: Path) -> None:
    """Script cleanup uses the last aside and hides markers and unprefixed rows."""
    database = tmp_path / "bot-coder" / "state.db"
    _create_database(
        database,
        [("telegram-session", "telegram")],
        [
            _row(1, "user", "NOTE: one ASIDE two ASIDE three"),
            _row(2, "user", "NOTE: plain report"),
            _row(3, "user", "NOTE: [roost] internal"),
            _row(4, "user", "unprefixed"),
            _row(5, "user", f"NOTE: [earlier] {NOTE_INTRO}"),
        ],
    )

    page = read_messages(tmp_path, "bot-coder", 0, 5, NoteStyle("NOTE: ", " ASIDE"))

    assert page == MessagePage(
        messages=[
            BotMessage(1, "script", "one ASIDE two", 100.0),
            BotMessage(2, "script", "plain report", 100.0),
        ],
        last_id=5,
        more=True,
    )


def test_read_messages_empty_prefix_hides_all_script_rows(tmp_path: Path) -> None:
    """An empty script prefix suppresses script rows without hiding other authors."""
    database = tmp_path / "bot-coder" / "state.db"
    _create_database(
        database,
        [("telegram-session", "telegram")],
        [_row(1, "assistant", "bot"), _row(2, "user", "NOTE: hidden")],
    )

    page = read_messages(tmp_path, "bot-coder", None, 2, NoteStyle("", ""))

    assert page == MessagePage([BotMessage(1, "bot", "bot", 100.0)], last_id=2, more=False)


def test_read_messages_truncates_long_script_text(tmp_path: Path) -> None:
    """A cleaned script is capped at 20000 characters including the ellipsis."""
    database = tmp_path / "bot-coder" / "state.db"
    _create_database(
        database,
        [("telegram-session", "telegram")],
        [_row(1, "user", "NOTE: " + "x" * 20001)],
    )

    page = read_messages(tmp_path, "bot-coder", None, 1, NoteStyle("NOTE: ", ""))

    assert page == MessagePage([BotMessage(1, "script", "x" * 19999 + "…", 100.0)], last_id=1, more=False)


@pytest.mark.parametrize("bot", ["", ".", "..", "../x", "bot/x", "bot\\x", "bot\0x"])
def test_read_messages_rejects_invalid_bot_names(tmp_path: Path, bot: str) -> None:
    """Invalid bot names cannot select a database outside the bots directory."""
    with pytest.raises(ValueError, match="Invalid bot name"):
        read_messages(tmp_path, bot, None, 2, NoteStyle("", ""))


def test_read_messages_returns_none_for_missing_file(tmp_path: Path) -> None:
    """A missing state database is reported as unavailable."""
    assert read_messages(tmp_path, "bot-coder", None, 2, NoteStyle("", "")) is None


def test_read_messages_returns_none_without_messages_table(tmp_path: Path) -> None:
    """A database without the messages table is reported as unavailable."""
    database = tmp_path / "bot-coder" / "state.db"
    database.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(database)) as connection:
        connection.executescript("CREATE TABLE other (value INTEGER);")
        connection.commit()

    assert read_messages(tmp_path, "bot-coder", None, 2, NoteStyle("", "")) is None


def test_read_notice_messages_without_after_returns_current_cursor(tmp_path: Path) -> None:
    """The first notice read starts at the current sequence without history."""
    database = tmp_path / "bot-coder" / "state.db"
    _create_database(
        database,
        [("telegram-session", "telegram")],
        [_row(1, "assistant", "old bot"), _row(2, "user", "old user", platform="tg-2")],
    )

    page = read_notice_messages(tmp_path, "bot-coder", None, 2, NoteStyle("", ""))

    assert page == NoticeMessagePage(messages=[], cursor=2, more=False, reset=False)


def test_read_notice_messages_pages_raw_rows(tmp_path: Path) -> None:
    """Notice pages advance through raw rows and preserve the pagination flag."""
    database = tmp_path / "bot-coder" / "state.db"
    _create_database(
        database,
        [("telegram-session", "telegram")],
        [_row(identifier, "assistant", f"message {identifier}") for identifier in range(1, 4)],
    )
    style = NoteStyle("", "")

    first = read_notice_messages(tmp_path, "bot-coder", 0, 2, style)
    second = read_notice_messages(tmp_path, "bot-coder", 2, 2, style)

    assert first == NoticeMessagePage(
        messages=[BotMessage(1, "bot", "message 1", 100.0), BotMessage(2, "bot", "message 2", 100.0)],
        cursor=2,
        more=True,
        reset=False,
    )
    assert second == NoticeMessagePage(
        messages=[BotMessage(3, "bot", "message 3", 100.0)], cursor=3, more=False, reset=False
    )


def test_read_notice_messages_resets_when_after_exceeds_sequence(tmp_path: Path) -> None:
    """A cursor beyond a replaced database starts at the new current position."""
    database = tmp_path / "bot-coder" / "state.db"
    _create_database(database, [("telegram-session", "telegram")], [_row(1, "assistant", "latest")])

    page = read_notice_messages(tmp_path, "bot-coder", 99, 2, NoteStyle("", ""))

    assert page == NoticeMessagePage(messages=[], cursor=1, more=False, reset=True)


def test_read_notice_messages_preserves_public_authors(tmp_path: Path) -> None:
    """Keep public authors; filtering belongs to read_message_notices, not this read."""
    database = tmp_path / "bot-coder" / "state.db"
    _create_database(
        database,
        [("telegram-session", "telegram")],
        [
            _row(1, "assistant", "bot answer", timestamp=10.0),
            _row(2, "user", "telegram question", platform="tg-2", timestamp=20.0),
            _row(3, "user", "NOTE: report ASIDE hidden", timestamp=30.0),
        ],
    )

    page = read_notice_messages(tmp_path, "bot-coder", 0, 10, NoteStyle("NOTE: ", " ASIDE"))

    assert page == NoticeMessagePage(
        messages=[
            BotMessage(1, "bot", "bot answer", 10.0),
            BotMessage(2, "user", "telegram question", 20.0),
            BotMessage(3, "script", "report", 30.0),
        ],
        cursor=3,
        more=False,
        reset=False,
    )


def test_read_notice_messages_hidden_pages_advance_cursor(tmp_path: Path) -> None:
    """Hidden and filtered rows still advance notice cursors without public messages."""
    database = tmp_path / "bot-coder" / "state.db"
    _create_database(
        database,
        [("telegram-session", "telegram")],
        [
            _row(1, "user", "NOTE: [roost] hidden one"),
            _row(2, "user", "NOTE: [roost] hidden two"),
            _row(3, "tool", "internal"),
            _row(4, "assistant", "compressed", summary=1),
        ],
    )
    style = NoteStyle("NOTE: ", "")

    first = read_notice_messages(tmp_path, "bot-coder", 0, 2, style)
    second = read_notice_messages(tmp_path, "bot-coder", 2, 2, style)

    assert first == NoticeMessagePage(messages=[], cursor=2, more=True, reset=False)
    assert second == NoticeMessagePage(messages=[], cursor=4, more=False, reset=False)


def test_read_notice_messages_trims_note_aside(tmp_path: Path) -> None:
    """A note suffix is trimmed without hiding otherwise public script rows."""
    database = tmp_path / "bot-coder" / "state.db"
    _create_database(
        database,
        [("telegram-session", "telegram")],
        [
            _row(1, "user", "NOTE: first ASIDE for the bot"),
            _row(2, "user", "NOTE: second ASIDE for the bot"),
        ],
    )
    style = NoteStyle("NOTE: ", " ASIDE")

    page = read_notice_messages(tmp_path, "bot-coder", 0, 3, style)

    assert page == NoticeMessagePage(
        messages=[
            BotMessage(1, "script", "first", 100.0),
            BotMessage(2, "script", "second", 100.0),
        ],
        cursor=2,
        more=False,
        reset=False,
    )


def test_read_notice_messages_returns_none_for_missing_file(tmp_path: Path) -> None:
    """A missing notice database is unavailable rather than an exception."""
    assert read_notice_messages(tmp_path, "bot-coder", None, 2, NoteStyle("", "")) is None


def test_read_notice_messages_returns_none_without_schema(tmp_path: Path) -> None:
    """A database without the message schema is unavailable."""
    database = tmp_path / "bot-coder" / "state.db"
    database.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(database)) as connection:
        connection.execute("CREATE TABLE other (value INTEGER)")
        connection.commit()

    assert read_notice_messages(tmp_path, "bot-coder", None, 2, NoteStyle("", "")) is None


def test_read_notice_messages_rejects_sqlite_sequence_without_message_schema(tmp_path: Path) -> None:
    """A leftover SQLite sequence does not make an incompatible schema readable."""
    database = tmp_path / "bot-coder" / "state.db"
    database.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(database)) as connection:
        connection.execute("CREATE TABLE temporary (id INTEGER PRIMARY KEY AUTOINCREMENT)")
        connection.execute("DROP TABLE temporary")
        connection.commit()

    assert read_notice_messages(tmp_path, "bot-coder", None, 2, NoteStyle("", "")) is None


def test_read_notice_messages_returns_none_for_invalid_sqlite(tmp_path: Path) -> None:
    """An invalid SQLite file is reported as unavailable."""
    database = tmp_path / "bot-coder" / "state.db"
    database.parent.mkdir(parents=True, exist_ok=True)
    database.write_bytes(b"not a sqlite database")

    assert read_notice_messages(tmp_path, "bot-coder", None, 2, NoteStyle("", "")) is None


def test_read_notice_messages_includes_row_inserted_before_fetch(tmp_path: Path) -> None:
    """A row committed between the sequence read and row query is not skipped."""
    database = tmp_path / "bot-coder" / "state.db"
    _create_database(database, [("telegram-session", "telegram")], [_row(1, "assistant", "old")])

    def insert_before_fetch(
        connection: sqlite3.Connection, after: int | None, limit: int
    ) -> tuple[list[tuple[int, str, str, float, str | None]], int | None, bool]:
        _insert_message(database, 2, "new")
        return _fetch_rows(connection, after, limit)

    with patch("roost.messages._fetch_rows", new=insert_before_fetch):
        page = read_notice_messages(tmp_path, "bot-coder", 1, 10, NoteStyle("", ""))

    assert page == NoticeMessagePage(messages=[BotMessage(2, "bot", "new", 200.0)], cursor=2, more=False, reset=False)


def test_read_notice_messages_defers_row_inserted_after_fetch(tmp_path: Path) -> None:
    """A row committed after the row query remains available at the next cursor."""
    database = tmp_path / "bot-coder" / "state.db"
    _create_database(database, [("telegram-session", "telegram")], [_row(1, "assistant", "old")])

    def insert_after_fetch(
        connection: sqlite3.Connection, after: int | None, limit: int
    ) -> tuple[list[tuple[int, str, str, float, str | None]], int | None, bool]:
        result = _fetch_rows(connection, after, limit)
        _insert_message(database, 2, "new")
        return result

    with patch("roost.messages._fetch_rows", new=insert_after_fetch):
        first = read_notice_messages(tmp_path, "bot-coder", 1, 10, NoteStyle("", ""))
    second = read_notice_messages(tmp_path, "bot-coder", 1, 10, NoteStyle("", ""))

    assert first == NoticeMessagePage(messages=[], cursor=1, more=False, reset=False)
    assert second == NoticeMessagePage(messages=[BotMessage(2, "bot", "new", 200.0)], cursor=2, more=False, reset=False)


def test_messages_endpoint_adds_stats_only_to_bot_messages(tmp_path: Path) -> None:
    """A page reads one bot ID set and attaches stats only to the bot author."""
    _create_database(
        tmp_path / "bots" / "bot-coder" / "state.db",
        [("telegram-session", "telegram")],
        [
            _row(1, "assistant", "bot answer", timestamp=100.0),
            _row(2, "user", "question", platform="tg-2", timestamp=101.0),
            _row(3, "user", "NOTE: report ASIDE hidden", timestamp=102.0),
        ],
    )
    response_stats = Mock()
    stats: dict[str, object] = {"output_tokens": 100, "tok_s": 50.0, "response_s": 2.0}
    response_stats.messages.return_value = {1: stats}

    result = _stats_request(tmp_path, response_stats, 100.0, NoteStyle("NOTE: ", " ASIDE"))

    assert result == {
        "messages": [
            {"id": 1, "author": "bot", "text": "bot answer", "time": 100, "stats": stats},
            {"id": 2, "author": "user", "text": "question", "time": 101},
            {"id": 3, "author": "script", "text": "report", "time": 102},
        ],
        "last_id": 3,
        "more": False,
    }
    response_stats.messages.assert_called_once_with("bot-coder", (1,))
    response_stats.collect_now.assert_not_called()


def test_messages_endpoint_refreshes_a_fresh_bot_message_without_numbers(tmp_path: Path) -> None:
    """A fresh newest bot message triggers one refresh and one reread."""
    _create_database(
        tmp_path / "bots" / "bot-coder" / "state.db",
        [("telegram-session", "telegram")],
        [_row(1, "assistant", "bot answer", timestamp=100.0)],
    )
    response_stats = Mock()
    stats: dict[str, object] = {"output_tokens": 100, "tok_s": 50.0, "response_s": 2.0}
    response_stats.messages.side_effect = [{}, {1: stats}]

    result = _stats_request(tmp_path, response_stats, 105.0, NoteStyle("", ""))

    assert result == {
        "messages": [{"id": 1, "author": "bot", "text": "bot answer", "time": 100, "stats": stats}],
        "last_id": 1,
        "more": False,
    }
    response_stats.collect_now.assert_called_once_with()
    assert response_stats.messages.call_count == 2


def test_messages_endpoint_does_not_wait_for_an_old_bot_message(tmp_path: Path) -> None:
    """An old page keeps its current numbers without calling the collector."""
    _create_database(
        tmp_path / "bots" / "bot-coder" / "state.db",
        [("telegram-session", "telegram")],
        [_row(1, "assistant", "bot answer", timestamp=100.0)],
    )
    response_stats = Mock()
    response_stats.messages.return_value = {}

    result = _stats_request(tmp_path, response_stats, 1000.0, NoteStyle("", ""))

    assert result == {
        "messages": [{"id": 1, "author": "bot", "text": "bot answer", "time": 100}],
        "last_id": 1,
        "more": False,
    }
    response_stats.collect_now.assert_not_called()
    response_stats.messages.assert_called_once_with("bot-coder", (1,))


@pytest.mark.parametrize("enabled", [True, False])
def test_messages_endpoint_names_the_commit_of_a_script_message(tmp_path: Path, enabled: bool) -> None:
    """Only a script message gets a commit, and only from a configured repository."""
    text = "Coder – new commit 4a3c80b (demo)"
    _create_database(
        tmp_path / "bots" / "bot-coder" / "state.db",
        [("telegram-session", "telegram")],
        [
            _row(1, "assistant", text, timestamp=10.0),
            _row(2, "user", text, platform="tg-2", timestamp=20.0),
            _row(3, "user", f"NOTE: {text}", timestamp=30.0),
            _row(4, "user", "NOTE: report", timestamp=40.0),
        ],
    )
    app = FastAPI()
    repos = (RepoConfig("demo", "/missing"),) if enabled else ()
    app.include_router(create_router(tmp_path / "bots", NoteStyle("NOTE: ", ""), repos=repos))
    with TestClient(app) as client:
        messages = client.get("/v1/messages/bot-coder").json()["messages"]
    expected = {"repo": "demo", "sha": "4a3c80b"} if enabled else None
    assert [message.get("commit") for message in messages] == [None, None, expected, None]
    assert ["commit" in message for message in messages] == [False, False, enabled, False]
