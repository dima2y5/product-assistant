from typing import Protocol


class Button(Protocol):
    """Кнопка inline-клавиатуры MAX в виде JSON, который понимает API."""

    def json(self) -> dict: ...


class MessageButton:
    """Кнопка, нажатие на которую отправляет её текст в чат от имени пользователя."""

    def __init__(self, text: str):
        self._text = text

    def json(self) -> dict:
        return {"type": "message", "text": self._text}


class CallbackButton:
    """Кнопка, нажатие на которую присылает боту событие message_callback с полезной нагрузкой."""

    def __init__(self, text: str, payload: str):
        self._text = text
        self._payload = payload

    def json(self) -> dict:
        return {"type": "callback", "text": self._text, "payload": self._payload}


class LinkButton:
    """Кнопка, нажатие на которую открывает ссылку."""

    def __init__(self, text: str, url: str):
        self._text = text
        self._url = url

    def json(self) -> dict:
        return {"type": "link", "text": self._text, "url": self._url}


class RequestContactButton:
    """Кнопка, которой пользователь может поделиться контактом из профиля MAX."""

    def __init__(self, text: str):
        self._text = text

    def json(self) -> dict:
        return {"type": "request_contact", "text": self._text}
