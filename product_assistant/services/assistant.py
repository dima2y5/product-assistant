from loguru import logger

from product_assistant.ai.model import AIModel
from product_assistant.ai.postprocessor import PostProcessor
from product_assistant.ai.preprocessor import Preprocessor
from product_assistant.ai.routing import is_risk_question
from product_assistant.reports.report_export import ReportExport

NOT_ENOUGH_INFO = "NOT_ENOUGH_INFO"
NOT_FOUND_TEXT = (
    "К сожалению, я не нашел ответа на ваш вопрос ни в информации о продукте, "
    "ни в общих правилах страхования."
)


class AIAssistantService:
    def __init__(
        self,
        preprocessor: Preprocessor,
        postprocessor: PostProcessor,
        ai_model: AIModel,
        report_export: ReportExport,
    ):
        self._preprocessor = preprocessor
        self._postprocessor = postprocessor
        self._model = ai_model
        self._report_export = report_export

    def result(self) -> dict:
        logger.info("[1/4] Подготовка промпта...")
        pre = self._preprocessor.query()

        if pre.direct_answer is not None:
            formatted = self._postprocessor.report(pre.direct_answer)
            logger.info("[2-3/4] Прямой ответ без LLM. Длина={} симв.", len(formatted))
        else:
            logger.info("[1/4] Промпт готов. product_id={}, длина промпта={} симв.",
                        pre.product_id, len(pre.prompt))
            logger.info("[2/4] Отправка первичного запроса в модель ({})...", self._model.__class__.__name__)

            raw_response = self._model.response(pre.prompt)
            logger.info("[2/4] Ответ получен. Длина={} симв.", len(raw_response))

            if NOT_ENOUGH_INFO in raw_response or (pre.risk_confirmed and is_risk_question(raw_response)):
                if pre.fallback_prompt is not None:
                    # product_id остаётся продуктом пользователя
                    logger.info("[2/4] Ответ в продукте не найден. Резервный запрос по 'Общее' "
                                "(id={}, длина промпта={} симв.)", pre.general_id, len(pre.fallback_prompt))
                    raw_response = self._model.response(pre.fallback_prompt)  # ровно один вызов
                    logger.info("[2/4] Резервный ответ получен. Длина={} симв.", len(raw_response))

                # Служебный маркер не должен попасть пользователю ни при каких условиях
                if NOT_ENOUGH_INFO in raw_response or (pre.risk_confirmed and is_risk_question(raw_response)):
                    raw_response = NOT_FOUND_TEXT

            logger.info("[3/4] Форматирование ответа...")
            formatted = self._postprocessor.report(raw_response)

        logger.info("[4/4] Сохранение результата в БД...")
        result = self._report_export.response(report_text=formatted, product_id=pre.product_id)
        result["context_cleared"] = pre.context_cleared
        if pre.new_session_id:
            # Бот сохранит новый session_id и будет присылать его в следующих запросах
            result["session_id"] = pre.new_session_id
        logger.info("[4/4] Готово. db_status={}", result.get("db_status"))

        return result