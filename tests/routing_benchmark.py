"""Run with python -m tests.routing_benchmark from the repository root."""
import ast
import json
import subprocess
from collections import Counter
from pathlib import Path
from statistics import median, quantiles
from tempfile import TemporaryDirectory
from time import perf_counter_ns
from types import SimpleNamespace
from typing import Optional

from loguru import logger
from rapidfuzz import fuzz, process

from product_assistant.ai.product_mapper import ProductMapper
from product_assistant.ai.routing import match_products

PRODUCTS = ("ВСК ДОМ", "КАСКО", "ОСАГО", "КАСКО КЛАССИКА", "КАСКО КОМПАКТ МИНИМУМ",
            "КАСКО КОМПАКТ ФИКС", "КАСКО УВЕРЕННЫЙ", "КАСКО КОМПАКТ")
BASELINE = "d6e2108"

# Five initial turns per product: title, variant, typo, continuation, switch.
INITIAL = (
    ("Можно ли застраховать военные действия в ВСК ДОМ?", "Клиент сдаёт квартиру посуточно. По ВСК «Дом» могу оформить?", "По ВСК Доом зальёт соседей, ответственность отдельно добавлять?", "военные действия", "По ОСАГО собственник и страхователь могут быть разными?", 2),
    ("В каско можно сделать допник, если поменяли СТС и госномер?", "Делаю добровольное автострахование, номера ещё не выдали. Рассчитаем по VIN?", "Клент просит каскко на электрокар, в СРМ не вижу комплектацию.", "А без VIN можно заявку на осмотр отправить?", "Посчитай лучше ккф, клиенту нужна цена на год.", 5),
    ("Как добавить молодого водителя в действующее осаго, если клиент уже оплатил?", "Клиент хочет обязательную автостраховку на три месяца, потом ещё на три. Можно?", "Не приходит осгао на почту после оплаты, куда посмотреть?", "Допник в СРМ самому делать или на согласование?", "Теперь по ВСК Дом: квартира с перепланировкой, примем?", 0),
    ("По КАСКО Классика стекло без справок можно заявить второй раз?", "Авто с пробегом, по Каско-Классика нужен предстраховой осмотр?", "По каско класика как добавить второго водителя после оплаты?", "А если оба ключа были в машине при угоне?", "Уточни лучше по каско уверенный, какие фото нужны на осмотр?", 6),
    ("КАСКО Компакт Минимум можно оформить на машину, которая в залоге у банка?", "Клиент выбрал ККМ, премия в СРМ выше прайса. Куда смотреть?", "По каско компакт минмум предлагается только один пакет, это нормально?", "У клиента такси, примем на страхование?", "А в КАСКО Компакт Фикс заявку на изменение можно подать в СРМ?", 5),
    ("По каско компакт фикс можно поменять собственника после оплаты?", "ККФ можно посчитать на юрлицо, если машина используется сотрудниками?", "В КАСКО Компакт Фиккс скидка не применяется. Как проверить расчёт?", "А если в СТС другой собственник?", "По ккм у клиента просит осмотр, хотя полис продлеваем. Почему?", 4),
    ("Каско Уверенный: машина куплена у частника, можно сегодня оформить без осмотра?", "В Каско «Уверенный» как меняется премия при добавлении водителя?", "Где в каско уверенныйй указать цель использования?", "Нужны фото ключей или хватит двух сторон СТС?", "По каско классика клиент хочет оформить через европротокол, как заявлять?", 3),
    ("В КАСКО Компакт клиент просит оплатить частями, где в расчёте выбрать?", "По КАСКО — Компакт расчёт можно перенести на другого страхователя?", "Клиент хочет каско компкат без осмотра, что приложить к расчёту?", "А можно отдельно добавить стекло без справок?", "Перейдём к добровольному автострахованию без пакета. Как оформить без VIN?", 1),
)
CONTROLS = (
    "Клиент просит посчитать без осмотра. Какой пакет предложить?",
    "Можно включить повреждения беспилотником? Клиент спрашивает перед оплатой.",
    "По ипотеке залог у Сбера, почему в карточке банк не подтягивается?",
    "Как в СРМ восстановить закрытый лид, клиент всё-таки готов оплатить?",
    "ВСК Дом или ОСАГО: по какому полису этот убыток? Клиент сам не знает.",
    "У клиента КАСКО Классика и КАСКО Уверенный, где посмотреть разницу по осмотру?",
    "Клиент скинул статус полиса: автокаскование отклонено, что нажать в СРМ?",
    "В СРМ опять классика жанра: андеры не видят фотки. Куда писать?",
)
# Each group contains title, variant, typo, two continuations and a switch.
ADDITIONAL = (
    ("По ВСК Дом клиент хочет увеличить сумму на отделку. Делать допник?", "При продлении ВСК—Дом осмотр нужен, если заменили проводку?", "В заявке ВСК Дмо не подтянулся адрес, как внести вручную?", "По земле отдельный договор делать?", "А СКОЛЬКО ДОПЛАТА?", "Перейдём на ОСАГО. Клиент меняет собственника, что оформляем?", 2),
    ("По КАСКО ремонт уже согласовали, клиент просит сменить СТОА. Куда подать?", "Для добровольного автострахования фото ПТС подойдут?", "По касок в СРМ не проходит VIN, можно ввести номер кузова?", "А если собственник ИП?", "Как поправить номер двигателя в проекте?", "По ВСК «Дом» можно принять дачу без осмотра?", 0),
    ("Клиент доплатил за нового водителя по ОСАГО, но допник не пришёл. Куда смотреть?", "По обязательной автостраховке клиент поменял фамилию, нужен новый расчёт?", "По ОСААГО не обновился КБМ после замены прав, что приложить?", "Собственник тоже должен подписать?", "Подскажи, на какой срок тогда пересчитать?", "По каско классика можно оформить стекло без справки?", 3),
    ("В КАСКО Классика есть франшиза. Где в проекте она видна?", "КАСКО «Классика» на лизинговый авто можно согласовать?", "У клиента каско класска, куда загрузить акт осмотра?", "А какую сумму клиент оплатит на СТОА?", "Продление через СРМ или новый расчёт?", "ККМ вместо этого можем оформить без осмотра?", 4),
    ("По КАСКО Компакт Минимум ошибка при расчёте на старый автомобиль. Как проверить?", "На ккм меняю страхователя в проекте, осмотр слетит?", "По каско компакт миниммум не подтягивается регион. Где менять?", "Фото можно приложить после расчёта?", "До какого числа клиенту надо оплатить?", "Нужен Каско Компакт Фикс, где выбрать пакет?", 5),
    ("Как согласовать КАСКО Компакт Фикс на машину после ремонта?", "Клиенту нужен ккф на год, а в проекте другой срок. Куда нажать?", "У клиента Каско Компакт Фкс, кто принимает допник?", "При продлении фото СТС обновлять?", "Клиент хочет поменять дату начала, пересчитать?", "В КАСКО Уверенный можно без фото ключей перевыпустить?", 6),
    ("По КАСКО Уверенный клиент дослал СТС. Как прикрепить к старому расчёту?", "КАСКО–Уверенный можно продлить на тех же условиях?", "По КАСКО Увереный клиент просит убрать водителя, как поменяется расчёт?", "А если водитель младше 22?", "Старый акт осмотра ещё действует?", "По КАСКО Компакт уже оплата, как отменить расчёт?", 7),
    ("Клиент выбрал КАСКО Компакт, где распечатать проект?", "КАСКО «Компакт» с франшизой можно продлить в другом регионе?", "По каско компатк вопросы по выплате, где смотреть статус?", "А сервис сам выставит сумму доплаты?", "Оплаченный проект можно перенести в другой офис?", "Нужно посчитать ОСАГО на тот же автомобиль.", 2),
)


