import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse


class FakeMax:
    """
    Поддельный HTTP API мессенджера MAX на локальном эфемерном порту.
    Отвечает заранее заданными ответами по пути запроса и запоминает
    каждый полученный запрос, чтобы тест мог его проверить.
    """

    def __init__(self, replies: dict[str, list[tuple[int, dict]]]):
        self._replies = replies
        self._requests = []
        self._server = ThreadingHTTPServer(("127.0.0.1", 0), self._handler())

    def __enter__(self) -> "FakeMax":
        threading.Thread(target=self._server.serve_forever, args=(0.01,), daemon=True).start()
        return self

    def __exit__(self, *exc) -> None:
        self._server.shutdown()
        self._server.server_close()

    def url(self) -> str:
        return f"http://127.0.0.1:{self._server.server_address[1]}"

    def requests(self) -> list[dict]:
        return list(self._requests)

    def _handler(self) -> type:
        replies, requests = self._replies, self._requests

        class Handler(BaseHTTPRequestHandler):
            def _reply(self) -> None:
                address = urlparse(self.path)
                length = int(self.headers.get("Content-Length") or 0)
                raw = self.rfile.read(length) if length else b""
                requests.append({
                    "method": self.command,
                    "path": address.path,
                    "query": {k: v[0] for k, v in parse_qs(address.query).items()},
                    "headers": dict(self.headers),
                    "body": json.loads(raw) if raw else None,
                })
                queue = replies.get(address.path, [(404, {"code": "not.found", "message": "Нет такого пути"})])
                status, body = queue.pop(0) if len(queue) > 1 else queue[0]
                data = json.dumps(body).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            do_GET = do_POST = do_DELETE = do_PUT = do_PATCH = _reply

            def log_message(self, *args) -> None:
                pass

        return Handler
