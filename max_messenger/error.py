class MaxError(Exception):
    """
    Ошибка, которой HTTP API мессенджера MAX ответил на запрос.
    Различает временные сбои, после которых запрос стоит повторить,
    и окончательные отказы, после которых повтор бессмыслен.
    """

    def __init__(self, status: int, detail: str):
        super().__init__(f"MAX API ответил кодом {status}: {detail}")
        self._status = status

    def transient(self) -> bool:
        return self._status == 429 or self._status >= 500