def cases():
    for index, group in enumerate(INITIAL):
        title, variant, typo, continuation, switch, target = group
        name = PRODUCTS[index]
        for label, text in zip(("title", "variant", "typo"), (title, variant, typo)):
            yield "initial", label, text, None, name
        yield "initial", "continuation", continuation, name, name
        yield "initial", "switch", switch, name, PRODUCTS[target]
    for text in CONTROLS:
        yield "initial", "clarification", text, None, None
    for index, group in enumerate(ADDITIONAL):
        title, variant, typo, first, second, switch, target = group
        name = PRODUCTS[index]
        for label, text in zip(("title", "variant", "typo"), (title, variant, typo)):
            yield "additional", label, text, None, name
        for text in (first, second):
            yield "additional", "continuation", text, name, name
        yield "additional", "switch", switch, name, PRODUCTS[target]


class RerankerUnavailable(Exception):
    pass


def unavailable():
    raise RerankerUnavailable


def baseline_router(directory):
    # Execute the original selection function with its actual RapidFuzz gate.
    tree = ast.parse(subprocess.check_output(["git", "show", f"{BASELINE}:product_assistant/ai/preprocessor.py"]))
    function = next(node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == "_find_best_product")
    namespace = dict(globals(), get_reranker=unavailable, Product=SimpleNamespace)
    exec(compile(ast.Module(body=[function], type_ignores=[]), "baseline", "exec"), namespace)
    path = Path(directory) / "aliases.json"
    path.write_bytes(subprocess.check_output(["git", "show", f"{BASELINE}:product_aliases.json"]))
    mapper = ProductMapper(path)
    products = [SimpleNamespace(name=name) for name in PRODUCTS]

    def route(text, last):
        chosen = namespace["_find_best_product"](mapper.normalize(" ".join(text.split())), products)
        return chosen.name if chosen else last

    return route


def main():
    logger.remove()
    aliases = ProductMapper().aliases

    def updated(text, last):
        matches = match_products(text, PRODUCTS, aliases)
        return next(iter(matches)) if len(matches) == 1 else (last if not matches else None)

    with TemporaryDirectory() as directory:
        for version, route in (("baseline", baseline_router(directory)), ("updated", updated)):
            counts = Counter()
            timings = []
            for sample, label, text, last, expected in cases():
                try:
                    timings_for_case = []
                    for _ in range(20):
                        start = perf_counter_ns()
                        selected = route(text, last)
                        timings_for_case.append((perf_counter_ns() - start) / 1000)
                    status = "correct" if selected == expected else "wrong"
                    timings.extend(timings_for_case)
                except RerankerUnavailable:
                    status, selected = "deferred", None
                for dimension in (f"sample/{sample}", f"type/{label}", f"product/{expected or 'clarification'}"):
                    counts[dimension, status] += 1
                if status != "correct":
                    print(f"{version} {status}: {text} | expected={expected} actual={selected}")
            print(version, json.dumps({"counts": {str(k): v for k, v in sorted(counts.items())},
                                       "median_us": median(timings), "p95_us": quantiles(timings, n=100)[94]},
                                      ensure_ascii=False))


if __name__ == "__main__":
    main()
