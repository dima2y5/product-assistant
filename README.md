# Product QA Assistant

Микросервис для ответов на вопросы по продуктам на базе FastAPI + LLM.
Пользователь задаёт вопрос через бота в мессенджере MAX (или любой другой текстовый интерфейс),
приложение находит нужный продукт в базе и возвращает точный ответ со ссылкой на пункт документации.

**Пример:**
> Вопрос: «Входит ли в КАСКО Страхование Классика покрытие тоталя?»
> Ответ: «Да, входит. Указано в пункте 3.1 "Полная гибель (тоталь)"»

---

## Технический стек

| Компонент     | Технология                                            |
|---------------|-------------------------------------------------------|
| API           | Python 3.11+, FastAPI                                 |
| LLM           | Qwen (внутренний OpenAI-compatible API)               |
| База данных   | PostgreSQL, SQLAlchemy 2.0                            |
| Парсинг сайта | Playwright (SPA) / Requests (статика) — автовыбор     |
| Документы     | PDF (pymupdf), DOCX (python-docx), PPTX (python-pptx) |
| Логирование   | Loguru                                                |
| Бот MAX       | max_messenger (HTTP API MAX через httpx)              |

---

## Архитектура
## Как работает приложение
### Взаимодействие в чате
```mermaid
sequenceDiagram
    autonumber
    actor U as Пользователь
    participant B as Бот MAX (max_messenger)
    participant DB as БД (SQLAlchemy)
    participant API as FastAPI (/api/update)

    U->>B: /start
    B->>B: Создаёт session_id (uuid4) в FSM
    B-->>U: Приветствие + кнопка «Очистить контекст»

    U->>B: Вопрос по продукту
    B-->>U: «⏳ Запрос получен, ищу информацию...»
    B->>DB: save_question(text, session_id, user_id)
    DB-->>B: question.id
    B->>API: POST {message_id, session_id, user_id}
    API-->>B: {payload.text, context_cleared}
    B->>B: Удаляет статусное сообщение

    alt HTTP 200
        opt context_cleared = true
            B-->>U: «🔄 Вопрос про новый продукт. Контекст очищен.»
        end
        B-->>U: ✅ Ответ (Markdown)
    else Ошибка сервера
        B-->>U: ❌ Ошибка сервера (код, текст)
    end

    U->>B: 🗑 Очистить контекст
    B->>B: Генерирует новый session_id
    B-->>U: «✅ Контекст диалога очищен»
```

### Общий поток запроса

```mermaid
flowchart TD
    U([Пользователь в MAX]) -->|вопрос| BOT[Бот MAX<br/>max_messenger, session_id]
    BOT -->|save_question| DB[(БД<br/>products, user_questions)]
    BOT -->|POST /api/update<br/>message_id, session_id, user_id| SVC[AIAssistantService]

    subgraph PRE [1. Preprocessor]
        direction TB
        P1[Очистка текста] --> P2[ProductMapper:<br/>алиасы → официальные названия]
        P2 --> P3[История диалога<br/>в рамках session_id]
        P3 --> P4{Определение продукта}
        P4 -->|найден| P5[Промпт по продукту<br/>+ резервный промпт по «Общее»]
        P4 -->|не найден| P6[Вопрос-уточнение<br/>без LLM]
    end

    SVC --> PRE
    DB <-.->|продукты, контекст| PRE

    P5 --> LLM1[2. AIModel:<br/>запрос по продукту]
    LLM1 --> CHK{NOT_ENOUGH_INFO?}
    CHK -->|нет| POST
    CHK -->|да| LLM2[AIModel:<br/>резервный запрос по «Общее»]
    LLM2 --> CHK2{NOT_ENOUGH_INFO?}
    CHK2 -->|нет| POST
    CHK2 -->|да| NOANS[«Ответ не найден»]
    NOANS --> POST
    P6 --> POST

    POST[3. PostProcessor:<br/>форматирование ответа] --> REP[4. ReportExport:<br/>сохранение result_text, product_id]
    REP --> DB
    REP -->|payload.text, context_cleared| BOT
    BOT -->|ответ Markdown| U
```

### Выбор продукта

```mermaid
flowchart TD
    Q[Нормализованный вопрос] --> S0{Название продукта<br/>есть в тексте?}
    S0 -->|да| FOUND([Продукт найден])
    S0 -->|нет| S1[RapidFuzz token_set_ratio<br/>топ-10 кандидатов]
    S1 --> T{Лучший скор ≥ 30?}
    T -->|нет| NONE
    T -->|да| S2[CrossEncoder<br/>bge-reranker-v2-m3]
    S2 --> W{Явный лидер?<br/>отрыв от второго<br/>и минимальный скор}
    W -->|да| FOUND
    W -->|нет| NONE[Продукт из вопроса не определён]

    NONE --> H{Продукт есть<br/>в истории сессии?}
    H -->|да| LAST([Берём последний продукт сессии])
    H -->|нет| ASK([Просим уточнить продукт])

    FOUND --> CH{Отличается от<br/>продукта сессии?}
    CH -->|да| CLR[context_cleared = true]
    CH -->|нет| OK[Продолжаем диалог]
```

