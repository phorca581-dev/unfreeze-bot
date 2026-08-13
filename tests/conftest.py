from __future__ import annotations

import os
import sys
from datetime import datetime, timedelta

import pytest
from sqlalchemy import create_engine, text

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.config import Config  # noqa: E402

FROZEN_UNTIL = datetime(2027, 1, 1, 12, 0, 0)


@pytest.fixture
def cfg() -> Config:
    return Config(
        bot_token="test-token",
        allowed_user_ids=frozenset({1}),
        max_phones_per_cmd=10,
        db_host="localhost",
        db_user="unfreeze_bot",
        db_password="x",
        db_name="gta-kenya",
    )


@pytest.fixture
def engine():
    """In-memory SQLite standing in for the MySQL schema.

    `users` deliberately carries columns the bot has no grant on, so a test can
    assert the service never touches them.
    """
    eng = create_engine("sqlite://", future=True)
    with eng.begin() as conn:
        conn.execute(
            text(
                "CREATE TABLE users ("
                " id INTEGER PRIMARY KEY,"
                " phone_number TEXT,"
                " unfreeze_at TIMESTAMP,"
                " balance INTEGER,"
                " status TEXT)"
            )
        )
        conn.execute(
            text(
                "CREATE TABLE user_self_exclusions ("
                " id INTEGER PRIMARY KEY,"
                " user_id INTEGER,"
                " reason TEXT,"
                " created_at TIMESTAMP)"
            )
        )
        conn.execute(
            text(
                "INSERT INTO users (id, phone_number, unfreeze_at, balance, status)"
                " VALUES (1, '0721221619', :ts, 5000, 'active'),"
                "        (2, '0721221620', NULL, 100, 'active'),"
                "        (3, '0721221621', :ts, 0, 'active'),"
                "        (4, '254721221622', NULL, 7, 'active')"
            ),
            {"ts": FROZEN_UNTIL},
        )
        conn.execute(
            text(
                "INSERT INTO user_self_exclusions (id, user_id, reason, created_at)"
                " VALUES (10, 1, 'self', :ts), (11, 3, 'self', :ts)"
            ),
            {"ts": FROZEN_UNTIL - timedelta(days=30)},
        )
    yield eng
    eng.dispose()
