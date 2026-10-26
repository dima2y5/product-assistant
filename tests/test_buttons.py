import uuid

from hamcrest import assert_that, equal_to

from max_messenger import CallbackButton, LinkButton, MessageButton


def test_message_button_sends_its_text():
    text = str(uuid.uuid4())
    assert_that(MessageButton(text).json(), equal_to({"type": "message", "text": text}), "Кнопка с текстом описана неверно")


def test_callback_button_carries_payload():
    payload = str(uuid.uuid4())
    assert_that(CallbackButton("Да", payload).json(), equal_to({"type": "callback", "text": "Да", "payload": payload}), "Кнопка обратного вызова описана неверно")


def test_link_button_carries_url():
    url = f"https://example.ru/{uuid.uuid4()}"
    assert_that(LinkButton("Открыть", url).json(), equal_to({"type": "link", "text": "Открыть", "url": url}), "Кнопка-ссылка описана неверно")
