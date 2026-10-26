import random
import uuid

from hamcrest import assert_that, equal_to

from max_messenger import Update


def _created(chat: int, user: int, text: str | None) -> dict:
    return {
        "update_type": "message_created",
        "timestamp": 1,
        "message": {
            "sender": {"user_id": user, "first_name": "Иван"},
            "recipient": {"chat_id": chat, "chat_type": "dialog"},
            "body": {"mid": "mid.1", "seq": 1, "text": text},
            "timestamp": 1,
        },
    }


def test_kind_reports_update_type():
    assert_that(Update(_created(1, 2, "Привет")).kind(), equal_to("message_created"), "Тип обновления определён неверно")


def test_chat_comes_from_message_recipient():
    chat = random.randint(1, 10**9)
    assert_that(Update(_created(chat, 2, "Привет")).chat(), equal_to(chat), "Чат сообщения определён неверно")


def test_chat_comes_from_bot_start():
    chat = random.randint(1, 10**9)
    assert_that(Update({"update_type": "bot_started", "timestamp": 1, "chat_id": chat, "user": {"user_id": 5}}).chat(), equal_to(chat), "Чат запуска бота определён неверно")


def test_user_comes_from_message_sender():
    user = random.randint(1, 10**9)
    assert_that(Update(_created(1, user, "Привет")).user(), equal_to(user), "Отправитель сообщения определён неверно")


def test_user_comes_from_bot_start():
    user = random.randint(1, 10**9)
    assert_that(Update({"update_type": "bot_started", "timestamp": 1, "chat_id": 3, "user": {"user_id": user}}).user(), equal_to(user), "Пользователь, запустивший бота, определён неверно")


def test_text_comes_from_message_body():
    text = f"Вопрос {uuid.uuid4()}"
    assert_that(Update(_created(1, 2, text)).text(), equal_to(text), "Текст сообщения определён неверно")


def test_text_is_empty_when_message_has_no_text():
    assert_that(Update(_created(1, 2, None)).text(), equal_to(""), "Сообщение без текста дало непустой текст")


def test_text_is_empty_when_update_has_no_message():
    assert_that(Update({"update_type": "bot_started", "timestamp": 1, "chat_id": 3, "user": {"user_id": 4}}).text(), equal_to(""), "Обновление без сообщения дало непустой текст")


def test_automated_when_message_comes_from_bot():
    data = _created(1, 2, "⏳ Ищу информацию")
    data["message"]["sender"]["is_bot"] = True
    assert_that(Update(data).automated(), equal_to(True), "Сообщение бота не распознано как автоматическое")


def test_not_automated_when_message_comes_from_person():
    data = _created(1, 2, "Вопрос")
    data["message"]["sender"]["is_bot"] = False
    assert_that(Update(data).automated(), equal_to(False), "Сообщение человека распознано как автоматическое")


def test_not_automated_when_update_has_no_message():
    assert_that(Update({"update_type": "bot_started", "timestamp": 1, "chat_id": 3, "user": {"user_id": 4}}).automated(), equal_to(False), "Запуск бота распознан как автоматическое сообщение")
