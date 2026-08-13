"""Where the bot acts, and what it takes to make it act there.

Two audiences with different rules:

  private chat, owner only — a bare list of numbers is enough
  whitelisted group        — the message must start with /unfreeze

Everything else must match no handler at all: silence, and no code path that
could act on the message.
"""

from __future__ import annotations

from datetime import datetime

import pytest
from telegram import Chat, Message, MessageEntity, Update, User

from app.bot import build_application
from app.config import Config, ConfigError

OWNER = 100000001
STRANGER = 999000111
GROUP = -1001234567890
OTHER_GROUP = -1009876543210


def _cfg(owners=(OWNER,), chats=(GROUP,)) -> Config:
    return Config(
        bot_token="1:fake",
        owner_user_ids=frozenset(owners),
        allowed_chat_ids=frozenset(chats),
        db_host="h", db_user="u", db_password="p", db_name="d",
    )


BOT_USERNAME = "UnfreezeAccountBot"


class _StubBot:
    """CommandHandler resolves /command@BotName, so it asks the message for
    its bot's username. Only that attribute is ever read here."""

    username = BOT_USERNAME


def _update(chat_id: int, chat_type: str, user_id: int, text: str) -> Update:
    entities = []
    if text.startswith("/"):
        command = text.split()[0]
        entities.append(
            MessageEntity(type=MessageEntity.BOT_COMMAND, offset=0, length=len(command))
        )
    message = Message(
        message_id=1,
        date=datetime(2026, 1, 1),
        chat=Chat(id=chat_id, type=chat_type),
        from_user=User(id=user_id, first_name="x", is_bot=False),
        text=text,
        entities=entities,
    )
    message.set_bot(_StubBot())
    return Update(update_id=1, message=message)


def _handles(cfg: Config, update: Update) -> bool:
    """True if the message reaches the unfreeze handler."""
    app = build_application(cfg)
    for handler in app.handlers.get(0, []):
        if handler.check_update(update) is not False and handler.check_update(update) is not None:
            return handler.callback.__name__ == "message_handler"
    return False


class TestGroup:
    def test_the_command_is_handled(self):
        assert _handles(_cfg(), _update(GROUP, Chat.SUPERGROUP, STRANGER,
                                        "/unfreeze 11 22 33 44"))

    def test_addressed_to_the_bot_by_name_is_handled(self):
        """Clients write /unfreeze@BotName when several bots share a group."""
        assert _handles(_cfg(), _update(GROUP, Chat.SUPERGROUP, STRANGER,
                                        "/unfreeze@{} 11 22".format(BOT_USERNAME)))

    def test_addressed_to_a_different_bot_is_ignored(self):
        assert not _handles(_cfg(), _update(GROUP, Chat.SUPERGROUP, STRANGER,
                                            "/unfreeze@SomeOtherBot 11 22"))

    def test_bare_numbers_are_ignored(self):
        """The point of the command: digits in conversation are not orders."""
        assert not _handles(_cfg(), _update(GROUP, Chat.SUPERGROUP, STRANGER,
                                            "727669645 716801764"))

    def test_a_number_inside_a_sentence_is_ignored(self):
        assert not _handles(_cfg(), _update(GROUP, Chat.SUPERGROUP, STRANGER,
                                            "訂單 727669645 已經處理完了"))

    def test_another_command_is_ignored(self):
        assert not _handles(_cfg(), _update(GROUP, Chat.SUPERGROUP, STRANGER,
                                            "/status 727669645"))

    def test_an_unlisted_group_is_ignored_even_with_the_command(self):
        assert not _handles(_cfg(), _update(OTHER_GROUP, Chat.SUPERGROUP, OWNER,
                                            "/unfreeze 11 22"))

    def test_plain_group_counts_as_a_group(self):
        assert _handles(_cfg(), _update(GROUP, Chat.GROUP, STRANGER, "/unfreeze 11"))


