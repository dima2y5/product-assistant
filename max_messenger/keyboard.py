from max_messenger.buttons import Button


class Keyboard:
    """
    Inline-клавиатура MAX. MAX не держит клавиатуру под полем ввода:
    она прикрепляется к конкретному сообщению как вложение.
    """

    def __init__(self, rows: list[list[Button]]):
        self._rows = rows

    def attachment(self) -> dict:
        return {
            "type": "inline_keyboard",
            "payload": {"buttons": [[button.json() for button in row] for row in self._rows]},
        }
