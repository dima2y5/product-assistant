from unittest.mock import Mock

from fastapi.testclient import TestClient
from pydantic import SecretStr


def test_api_update_end_to_end(monkeypatch):
    import main

    monkeypatch.setattr(main.settings, "assistant_api_token", SecretStr("test-service-token"))
    client = TestClient(main.app)
    # 2. Мокаем метод result() у класса AIAssistantService, чтобы полностью
    # изолировать тест от реальной базы данных и запросов к Gemini API.
    # Это позволяет проверить весь сквозной проход запроса через FastAPI.
    fake_response = {
        "message_id": 42,
        "status": "success",
        "db_status": "saved",
        "payload": {
            "text": "Да, входит. Указано в пункте 3.1 'Полная гибель (тоталь)'",
            "format": "markdown"
        }
    }

    mock_assistant = Mock(return_value=fake_response)
    monkeypatch.setattr(main.AIAssistantService, "result", mock_assistant)

    # Также мокаем соединение с БД внутри самого эндпоинта, чтобы тест не упал на get_db_connection()
    monkeypatch.setattr(main, "get_db_connection", Mock())
    monkeypatch.setattr(main, "DBObject", Mock())

    # 3. Отправляем тестовый запрос, имитируя APIRequest
    payload = {
        "message_id": 42,
        "user_id": 12345,
        "session_id": "d4297dc1-9f86-49d2-b502-12788371bd57",
    }
    assert client.post("/api/update", json=payload).status_code == 401
    assert client.get(
        "/api/debug/prompt",
        params={"q": "КАСКО"},
        headers={"Authorization": "Bearer wrong-token"},
    ).status_code == 401
    mock_assistant.assert_not_called()

    response = client.post(
        "/api/update",
        json=payload,
        headers={"Authorization": "Bearer test-service-token"},
    )

    # 4. Проверяем, что API вернуло статус 200 и корректную структуру JSON
    assert response.status_code == 200

    json_data = response.json()
    assert json_data["status"] == "success"
    assert json_data["db_status"] == "saved"
    assert json_data["payload"]["format"] == "markdown"
    assert "пункте 3.1" in json_data["payload"]["text"]

    # Проверяем, что наш ИИ-сервис действительно вызывался бэкендом
    mock_assistant.assert_called_once()
