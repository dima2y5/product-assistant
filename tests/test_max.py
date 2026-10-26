import asyncio
import random
import uuid

import httpx
import pytest
from hamcrest import assert_that, equal_to, has_entries, has_entry

from max_messenger import Max, MaxError
from tests.fake_max import FakeMax


def _message(chat: int, mid: str) -> dict:
    return {"message": {"recipient": {"chat_id": chat, "chat_type": "dialog"}, "body": {"mid": mid, "seq": 1}, "timestamp": 1}}


async def _first(updates) -> object:
    try:
        return await asyncio.wait_for(anext(updates), timeout=5)
    finally:
        await updates.aclose()


def test_send_posts_message_to_given_chat():
    chat = random.randint(1, 10**9)
    with FakeMax({"/messages": [(200, _message(chat, "mid.1"))]}) as fake:
        async def scenario():
            async with httpx.AsyncClient() as client:
                await Max(str(uuid.uuid4()), client, fake.url()).send(chat, "Привет")
        asyncio.run(scenario())
        assert_that(fake.requests()[0]["query"], has_entry("chat_id", str(chat)), "Сообщение ушло не в тот чат")


def test_send_passes_token_in_authorization_header():
    token = str(uuid.uuid4())
    with FakeMax({"/messages": [(200, _message(7, "mid.2"))]}) as fake:
        async def scenario():
            async with httpx.AsyncClient() as client:
                await Max(token, client, fake.url()).send(7, "Привет")
        asyncio.run(scenario())
        assert_that(fake.requests()[0]["headers"], has_entry("Authorization", token), "Токен не попал в заголовок Authorization")


def test_send_passes_text_and_markup_in_body():
    text = f"**{uuid.uuid4()}** ответ"
    with FakeMax({"/messages": [(200, _message(3, "mid.3"))]}) as fake:
        async def scenario():
            async with httpx.AsyncClient() as client:
                await Max("token", client, fake.url()).send(3, text, markup="markdown")
        asyncio.run(scenario())
        assert_that(fake.requests()[0]["body"], has_entries(text=text, format="markdown"), "Текст или разметка не попали в тело запроса")


def test_send_passes_attachments_in_body():
    attachment = {"type": "inline_keyboard", "payload": {"buttons": [[{"type": "message", "text": str(uuid.uuid4())}]]}}
    with FakeMax({"/messages": [(200, _message(4, "mid.4"))]}) as fake:
        async def scenario():
            async with httpx.AsyncClient() as client:
                await Max("token", client, fake.url()).send(4, "Привет", attachments=[attachment])
        asyncio.run(scenario())
        assert_that(fake.requests()[0]["body"], has_entry("attachments", [attachment]), "Вложения не попали в тело запроса")


def test_send_returns_created_message():
    mid = f"mid.{uuid.uuid4()}"
    with FakeMax({"/messages": [(200, _message(5, mid))]}) as fake:
        async def scenario():
            async with httpx.AsyncClient() as client:
                return await Max("token", client, fake.url()).send(5, "Привет")
        assert_that(asyncio.run(scenario())["body"]["mid"], equal_to(mid), "Отправка вернула не то сообщение")


def test_send_raises_error_when_api_rejects_request():
    with FakeMax({"/messages": [(400, {"code": "bad.request", "message": "Нельзя"})]}) as fake:
        async def scenario():
            async with httpx.AsyncClient() as client:
                await Max("token", client, fake.url()).send(6, "Привет")
        with pytest.raises(MaxError):
            asyncio.run(scenario())


def test_delete_passes_message_id():
    mid = f"mid.{uuid.uuid4()}"
    with FakeMax({"/messages": [(200, {"success": True})]}) as fake:
        async def scenario():
            async with httpx.AsyncClient() as client:
                await Max("token", client, fake.url()).delete(mid)
        asyncio.run(scenario())
        assert_that(fake.requests()[0], has_entries(method="DELETE", query=has_entry("message_id", mid)), "Удаление не передало идентификатор сообщения")


def test_updates_yields_received_update():
    chat = random.randint(1, 10**9)
    page = {"updates": [{"update_type": "bot_started", "timestamp": 1, "chat_id": chat, "user": {"user_id": 9}}], "marker": 11}
    with FakeMax({"/updates": [(200, page)]}) as fake:
        async def scenario():
            async with httpx.AsyncClient() as client:
                return await _first(Max("token", client, fake.url()).updates())
        assert_that(asyncio.run(scenario()).chat(), equal_to(chat), "Обновление пришло не из того чата")


def test_updates_passes_marker_of_previous_page():
    marker = random.randint(1, 10**12)
    pages = [(200, {"updates": [], "marker": marker}), (200, {"updates": [{"update_type": "bot_started", "timestamp": 1, "chat_id": 1, "user": {"user_id": 2}}], "marker": marker + 1})]
    with FakeMax({"/updates": pages}) as fake:
        async def scenario():
            async with httpx.AsyncClient() as client:
                await _first(Max("token", client, fake.url()).updates())
        asyncio.run(scenario())
        assert_that(fake.requests()[1]["query"], has_entry("marker", str(marker)), "Второй запрос не передал маркер первой страницы")


def test_updates_passes_requested_types():
    page = {"updates": [{"update_type": "bot_started", "timestamp": 1, "chat_id": 1, "user": {"user_id": 2}}], "marker": 3}
    with FakeMax({"/updates": [(200, page)]}) as fake:
        async def scenario():
            async with httpx.AsyncClient() as client:
                await _first(Max("token", client, fake.url()).updates(("bot_started", "message_created")))
        asyncio.run(scenario())
        assert_that(fake.requests()[0]["query"], has_entry("types", "bot_started,message_created"), "Запрос не передал типы обновлений")


def test_updates_survives_server_failure():
    pages = [(503, {"code": "unavailable", "message": "Позже"}), (200, {"updates": [{"update_type": "bot_started", "timestamp": 1, "chat_id": 42, "user": {"user_id": 2}}], "marker": 3})]
    with FakeMax({"/updates": pages}) as fake:
        async def scenario():
            async with httpx.AsyncClient() as client:
                return await _first(Max("token", client, fake.url(), pause=0.01).updates())
        assert_that(asyncio.run(scenario()).chat(), equal_to(42), "Сбой сервера остановил получение обновлений")


def test_updates_raises_error_when_token_is_rejected():
    with FakeMax({"/updates": [(401, {"code": "verify.token", "message": "Неверный токен"})]}) as fake:
        async def scenario():
            async with httpx.AsyncClient() as client:
                await _first(Max("token", client, fake.url()).updates())
        with pytest.raises(MaxError):
            asyncio.run(scenario())


def test_serve_hands_update_to_handler():
    chat = random.randint(1, 10**9)
    page = {"updates": [{"update_type": "bot_started", "timestamp": 1, "chat_id": chat, "user": {"user_id": 2}}], "marker": 3}
    with FakeMax({"/updates": [(200, page), (200, {"updates": [], "marker": 3})]}) as fake:
        async def scenario():
            received = asyncio.get_running_loop().create_future()
            async def handler(update):
                if not received.done():
                    received.set_result(update.chat())
            async with httpx.AsyncClient() as client:
                serving = asyncio.create_task(Max("token", client, fake.url()).serve(handler))
                try:
                    return await asyncio.wait_for(received, timeout=5)
                finally:
                    serving.cancel()
        assert_that(asyncio.run(scenario()), equal_to(chat), "Обработчик не получил обновление")