**Кратко:**
- Бот только принимает вопрос, сохраняет его в БД и передаёт `message_id` в FastAPI. Вся логика ответа находится в `AIAssistantService`.
- Алиасы (например, «ккм») раскрываются через `product_aliases.json`, правка словаря не требует изменения кода.
- Если продукт не назван, бот просит уточнить, а следующий короткий ответ считается названием продукта для исходного вопроса.
- Если в карточке продукта нет ответа (`NOT_ENOUGH_INFO`), запрос повторяется по общим правилам страхования («Общее»).
- При смене продукта в рамках сессии контекст сбрасывается, и пользователь видит уведомление.


### Инициализация (при старте приложения)

```
FastAPI lifespan
  → ScraperDetector.detect(url)          # авто: requests или playwright
  → Scraper.scrape_all()
      → для каждой страницы продукта:
          • HTML-текст страницы
          • вкладки/виджеты (те же URL с ?param=...)
          • документы: PDF, DOCX, PPTX
      → upsert в таблицу products
```

---

## Парсер сайта

### Типы парсеров

| Тип          | Когда использовать                                    |
|--------------|-------------------------------------------------------|
| `requests`   | Статический HTML (WordPress, Django, 1C-Bitrix)       |
| `playwright` | SPA с JS-рендерингом (React, Vue, Next.js)            |
| `auto`       | Автоопределение по структуре страницы (рекомендуется) |

**Детектор** (`scraper/detector.py`) анализирует:
- Наличие `<div id="root|app|__next">` — SPA-маркеры
- Webpack/Vite bundle-скрипты (`chunk.abc123.js`)
- Объём текста в ответе (< 300 символов → JS-рендеринг)

### Парсинг документов

Playwright-парсер автоматически находит и обрабатывает вложенные документы:

| Формат | Библиотека  | Что извлекается        |
|--------|-------------|------------------------|
| PDF    | pymupdf     | Весь текст постранично |
| DOCX   | python-docx | Параграфы + таблицы    |
| PPTX   | python-pptx | Текст по слайдам       |

Обработка структуры директрии с документами:

| Тип файла                       | Отображение в БД            |
|---------------------------------|-----------------------------|
| Родительская директрия          | -                           |
| Директрия с файлами по продукту | `name` (Название продукта)  |
| Файл с описанием продукта       | `content` (Текст документа) |

### Парсинг вкладок / виджетов

Если сайт использует query-параметры для переключения контента
(например `?t=qa`, `?t=insuranceCase`), парсер автоматически обходит все такие
ссылки на той же странице и добавляет их текст к продукту.

---

## Таблицы БД

### `products`
| Поле         | Описание                               |
|--------------|----------------------------------------|
| `id`         | PK                                     |
| `name`       | Название продукта                      |
| `url`        | URL страницы продукта                  |
| `content`    | Текст страницы + вкладки + документы   |
| `scraped_at` | Дата последнего парсинга               |

### `user_questions`
| Поле            | Описание                        |
|-----------------|---------------------------------|
| `id`            | PK                              |
| `user_id`       | ID пользователя MAX (опц.)      |
| `question_text` | Оригинальный вопрос             |
| `cleaned_text`  | Очищенный текст                 |
| `product_id`    | FK → products                   |
| `session_id`    | session_id (uuid4) в FSM        |
| `result_text`   | Ответ LLM                       |
| `created_at`    | Время создания                  |

---

## API

Для `POST /api/update` и `GET /api/debug/prompt` нужен заголовок
`Authorization: Bearer <ASSISTANT_API_TOKEN>`. Бот и скрипт `test_questions_batch.py`
берут этот токен из настроек. Для обращений по сети используйте HTTPS или защищённую внутреннюю сеть.

### `POST /api/update`

**Request:**
```json
{ "message_id": 42, "session_id": "d4297dc1-9f86-49d2-b502-12788371bd57" }
```

**Response:**
```json
{
  "message_id": 42,
  "status": "success",
  "db_status": "saved",
  "payload": {
    "text": "Да, входит. Указано в пункте 3.1...",
    "format": "markdown"
  }
}
```

---

## Настройка и запуск

### 1. Переменные окружения

Скопируйте `.env.example` в `.env` и заполните:

