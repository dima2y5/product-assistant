import random

from hamcrest import assert_that, equal_to

from max_messenger import MaxError


def test_server_failure_is_transient():
    assert_that(MaxError(random.randint(500, 599), "Сбой").transient(), equal_to(True), "Сбой сервера не считается временным")


def test_rate_limit_is_transient():
    assert_that(MaxError(429, "Слишком часто").transient(), equal_to(True), "Превышение частоты запросов не считается временным")


def test_rejected_request_is_not_transient():
    assert_that(MaxError(random.choice([400, 401, 403, 404]), "Нельзя").transient(), equal_to(False), "Отклонённый запрос считается временным")
