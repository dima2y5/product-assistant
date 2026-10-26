class Update:
    """
    Событие, которое MAX прислал боту: новое сообщение, запуск бота
    пользователем и прочие. Скрывает разницу в устройстве JSON
    у разных типов событий.
    """

    def __init__(self, data: dict):
        self._data = data

    def kind(self) -> str:
        return self._data["update_type"]

    def chat(self) -> int:
        if "message" in self._data:
            return self._data["message"]["recipient"]["chat_id"]
        return self._data["chat_id"]

    def user(self) -> int:
        if "message" in self._data:
            return self._data["message"]["sender"]["user_id"]
        return self._data["user"]["user_id"]

    def automated(self) -> bool:
        return bool((self._data.get("message", {}).get("sender") or {}).get("is_bot"))

    def text(self) -> str:
        return self._data.get("message", {}).get("body", {}).get("text") or ""
