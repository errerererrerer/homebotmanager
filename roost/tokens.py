"""Read-only token totals from bot session databases."""

import sqlite3
from collections.abc import Collection
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime, time, timedelta
from pathlib import Path

from .bot_paths import bot_database
from .config import DEFAULT_BOTS


@dataclass(frozen=True)
class TokenUsage:
    """Token totals for one bot during the requested period."""

    bot: str
    input_tokens: int
    output_tokens: int
    cached_tokens: int


def _open_bot_database(bots_dir: Path, bot: str) -> sqlite3.Connection:
    """Validate a bot name and open its state database read-only."""
    if not bot or bot in {".", ".."} or any(separator in bot for separator in ("/", "\\", "\0")):
        raise ValueError("Invalid bot name")
    database = bot_database(bots_dir, bot)
    uri = f"{database.resolve().as_uri()}?mode=ro"
    return sqlite3.connect(uri, uri=True, timeout=2.0)


def bot_tokens(bots_dir: Path, bot: str, since: float) -> TokenUsage | None:
    """Sum token counts for sessions started at or after the given timestamp."""
    try:
        with closing(_open_bot_database(bots_dir, bot)) as connection:
            row = connection.execute(
                """
                SELECT
                    COALESCE(SUM(input_tokens), 0),
                    COALESCE(SUM(output_tokens), 0),
                    COALESCE(SUM(cache_read_tokens), 0)
                FROM sessions
                WHERE started_at >= ?
                """,
                (since,),
            ).fetchone()
    except sqlite3.Error:
        return None
    return TokenUsage(
        bot=bot,
        input_tokens=int(row[0]),
        output_tokens=int(row[1]),
        cached_tokens=int(row[2]),
    )


def all_tokens(
    bots_dir: Path,
    since: float,
    bots: Collection[str] = tuple(bot.name for bot in DEFAULT_BOTS),
) -> list[TokenUsage | None]:
    """Return token totals in the supplied order without hiding per-bot failures."""
    return [bot_tokens(bots_dir, bot, since) for bot in bots]


def day_start(now: float, days_back: int = 0) -> float:
    """Return local midnight on the requested date, resolving its DST offset."""
    local_date = datetime.fromtimestamp(now).date() - timedelta(days=days_back)
    return datetime.combine(local_date, time.min).astimezone().timestamp()
