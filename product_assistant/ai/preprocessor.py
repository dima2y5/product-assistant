from __future__ import annotations

import os
import re
import threading
import uuid
from dataclasses import dataclass
from typing import TYPE_CHECKING, Optional

from loguru import logger
from rapidfuzz import process, fuzz
from sqlalchemy import update

from product_assistant.ai.product_mapper import BaseProductMapper, ProductMapper
from product_assistant.ai.promt_builders import PromptEngine
from product_assistant.ai.routing import DRONE, MILITARY, RISK_QUESTION, is_risk_question, match_products
from product_assistant.models.schema import DBObject, Product, UserQuestion

if TYPE_CHECKING:
    from sentence_transformers import CrossEncoder

RERANKER_PATH = os.getenv("RERANKER_PATH", "./models/bge-reranker-v2-m3")


CLARIFY_MARKER = "по какому продукту вы задаёте вопрос"


# ==============================================================================
# Реранкер: ленивая загрузка (не при импорте модуля) + потокобезопасный синглтон
# ==============================================================================

_reranker: CrossEncoder | None = None
_reranker_lock = threading.Lock()


def get_reranker() -> CrossEncoder:
    global _reranker
    if _reranker is None:
        with _reranker_lock:
            if _reranker is None:
                from sentence_transformers import CrossEncoder

                logger.info("Загрузка реранкера из '{}'...", RERANKER_PATH)
                _reranker = CrossEncoder(RERANKER_PATH)
    return _reranker


def warmup_reranker() -> None:
    """Вызывать один раз при старте приложения (через asyncio.to_thread)."""
    get_reranker()


# ==============================================================================
# Вспомогательные функции
# ==============================================================================

def _is_clarification(msg: dict) -> bool:
    return msg["role"] == "assistant" and CLARIFY_MARKER in msg["content"].lower()


def _split_pending(history: list[dict]) -> tuple[str | None, list[dict]]:
    """
    Если бот в прошлый раз просил уточнить продукт, возвращает исходный вопрос
    и историю без пар «вопрос -> уточнение».
    Цепочка уточнений (пользователь снова не назвал продукт) тоже поддерживается.
    """
    original = None
    j = len(history) - 1
    while j >= 1 and _is_clarification(history[j]):
        original = history[j - 1]["content"]
        j -= 2
    return original, history[: j + 1]

def _clean_text(text: str) -> str:
    """Базовая очистка: лишние пробелы, спецсимволы."""
    text = text.strip()
    text = re.sub(r'\s+', ' ', text)
    return text


@dataclass
class ProcessingTask:
    message_id: int
    user_id: int | None = None
    session_id: str | None = None


@dataclass
class PreprocessResult:
    """Результат работы препроцессора (вместо кортежа и «магического» префикса)."""
    prompt: str | None = None                 # основной промпт (по продукту)
    fallback_prompt: str | None = None        # резервный промпт («Общее»)
    general_id: int | None = None
    product_id: int | None = None
    context_cleared: bool = False
    new_session_id: str | None = None         # задан, если сессия была сброшена из-за смены продукта
    direct_answer: str | None = None          # готовый ответ без вызова LLM (уточнение)
    risk_confirmed: bool = False


class Preprocessor:
    def query(self) -> PreprocessResult:
        raise NotImplementedError


# ==============================================================================
# Препроцессор
# ==============================================================================