```env
DATABASE_URL=postgresql://user:password@db:5432/product_assistant
MAX_BOT_TOKEN=your_max_token
MAX_CA_BUNDLE=/etc/ssl/certs/ca-certificates.crt
MAX_ALLOWED_PHONES=+79990000001,+79990000002
ASSISTANT_API_TOKEN=

PRODUCTS_WEBSITE_URL=https://your-products-site.ru
SCRAPER_TYPE=auto
PRODUCT_PATHS=/path/to/product1,/path/to/product2

QWEN_API_URL=https://model-1.ai-api.vsk.ru/v1/completions
QWEN_MODEL_NAME=local
AI_TEMPERATURE=0.3
```

Задайте один и тот же отдельный случайный `ASSISTANT_API_TOKEN` в окружении бота и API.
При первом обращении в личном чате бот попросит поделиться номером из профиля MAX.
Бот проверит подпись контакта и сверит номер с `MAX_ALLOWED_PHONES`.
Подтверждение привязано к аккаунту MAX и сохраняется при перезапуске.
Чтобы отозвать доступ, удалите номер из списка и перезапустите бота с обновлённым окружением.
Пустой список закрывает доступ всем пользователям MAX.

### 2. Docker (рекомендуется)

```bash
docker compose up --build
```

Порядок запуска: `db` → `api` (парсинг сайта при старте) → `bot`

### 3. Локальный запуск

```bash
pip install -r requirements.txt
playwright install chromium   # если SCRAPER_TYPE=playwright или auto

uvicorn main:app --host 0.0.0.0 --port 8000
python bot_main.py
```

### 4. Просмотр данных в БД

```bash
docker exec -it product_qa_db psql -U postgres -d product_assistant
```

```sql
-- Спарсенные продукты
SELECT * FROM products;

-- Вопросы и ответы
SELECT q.question_text, p.name AS product, q.result_text
FROM user_questions q
LEFT JOIN products p ON q.product_id = p.id
ORDER BY q.created_at DESC LIMIT 10;
```

---

## Тесты

```bash
pip install -r requirements-dev.txt
pytest tests/ -v
pytest tests/ --cov=product_assistant  # С покрытием
```

**Планируемое покрытие:**
- `PostProcessor` — очистка кода и вводных фраз
- `TextPreprocessor` — очистка текста, поиск продукта, полный pipeline
- `PromptEngine` — сборка промпта
- `ReportExport` — JSON-ответ, сохранение в БД
- `AIAssistantService` — оркестрирование pipeline
- Scrapers — парсинг страниц, обработка документов
- Edge cases — пустые ответы, ошибки БД, timeout'ы

Целевой показатель: **>70% покрытия** критических путей.


## Структура проекта

```
product_assistant/
├── ai/
│   ├── model.py              # QwenModel / GeminiModel (AIModel ABC) + retry логика
│   ├── preprocessor.py       # TextPreprocessor + поиск продукта по словам
│   ├── promt_builders.py     # PromptEngine — сборка промпта
│   ├── postprocessor.py      # Очистка ответа LLM перед отправкой
│   ├── product_mapper.py     # Маппинг синонимов продуктов
│   └── encoders.py           # JSON encoder'ы
├── core/
│   ├── config.py             # Settings (pydantic-settings, .env)
│   └── database.py           # SQLAlchemy engine + init_db
├── models/
│   ├── request.py            # APIRequest (Pydantic)
│   └── schema.py             # ORM: Product, UserQuestion, DBObject
├── reports/
│   └── report_export.py      # Сохранение результата + JSON-ответ
├── scraper/
│   ├── base.py               # BaseScraper (ABC) + утилиты
│   ├── detector.py           # ScraperDetector — авто выбор типа парсера
│   ├── requests_scraper.py   # Парсер статических сайтов
│   ├── playwright_scraper.py # Парсер SPA + вкладки + документы
│   ├── selenium_scraper.py   # Парсер сложных SPA + аутентификация
│   ├── local_files_scraper.py# Парсер локальных файлов
│   ├── document_parser.py    # Извлечение текста: PDF, DOCX, PPTX
│   ├── parser.py             # Утилиты парсинга (BeautifulSoup)
│   └── __init__.py           # Фабрика create_scraper()
└── services/
    └── assistant.py          # AIAssistantService (оркестратор)

main.py                       # FastAPI + lifespan (парсинг при старте)
bot_main.py                   # Бот в мессенджере MAX
max_messenger/                # Переиспользуемый клиент HTTP API MAX
product_aliases.json          # Синонимы продуктов
tests/                        # Юнит-тесты (pytest)
docker-compose.yaml
Dockerfile
.env.example
requirements.txt
requirements-dev.txt          # pytest + dev зависимости
```
