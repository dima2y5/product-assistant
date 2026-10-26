import uuid

from hamcrest import assert_that, equal_to

from max_messenger import Keyboard, MessageButton


def test_attachment_wraps_rows_into_inline_keyboard():
    text = str(uuid.uuid4())
    assert_that(
        Keyboard([[MessageButton(text)]]).attachment(),
        equal_to({"type": "inline_keyboard", "payload": {"buttons": [[{"type": "message", "text": text}]]}}),
        "Клавиатура не превратилась во вложение MAX",
    )
