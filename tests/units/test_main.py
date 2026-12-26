"""Unit tests for bot/main.py: command handlers and application wiring.

No network and no real Telegram objects are used; Update/Application are mocked.
"""

from datetime import datetime, timezone
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from telegram import Chat, ForceReply, Message, MessageEntity, Update, User
from telegram.ext import CommandHandler, MessageHandler

from bot import main as bot_main


def make_update(text: str | None = None, mention: str = '<a href="tg://user?id=1">Ann</a>') -> MagicMock:
    """Build a minimal fake Update with awaitable reply methods."""
    update = MagicMock()
    update.effective_user.mention_html.return_value = mention
    update.message.text = text
    update.message.reply_html = AsyncMock()
    update.message.reply_text = AsyncMock()
    return update


# --------------------------------------------------------------------------- #
# Handlers
# --------------------------------------------------------------------------- #


@pytest.mark.asyncio
async def test_start_greets_user_with_html_mention_and_force_reply() -> None:
    update = make_update()

    await bot_main.start(update, MagicMock())

    update.message.reply_html.assert_awaited_once()
    args, kwargs = update.message.reply_html.await_args
    assert args == ('Hi <a href="tg://user?id=1">Ann</a>!',)
    assert isinstance(kwargs["reply_markup"], ForceReply)
    assert kwargs["reply_markup"].selective is True


@pytest.mark.asyncio
async def test_help_command_replies_with_help_text() -> None:
    update = make_update()

    await bot_main.help_command(update, MagicMock())

    update.message.reply_text.assert_awaited_once_with("Help!")


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "text",
    ["hello", "привіт 👋", "<b>not html</b>", "a" * 4096],
)
async def test_echo_replies_with_same_text_verbatim(text: str) -> None:
    update = make_update(text=text)

    await bot_main.echo(update, MagicMock())

    update.message.reply_text.assert_awaited_once_with(text)


# --------------------------------------------------------------------------- #
# Application wiring
# --------------------------------------------------------------------------- #


@pytest.fixture
def built_application(monkeypatch: pytest.MonkeyPatch):
    """Run main() with a mocked Application and return (application, application_class)."""
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "123:fake-token")
    with patch.object(bot_main, "Application") as application_cls:
        application = application_cls.builder.return_value.token.return_value.build.return_value
        bot_main.main()
        yield application, application_cls


def test_main_builds_application_with_token_from_environment(built_application) -> None:
    _, application_cls = built_application

    application_cls.builder.return_value.token.assert_called_once_with("123:fake-token")


def test_main_registers_expected_handlers(built_application) -> None:
    application, _ = built_application

    handlers = [call.args[0] for call in application.add_handler.call_args_list]
    assert len(handlers) == 3

    start_handler, help_handler, text_handler = handlers
    assert isinstance(start_handler, CommandHandler)
    assert start_handler.commands == frozenset({"start"})
    assert start_handler.callback is bot_main.start

    assert isinstance(help_handler, CommandHandler)
    assert help_handler.commands == frozenset({"help"})
    assert help_handler.callback is bot_main.help_command

    assert isinstance(text_handler, MessageHandler)
    assert text_handler.callback is bot_main.echo


def make_real_update(text: str, entities: list[MessageEntity] | None = None) -> Update:
    """Build a real (not mocked) Update so the PTB filters are exercised for real."""
    message = Message(
        message_id=1,
        date=datetime.now(timezone.utc),
        chat=Chat(id=1, type="private"),
        from_user=User(id=1, first_name="Ann", is_bot=False),
        text=text,
        entities=entities,
    )
    return Update(update_id=1, message=message)


def test_text_handler_accepts_plain_text_but_not_commands(built_application) -> None:
    application, _ = built_application
    text_handler = application.add_handler.call_args_list[2].args[0]
    command_entity = [MessageEntity(type=MessageEntity.BOT_COMMAND, offset=0, length=6)]

    assert text_handler.check_update(make_real_update("hello")) is not None
    assert not text_handler.check_update(make_real_update("/start", command_entity))


def test_main_starts_polling_for_all_update_types(built_application) -> None:
    application, _ = built_application

    application.run_polling.assert_called_once_with(allowed_updates=Update.ALL_TYPES)
