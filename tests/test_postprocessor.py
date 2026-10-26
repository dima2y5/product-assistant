import pytest
from product_assistant.ai.postprocessor import PostProcessor


@pytest.fixture
def processor():
    return PostProcessor()


def test_report_empty_string(processor):
    assert processor.report("") == ""


def test_report_removes_code_blocks(processor):
    raw = "```python\nsome code\n```"
    result = processor.report(raw)
    assert "```" not in result


def test_report_removes_intro_phrase_vot(processor):
    raw = "Вот ответ:\nПокрытие включено."
    result = processor.report(raw)
    assert not result.startswith("Вот")


def test_report_removes_intro_phrase_konechno(processor):
    raw = "Конечно, помогу вам.\nДа, покрытие есть."
    result = processor.report(raw)
    assert not result.startswith("Конечно")


def test_report_normalizes_excess_newlines(processor):
    raw = "Строка 1\n\n\n\n\nСтрока 2"
    result = processor.report(raw)
    assert "\n\n\n" not in result


def test_report_strips_outer_quotes(processor):
    raw = '"Ответ без кавычек"'
    result = processor.report(raw)
    assert not result.startswith('"')
    assert not result.endswith('"')


def test_report_keeps_markdown_symbols_unescaped(processor):
    raw = "1. Эвакуация (до 50 км) — см. **условия**_v2"
    result = processor.report(raw)
    assert result == raw, "Ответ экранирован, хотя MAX не требует экранирования"