class TextPreprocessor(Preprocessor):
    """
    Очищает текст вопроса, ищет подходящий продукт, строит промптдля LLM.
    """

    def __init__(
        self,
        db_object: DBObject,
        request: ProcessingTask,
        prompt_engine: PromptEngine,
        product_mapper: BaseProductMapper | None = None,
    ):
        from product_assistant.core.config import settings

        self._db = db_object
        self._request = request
        self._prompt_engine = prompt_engine
        self._prompt_engine_common = PromptEngine(role=settings.ai_role_common, template=settings.ai_prompt_template)
        self._mapper = product_mapper or ProductMapper()
        self._list_request_role = settings.ai_list_request_role

    def query(self) -> PreprocessResult:
        question_record = self._db.get_question(self._request.message_id)
        logger.info("Вопрос получен: \"{}\"", question_record.question_text[:120])

        cleaned = self._mapper.normalize(_clean_text(question_record.question_text))
        session_id = getattr(question_record, 'session_id', None) or getattr(self._request, 'session_id', None)
        user_id = self._request.user_id

        context = self._db.get_context(user_id, session_id=session_id, before_message_id=self._request.message_id)
        pending_risk = (
            len(context) >= 2 and context[-2]["role"] == "user"
            and context[-1]["role"] == "assistant" and is_risk_question(context[-1]["content"])
        )

        original_question, context = _split_pending(context)

        all_products = self._db.get_all_products()
        is_general = lambda p: getattr(p, 'category', None) == "Общее" or p.name == "Общее"
        general_records = [p for p in all_products if is_general(p)]
        specific_products = [p for p in all_products if not is_general(p)]

        # Продукт идентифицируем по ИМЕНИ (у одного продукта может быть несколько строк в БД)
        norm = lambda s: (s or "").strip().lower()

        def _rows_for(product) -> list:
            """Все строки БД с тем же именем, что у product, в стабильном порядке."""
            rows = [p for p in specific_products if norm(p.name) == norm(product.name)]
            rows.sort(key=lambda p: p.id)
            return rows or [product]

        last_product = self._db.get_last_product_for_user(user_id, session_id=session_id, before_message_id=self._request.message_id)
        if last_product and is_general(last_product):
            last_product = None  # «Общее» не считаем продуктом сессии

        names = match_products(
            question_record.question_text if isinstance(self._mapper, ProductMapper) else cleaned,
            (p.name for p in specific_products),
            self._mapper.aliases if isinstance(self._mapper, ProductMapper) else {},
        )
        matched = next((p for p in specific_products if p.name in names), None) if len(names) == 1 else None
        selected_product = matched or (last_product if not names and not original_question else None)
        context_cleared = bool(matched and last_product and norm(last_product.name) != norm(matched.name))
        question_for_llm = _clean_text(question_record.question_text) if selected_product else cleaned
        risk_confirmed = False
        ask_risk = False
        if original_question and matched and len(cleaned.split()) <= 4 and "?" not in cleaned:
            question_for_llm = f"{original_question}\n(Уточнение: вопрос про продукт «{matched.name}»)"

        if pending_risk and selected_product and not context_cleared:
            if DRONE.search(cleaned) or (MILITARY.search(cleaned) and not re.search(r"\bвоенн\w*\s+риск", cleaned, re.I)):
                original = context[-2].get("cleaned_text") or context[-2]["content"]
                # Повтор «да» хранит исходный вопрос в предыдущей паре.
                for index in range(len(context) - 4, -1, -2):
                    response = context[index + 1]
                    if response["role"] != "assistant" or not is_risk_question(response["content"]):
                        break
                    original = context[index].get("cleaned_text") or context[index]["content"]
                    if MILITARY.search(original):
                        break
                question_for_llm = (
                    f"Исходный вопрос: {original}\n"
                    f"Подтверждённый риск: {cleaned}\nОтветь по выбранному риску."
                )
                risk_confirmed = True
                context = context[:-2]
            elif cleaned.casefold().strip(" .!?") in {"да", "нет"}:
                ask_risk = True

        if not risk_confirmed and MILITARY.search(question_for_llm) and not DRONE.search(question_for_llm):
            ask_risk = True

        # Сохраняем очищенный текст. При смене продукта реально начинаем новую сессию:
        # текущий вопрос переносим в неё, историю по прошлому продукту в промпт не передаём.
        values: dict = {"cleaned_text": question_for_llm if ask_risk else cleaned}
        new_session_id: uuid.UUID | None = None
        if context_cleared:
            new_session_id = uuid.uuid4()
            values["session_id"] = new_session_id
            context = []
            logger.info("Смена продукта '{}' -> '{}': новая сессия {}",
                        last_product.name, selected_product.name, new_session_id)

        self._db.connection.execute(
            update(UserQuestion).where(UserQuestion.id == self._request.message_id).values(**values)
        )
        self._db.connection.commit()

        # Продукт неизвестен -> просим уточнить (без LLM)
        if selected_product is None:
            uniq_names = list(dict.fromkeys(p.name for p in specific_products))  # уникальные, порядок сохранён
            names = "\n".join(f"• {n}" for n in uniq_names)
            text = (f"Уточните, пожалуйста, {CLARIFY_MARKER}?\n\n"
                    f"Доступные продукты:\n{names}")
            logger.info("Продукт не указан — запрашиваем уточнение")
            return PreprocessResult(direct_answer=text)

        # Склеиваем ВСЕ строки выбранного продукта по имени
        product_rows = _rows_for(selected_product)
        product_content = "\n\n---\n\n".join(p.content for p in product_rows if p.content)
        product_id = product_rows[0].id
        if ask_risk:
            return PreprocessResult(
                product_id=product_id,
                context_cleared=context_cleared,
                new_session_id=str(new_session_id) if new_session_id else None,
                direct_answer=RISK_QUESTION,
            )
        logger.info("Продукт '{}': строк={}, длина контекста={}",
                    selected_product.name, len(product_rows), len(product_content))

        primary_info = f"Продукт: {selected_product.name}\n\n{product_content}"
        primary_prompt = self._prompt_engine.build(
            question=question_for_llm, product_info=primary_info, context=context
        )

        if general_records:
            content = "\n\n---\n\n".join(p.content for p in general_records if p.content)
            general_info = f"Общие правила и условия страхования:\n\n{content}"
            general_id = general_records[0].id
        else:
            general_info, general_id = "Общая информация о правилах страхования отсутствует в базе.", None

        fallback_prompt = self._prompt_engine_common.build(
            question=question_for_llm, product_info=general_info, context=context
        )

        return PreprocessResult(
            prompt=primary_prompt,
            risk_confirmed=risk_confirmed,
            fallback_prompt=fallback_prompt,
            general_id=general_id,
            product_id=product_id,
            context_cleared=context_cleared,
            new_session_id=str(new_session_id) if new_session_id else None,
        )


