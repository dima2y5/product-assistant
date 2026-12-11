import asyncio
import hmac
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

import bot_main
from max_messenger import Update
from product_assistant.models.schema import MaxAccessGrant
from product_assistant.services import max_access
from product_assistant.services.max_access import MaxAccess


def message(*, text="", contact=None, forwarded=False, chat_type="dialog"):
    return Update({
        "update_type": "message_created",
        "message": {
            "sender": {"user_id": 123},
            "recipient": {"chat_id": 10, "chat_type": chat_type},
            "link": {"type": "forward"} if forwarded else None,
            "body": {
                "text": text,
                "attachments": [] if contact is None else [{"type": "contact", "payload": contact}],
            },
        },
    })


def signed_contact(phone):
    vcard = f"BEGIN:VCARD\r\nVERSION:3.0\r\nTEL;TYPE=cell:{phone}\r\nEND:VCARD\r\n"
    return {
        "vcf_info": vcard.replace("\r\n", r"\r\n"),
        "hash": hmac.digest(b"bot-token", vcard.encode(), "sha256").hex(),
        "max_info": {"user_id": 123},
    }


@pytest.fixture
def access(monkeypatch, tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'access.db'}")
    MaxAccessGrant.__table__.create(engine)
    monkeypatch.setattr(max_access, "get_db_connection", sessionmaker(bind=engine))
    yield MaxAccess("bot-token", "+7 (999) 000-00-01")
    engine.dispose()


def test_bot_requires_signed_allowed_phone_and_remembers_it(access, monkeypatch):
    bot = AsyncMock()
    handle_text = AsyncMock()
    monkeypatch.setattr(bot_main, "handle_text", handle_text)

    async def dispatch(update):
        await bot_main.handle_update(bot, update, access, "service-token")

    async def scenario():
        question = message(text="Что покрывает КАСКО?")
        await dispatch(question)
        keyboard = bot.send.await_args.kwargs["attachments"][0]
        assert keyboard["payload"]["buttons"][0][0]["type"] == "request_contact"
        await dispatch(message(text="79990000001"))
        await dispatch(message(contact={**signed_contact("79990000001"), "hash": ""}))
        await dispatch(message(contact=signed_contact("79990000001"), forwarded=True))
        await dispatch(message(contact={**signed_contact("79990000001"), "max_info": {"user_id": 456}}))
        await dispatch(message(contact=signed_contact("79990000002")))
        await dispatch(question)
        handle_text.assert_not_awaited()

        await dispatch(message(contact=signed_contact("79990000001")))
        await dispatch(message(contact=signed_contact("79990000001")))
        assert MaxAccess("bot-token", "+79990000001").allowed(123)
        assert not MaxAccess("bot-token", "+79990000002").allowed(123)

        await dispatch(message(text=question.text(), chat_type="chat"))
        handle_text.assert_not_awaited()
        await dispatch(question)
        handle_text.assert_awaited_once_with(bot, question, "service-token")

    asyncio.run(scenario())