class TestPrivateChat:
    def test_owner_needs_no_command(self):
        assert _handles(_cfg(), _update(OWNER, Chat.PRIVATE, OWNER, "727669645"))

    def test_owner_may_still_use_the_command(self):
        assert _handles(_cfg(), _update(OWNER, Chat.PRIVATE, OWNER, "/unfreeze 727669645"))

    def test_a_stranger_is_ignored(self):
        assert not _handles(_cfg(), _update(STRANGER, Chat.PRIVATE, STRANGER, "727669645"))

    def test_a_stranger_with_the_command_is_still_ignored(self):
        assert not _handles(
            _cfg(), _update(STRANGER, Chat.PRIVATE, STRANGER, "/unfreeze 727669645")
        )

    def test_membership_of_the_group_grants_nothing_in_private(self):
        assert not _handles(_cfg(), _update(STRANGER, Chat.PRIVATE, STRANGER, "/unfreeze 11"))


class TestConfiguration:
    def test_owner_only_setup_registers_no_group_handler(self):
        cfg = _cfg(chats=())
        assert _handles(cfg, _update(OWNER, Chat.PRIVATE, OWNER, "727669645"))
        assert not _handles(cfg, _update(GROUP, Chat.SUPERGROUP, OWNER, "/unfreeze 11"))

    def test_group_only_setup_refuses_private_chat(self):
        cfg = _cfg(owners=())
        assert _handles(cfg, _update(GROUP, Chat.SUPERGROUP, STRANGER, "/unfreeze 11"))
        assert not _handles(cfg, _update(OWNER, Chat.PRIVATE, OWNER, "727669645"))

    def test_an_empty_audience_is_refused_at_startup(self):
        with pytest.raises(ConfigError):
            build_application(_cfg(owners=(), chats=()))

class TestDenialLogging:
    """Only private chats are logged. Groups produce no denial log at all:
    an unlisted group is not the bot's business, and inside a listed one the
    handler already logs every /unfreeze it acts on."""

    def _logs(self, update, cfg=None) -> bool:
        handlers = build_application(cfg or _cfg()).handlers.get(1, [])
        if not handlers:
            return False
        (logger,) = handlers
        assert logger.callback.__name__ == "log_denied"
        return logger.check_update(update) is not False

    def test_a_stranger_in_private_is_logged_with_or_without_a_command(self):
        assert self._logs(_update(STRANGER, Chat.PRIVATE, STRANGER, "hello"))
        assert self._logs(_update(STRANGER, Chat.PRIVATE, STRANGER, "/unfreeze 11"))

    def test_the_owner_is_not_logged_as_denied(self):
        assert not self._logs(_update(OWNER, Chat.PRIVATE, OWNER, "727669645"))

    def test_no_group_message_is_ever_logged_as_denied(self):
        for chat in (GROUP, OTHER_GROUP):
            for text in ("午餐吃什麼", "727669645", "/unfreeze 11"):
                assert not self._logs(_update(chat, Chat.SUPERGROUP, STRANGER, text)), (
                    chat, text
                )

    def test_no_denial_logging_at_all_without_owners(self):
        assert not self._logs(
            _update(STRANGER, Chat.PRIVATE, STRANGER, "hello"), cfg=_cfg(owners=())
        )


class TestEnvironment:
    def test_ids_are_parsed(self, monkeypatch):
        from app.config import load_config

        for key, value in (
            ("BOT_TOKEN", "1:fake"), ("DB_HOST", "h"), ("DB_USER", "u"),
            ("DB_PASSWORD", "p"), ("DB_NAME", "d"),
        ):
            monkeypatch.setenv(key, value)
        monkeypatch.delenv("DATABASE_URL", raising=False)
        monkeypatch.setenv("OWNER_USER_IDS", str(OWNER))
        # Group ids are negative; supergroup ids start with -100.
        monkeypatch.setenv("ALLOWED_CHAT_IDS", "{}, {}".format(GROUP, OTHER_GROUP))

        cfg = load_config()
        assert cfg.owner_user_ids == frozenset({OWNER})
        assert cfg.allowed_chat_ids == frozenset({GROUP, OTHER_GROUP})

    def test_non_integer_id_is_rejected(self, monkeypatch):
        from app.config import load_config

        for key, value in (
            ("BOT_TOKEN", "1:fake"), ("DB_HOST", "h"), ("DB_USER", "u"),
            ("DB_PASSWORD", "p"), ("DB_NAME", "d"),
        ):
            monkeypatch.setenv(key, value)
        monkeypatch.delenv("DATABASE_URL", raising=False)
        monkeypatch.setenv("ALLOWED_CHAT_IDS", "-100123,@somegroup")

        with pytest.raises(ConfigError):
            load_config()