# ==============================================================================
# Поиск продукта по тексту вопроса
# ==============================================================================

def _find_best_product(question: str, products: list[Product]) -> Optional[Product]:
    """Возвращает ОДИН продукт (объект Product) или None."""
    if not question or not products:
        return None

    question_lower = question.lower()

    # ------------------------------------------------------------------
    # ЭТАП 0: Точное/подстрочное совпадение (быстрый путь).
    # Если подходит несколько («КАСКО» и «КАСКО Классика») — берём самое длинное имя.
    # ------------------------------------------------------------------
    direct = [p for p in products if p.name and p.name.lower() in question_lower]
    if direct:
        best = max(direct, key=lambda p: len(p.name))
        logger.info("Прямое совпадение продукта по тексту: '{}'", best.name)
        return best

    # ------------------------------------------------------------------
    # ЭТАП 1: Быстрый нечёткий поиск RapidFuzz.
    # Имена дедуплицируются: у одного продукта может быть несколько строк в БД,
    # иначе кандидаты-дубли получают одинаковый скор и «явный лидер» не определяется.
    # ------------------------------------------------------------------
    unique_names:dict[str, str] = {}
    for p in products:
        if p.name:
            unique_names.setdefault(p.name.strip().lower(), p.name)
    product_names = list(unique_names.values())
    if not product_names:
        return None

    fuzzy_candidates = process.extract(
        question,
        product_names,
        scorer=fuzz.token_set_ratio,
        limit=10,
    )

    # Порог низкий — для коротких упоминаний
    if not fuzzy_candidates or fuzzy_candidates[0][1] < 30:
        logger.warning("Продукт не упомянут или не найден в тексте вопроса.")
        return None

    candidate_names = [item[0] for item in fuzzy_candidates]
    logger.info("Совпадения продуктов по RapidFuzz: {}", candidate_names)

    # ------------------------------------------------------------------
    # ЭТАП 2: Оценка через Cross-Encoder
    # ------------------------------------------------------------------
    pairs = [[question, name] for name in candidate_names]
    raw_scores = get_reranker().predict(pairs)

    ranked_results = sorted(
        zip(candidate_names, (float(s) for s in raw_scores)),
        key=lambda x: x[1],
        reverse=True,
    )
    logger.info("Ранжированные продукты: {}", ranked_results)

    best_product_name, best_score = ranked_results[0]

    # Пороги подобраны эмпирически; желательно откалибровать на размеченных вопросах
    MIN_ABSOLUTE_SCORE = 0.0005
    MIN_RATIO = 1.5
    MIN_ABS_MARGIN = 0.005

    if len(ranked_results) == 1:
        if best_score < MIN_ABSOLUTE_SCORE:
            logger.warning("Единственный кандидат '{}' имеет слишком низкий скор ({:.6f})",
                           best_product_name, best_score)
            return None
    else:
        second_product_name, second_score = ranked_results[1]
        score_ratio = (best_score + 1e-9) / (second_score + 1e-9)
        abs_margin = best_score - second_score

        is_clear_winner = (
            (score_ratio >= MIN_RATIO or abs_margin >= MIN_ABS_MARGIN)
            and (best_score >= MIN_ABSOLUTE_SCORE)
        )

        if not is_clear_winner:
            logger.warning("Явный лидер не выявлен среди кандидатов. Best: {} ({:.4f})",
                           best_product_name, best_score)
            return None

    # Один объект, а не список — вызывающий код использует .name
    return next(p for p in products if p.name == best_product_name)