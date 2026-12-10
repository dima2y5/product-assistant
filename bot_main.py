import asyncio
import os
import uuid

import httpx
from loguru import logger

from max_messenger import Keyboard, Max, MaxError, MessageButton, RequestContactButton, Update
from product_assistant.core.config import settings
from product_assistant.core.database import get_db_connection
from product_assistant.models.schema import DBObject
from product_assistant.services.max_access import MaxAccess

FASTAPI_URL = os.getenv("FASTAPI_URL", "http://api:80/api/update")
HTTP_TIMEOUT = float(os.getenv("FASTAPI_TIMEOUT", "120"))

_BTN_CLEAR = "🗑 Очистить контекст"

# session_id диалога по chat_id. Живёт в памяти процесса и теряется при перезапуске бота
_sessions: dict[int, str] = {}


def _main_keyboard() -> list[dict]:
    return [Keyboard([[MessageButton(_BTN_CLEAR)]]).attachment()]


def _save_question_sync(text: str, session_id: str, user_id: int | None) -> tuple[int, int | None]:
    """
    Синхронная работа с БД. Вызывается через asyncio.to_thread, чтобы не блокировать
    event loop. Сессия открывается и закрывается внутри потока, который её использует.
    """
    db_session = get_db_connection()
    try:
        db = DBObject(connection=db_session)
        question = db.save_question(question_text=text, session_id=session_id, user_id=user_id)
        return question.id, question.user_id
    finally:
        db_session.close()


async def _safe_delete(bot: Max, mid: str) -> None:
    """Удаление статусного сообщения не должно ломать основной сценарий."""
    try:
        await bot.delete(mid)
    except Exception as exc:  # noqa: BLE001
        logger.debug("Не удалось удалить статусное сообщение: {}", exc)


async def _send_answer(bot: Max, chat: int, answer: str) -> None:
    """
    Отправляет ответ в Markdown. Если MAX отверг сообщение с разметкой,
    отправляет тот же текст без разметки.
    """
    text = f"✅ {answer}"
    try:
        await bot.send(chat, text, markup="markdown", attachments=_main_keyboard())
    except MaxError as exc:
        logger.warning("MAX не принял Markdown ({}), отправляю обычным текстом", exc)
        await bot.send(chat, text, attachments=_main_keyboard())


async def handle_start(bot: Max, update: Update):
    _sessions[update.chat()] = str(uuid.uuid4())

    await bot.send(
        update.chat(),
        "Привет! Я помогу ответить на вопросы по страховым продуктам ВСК.\n\n"
        "Задайте вопрос — например:\n"
        "• Что покрывает КАСКО Классика?\n"
        "• Входит ли эвакуация в КАСКО?\n"
        "• Какие документы нужны для ОСАГО?",
        attachments=_main_keyboard(),
    )


async def handle_clear_context(bot: Max, update: Update):
    _sessions[update.chat()] = str(uuid.uuid4())
    await bot.send(update.chat(), "✅ Контекст диалога очищен. Можете задавать новый вопрос.")


async def handle_text(bot: Max, update: Update, api_token: str):
    chat = update.chat()
    session_id = _sessions.setdefault(chat, str(uuid.uuid4()))

    status_msg = await bot.send(chat, "⏳ Запрос получен, ищу информацию...")

    try:
        question_id, question_user_id = await asyncio.to_thread(
            _save_question_sync,
            update.text(),
            session_id,
            update.user(),
        )

        payload = {
            "message_id": question_id,
            "session_id": session_id,
            "user_id": question_user_id,
        }
        async with httpx.AsyncClient(timeout=HTTP_TIMEOUT) as client:
            response = await client.post(
                FASTAPI_URL,
                json=payload,
                headers={"Authorization": f"Bearer {api_token}"},
            )

        await _safe_delete(bot, status_msg["body"]["mid"])

        if response.status_code == 200:
            result = response.json()

            # Сервис начал новую сессию (смена продукта) — запоминаем её,
            # иначе следующий вопрос снова придёт со старым session_id
            new_session_id = result.get("session_id")
            if new_session_id and new_session_id != session_id:
                _sessions[chat] = new_session_id

            if result.get("context_cleared"):
                await bot.send(chat, "🔄 Вопрос про новый продукт. Контекст очищен.")

            answer = result.get("payload", {}).get("text", "Ответ не получен")
            await _send_answer(bot, chat, answer)
        else:
            # Детали ответа сервера — только в лог, пользователю общее сообщение
            logger.error("FastAPI вернул {}: {}", response.status_code, response.text[:500])
            await bot.send(
                chat,
                "❌ Сервис временно недоступен. Попробуйте повторить вопрос чуть позже.",
                attachments=_main_keyboard(),
            )

    except Exception:
        logger.exception("Ошибка при обработке сообщения пользователя")
        await _safe_delete(bot, status_msg["body"]["mid"])
        await bot.send(
            chat,
            "💥 Не удалось обработать запрос. Попробуйте ещё раз чуть позже.",
            attachments=_main_keyboard(),
        )


async def request_contact(bot: Max, chat: int, text: str) -> None:
    await bot.send(
        chat,
        text,
        attachments=[Keyboard([[RequestContactButton("Поделиться номером")]]).attachment()],
    )


async def handle_update(bot: Max, update: Update, access: MaxAccess, api_token: str) -> None:
    if update.automated() or not update.private():
        return

    contacts = update.contacts()
    if contacts:
        phone = access.verified_phone(update, contacts[0]) if len(contacts) == 1 else None
        if phone is None:
            await request_contact(bot, update.chat(), "Подтвердите свой номер MAX с помощью кнопки ниже.")
        elif await asyncio.to_thread(access.authorize, update.user(), phone):
            await handle_start(bot, update)
        else:
            await bot.send(update.chat(), "Доступ для этого номера не предоставлен.")
        return

    started = update.kind() == "bot_started" or update.text() == "/start"
    if not started and not update.text():
        return
    if not await asyncio.to_thread(access.allowed, update.user()):
        await request_contact(bot, update.chat(), "Чтобы получить доступ, поделитесь номером из профиля MAX.")
    elif started:
        await handle_start(bot, update)
    elif update.text() == _BTN_CLEAR:
        await handle_clear_context(bot, update)
    else:
        await handle_text(bot, update, api_token)


async def main():
    bot_token = settings.max_bot_token.get_secret_value() if settings.max_bot_token else ""
    api_token = settings.assistant_api_token.get_secret_value()
    if not bot_token or not api_token:
        raise ValueError("Настройте MAX_BOT_TOKEN и ASSISTANT_API_TOKEN перед запуском бота")
    access = MaxAccess(bot_token, settings.max_allowed_phones.get_secret_value())

    async with httpx.AsyncClient(verify=settings.max_ca_bundle or True, timeout=30) as client:
        bot = Max(bot_token, client, settings.max_api_url)

        async def handle(update: Update) -> None:
            await handle_update(bot, update, access, api_token)

        logger.info("Бот запущен и готов к работе...")
        await bot.serve(handle, ("bot_started", "message_created"))


if __name__ == "__main__":
    asyncio.run(main())
