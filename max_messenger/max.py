import asyncio
from collections.abc import AsyncIterator, Awaitable, Callable

import httpx
from loguru import logger

from max_messenger.error import MaxError
from max_messenger.update import Update


class Max:
    """
    Бот в мессенджере MAX поверх его HTTP API: отправляет и удаляет
    сообщения, получает события через long polling и раздаёт их
    обработчику. Не знает ничего о предметной области, поэтому
    подходит для любого проекта на Python.
    """

    def __init__(self, token: str, client: httpx.AsyncClient, url: str = "https://platform-api2.max.ru", pause: float = 3.0):
        self._token = token
        self._client = client
        self._url = url.rstrip("/")
        self._pause = pause

    async def send(self, chat: int, text: str, markup: str | None = None, attachments: list[dict] | None = None) -> dict:
        body = {"text": text, "format": markup, "attachments": attachments}
        return (await self._call("POST", "messages", {"chat_id": chat}, {k: v for k, v in body.items() if v is not None}))["message"]

    async def delete(self, mid: str) -> None:
        await self._call("DELETE", "messages", {"message_id": mid})

    async def updates(self, types: tuple[str, ...] = (), timeout: int = 30) -> AsyncIterator[Update]:
        marker = None
        while True:
            query = {"timeout": timeout, "marker": marker, "types": ",".join(types) or None}
            try:
                page = await self._call("GET", "updates", {k: v for k, v in query.items() if v is not None}, wait=timeout + 10)
            except httpx.TransportError as exc:
                logger.warning("Не удалось получить обновления MAX, повтор через {} с: {}", self._pause, exc)
                await asyncio.sleep(self._pause)
                continue
            except MaxError as exc:
                if not exc.transient():
                    raise
                logger.warning("MAX временно не отдаёт обновления, повтор через {} с: {}", self._pause, exc)
                await asyncio.sleep(self._pause)
                continue
            marker = page.get("marker", marker)
            for data in page["updates"]:
                yield Update(data)

    async def serve(self, handler: Callable[[Update], Awaitable[None]], types: tuple[str, ...] = ()) -> None:
        tasks = set()
        async for update in self.updates(types):
            task = asyncio.create_task(self._handle(handler, update))
            tasks.add(task)
            task.add_done_callback(tasks.discard)

    async def _handle(self, handler: Callable[[Update], Awaitable[None]], update: Update) -> None:
        try:
            await handler(update)
        except Exception:
            logger.exception("Обработчик не справился с событием MAX {} из чата {}", update.kind(), update.chat())

    async def _call(self, method: str, path: str, query: dict, body: dict | None = None, wait: float | None = None) -> dict:
        response = await self._client.request(
            method,
            f"{self._url}/{path}",
            params=query,
            json=body,
            headers={"Authorization": self._token},
            timeout=wait if wait is not None else httpx.USE_CLIENT_DEFAULT,
        )
        if response.status_code >= 400:
            raise MaxError(response.status_code, response.text[:500])
        return response.json()
