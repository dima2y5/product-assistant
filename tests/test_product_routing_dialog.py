import json
from uuid import uuid4

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

import main
from product_assistant.ai.routing import RISK_QUESTION
from product_assistant.models.request import APIRequest
from product_assistant.models.schema import Base, DBObject


@pytest.fixture
def dialog(tmp_path, monkeypatch):
    engine = create_engine(f"sqlite:///{tmp_path / 'routing.db'}")
    Base.metadata.create_all(engine)
    with Session(engine) as connection:
        db = DBObject(connection)
        ids = {name: db.upsert_product(name, f"https://example.test/{index}", name).id
               for index, name in enumerate(("ВСК ДОМ", "ОСАГО", "КАСКО КОМПАКТ ФИКС", "Общее"))}

    prompts = []
    replies = []
    monkeypatch.setattr(main, "get_db_connection", lambda: Session(engine))

    class Model:
        def response(self, prompt):
            prompts.append(prompt)
            return replies.pop(0) if replies else "stub"

    monkeypatch.setattr(main, "VskAIModel", Model)
    session = str(uuid4())

    def send(text, *, existing_reply=None):
        nonlocal session
        old_session = session
        with Session(engine) as connection:
            db = DBObject(connection)
            message = db.save_question(text, session, user_id=1)
            message_id = message.id
            if existing_reply:
                db.update_result(message_id, existing_reply, ids["ВСК ДОМ"])
                return
        response = main.process_question(APIRequest(message_id=message_id, user_id=1, session_id=session))
        assert response.status_code == 200, response.body
        result = json.loads(response.body)
        session = result.get("session_id", session)
        with Session(engine) as connection:
            message = DBObject(connection).get_question(message_id)
            assert str(message.session_id) == session
            return message.product_id, session != old_session, result["payload"]["text"]

    yield send, ids, prompts, replies
    engine.dispose()


@pytest.mark.parametrize("choice", ["военные действия", "БПЛА"])
def test_confirm_risk_keeps_product_and_question(dialog, choice):
    send, ids, prompts, _ = dialog
    original = "Можно ли застраховать военные действия в ВСК ДОМ?"
    assert send(original) == (ids["ВСК ДОМ"], False, RISK_QUESTION)
    assert not prompts
    assert send(choice)[:2] == (ids["ВСК ДОМ"], False)
    assert len(prompts) == 1
    assert original in prompts[0] and f"Подтверждённый риск: {choice}" in prompts[0]
    assert send("А СКОЛЬКО ДОПЛАТА?")[:2] == (ids["ВСК ДОМ"], False)
    assert send("Проверь по ккф, нужен осмотр?")[:2] == (ids["КАСКО КОМПАКТ ФИКС"], True)


def test_saved_clarification_and_fallback(dialog):
    send, ids, prompts, replies = dialog
    original = "В ВСК Дом покрываются военные действия?"
    send(original, existing_reply=f"**{RISK_QUESTION}**")
    assert send("да") == (ids["ВСК ДОМ"], False, RISK_QUESTION)
    replies[:] = [RISK_QUESTION, "NOT_ENOUGH_INFO"]
    result = send("БПЛА")
    assert result[:2] == (ids["ВСК ДОМ"], False)
    assert len(prompts) == 2 and all(original in prompt for prompt in prompts)
    assert "не нашел ответа" in result[2]


def test_product_clarification_then_risk(dialog):
    send, ids, prompts, _ = dialog
    original = "Можно ли добавить военные риски?"
    assert send(original)[0] is None
    assert send("ВСК Дом") == (ids["ВСК ДОМ"], False, RISK_QUESTION)
    assert send("военные действия")[:2] == (ids["ВСК ДОМ"], False)
    assert original in prompts[-1]


def test_direct_drone_question(dialog):
    send, ids, prompts, _ = dialog
    assert send("По ВСК «Дом» как включить повреждение дроном?")[:2] == (ids["ВСК ДОМ"], False)
    assert len(prompts) == 1
