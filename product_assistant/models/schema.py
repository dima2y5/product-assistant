import os
import uuid
from datetime import datetime, timedelta, UTC
from typing import Optional

from sqlalchemy import select, Text, String, Integer, BigInteger, update, DateTime, ForeignKey, func, UUID
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, Session

# Сколько последних вопросов сессии (вместе с ответами) попадает в контекст LLM
MAX_CONTEXT_QUESTIONS = int(os.getenv("MAX_CONTEXT_QUESTIONS", "6"))


def _to_uuid(value) -> uuid.UUID | None:
    """Приводит session_id (str / UUID) к uuid.UUID; None, если значение пустое или некорректное."""
    if value is None or value == "":
        return None
    if isinstance(value, uuid.UUID):
        return value
    try:
        return uuid.UUID(str(value))
    except ValueError:
        return None


class Base(DeclarativeBase):
    pass


class MaxAccessGrant(Base):
    __tablename__ = "max_access_grants"

    user_id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=False)
    phone_hash: Mapped[str] = mapped_column(String(64))


class Product(Base):
    """Продукт, спарсенный с сайта."""
    __tablename__ = "products"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(300))
    url: Mapped[str] = mapped_column(String(1000), unique=True)
    content: Mapped[str] = mapped_column(Text)
    scraped_at: Mapped[datetime] = mapped_column(DateTime, default=func.now())


class UserQuestion(Base):
    """Вопрос пользователя."""
    __tablename__ = "user_questions"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(BigInteger, nullable=True)
    session_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), index=True, nullable=True)
    question_text: Mapped[str] = mapped_column(Text)
    cleaned_text: Mapped[str] = mapped_column(Text, nullable=True)
    product_id: Mapped[int] = mapped_column(Integer, ForeignKey("products.id"), nullable=True)
    result_text: Mapped[str] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=func.now())
    created_at_for_model: Mapped[datetime] = mapped_column(DateTime, default=func.now())


class DBObject:
    def __init__(self, connection: Session):
        self.connection = connection

    def save_question(self, question_text: str, session_id: str | uuid.UUID, user_id: int | None = None) -> UserQuestion:
        session_uuid = _to_uuid(session_id)
        if session_uuid is None:
            raise ValueError(f"Некорректный session_id: {session_id!r}")

        question = UserQuestion(question_text=question_text, user_id=user_id, session_id=session_uuid)
        self.connection.add(question)
        self.connection.commit()
        self.connection.refresh(question)
        return question

    def get_question(self, message_id: int) -> UserQuestion:
        result = self.connection.execute(
            select(UserQuestion).where(UserQuestion.id == message_id)
        ).scalar_one_or_none()
        if not result:
            raise ValueError(f"Вопрос с id={message_id} не найден")
        return result

    def get_context(
        self,
        user_id: int | None,
        session_id: str | uuid.UUID | None,
        limit: int | None = MAX_CONTEXT_QUESTIONS,
        *,
        before_message_id: int | None = None,
    ) -> list[dict]:
        """
        Возвращает историю диалога в рамках конкретной сессии.
        В историю попадают только последние `limit` вопросов (с ответами), чтобы
        промпт не рос бесконечно. Текущий вопрос (последний, без ответа) тоже входит.
        """
        session_uuid = _to_uuid(session_id)
        if user_id is None or session_uuid is None:
            return []

        stmt = (
            select(UserQuestion)
            .where(UserQuestion.user_id == user_id)
            .where(UserQuestion.session_id == session_uuid)
            .order_by(UserQuestion.created_at.desc(), UserQuestion.id.desc())
        )
        if before_message_id is not None:
            stmt = stmt.where(UserQuestion.id < before_message_id, UserQuestion.result_text.is_not(None))
        if limit:
            stmt = stmt.limit(limit)

        rows = list(reversed(self.connection.execute(stmt).scalars().all()))

        context = []
        for row in rows:
            context.append( {
                "role": "user",
                "content": row.question_text.strip(),
                **({"cleaned_text": row.cleaned_text} if before_message_id is not None else {}),
            })

            if row.result_text:
                context.append({
                    "role": "assistant",
                    "content": row.result_text.strip(),
                })
        return context

    def update_result(self, message_id: int, result_text: str, product_id: int | None = None):
        stmt = (
            update(UserQuestion)
            .where(UserQuestion.id == message_id)
            .values(result_text=result_text, product_id=product_id)
        )
        self.connection.execute(stmt)
        self.connection.commit()

    def upsert_product(self, name: str, url: str, content: str) -> Product:
        """Создаёт или обновляет продукт по URL."""
        existing = self.connection.execute(
            select(Product).where(Product.url == url)
        ).scalar_one_or_none()

        if existing:
            existing.name = name
            existing.content = content
            existing.scraped_at = datetime.now(UTC)
            self.connection.commit()
            return existing

        product = Product(name=name, url=url, content=content)
        self.connection.add(product)
        self.connection.commit()
        self.connection.refresh(product)
        return product

    def get_all_products(self) -> list[Product]:
        return self.connection.execute(select(Product)).scalars().all()

    def get_last_product_for_user(self, user_id: int | None, session_id: str | uuid.UUID | None,
                                  *, before_message_id: int | None = None) -> Product | None:
        """Последний продукт в рамках текущей сессии"""
        session_uuid = _to_uuid(session_id)
        if user_id is None or session_uuid is None:
            return None

        stmt = (
            select(Product)
            .join(UserQuestion, UserQuestion.product_id == Product.id)
            .where(
                UserQuestion.user_id == user_id,
                UserQuestion.session_id == session_uuid,
                UserQuestion.product_id.is_not(None),
            )
            .order_by(UserQuestion.created_at.desc(), UserQuestion.id.desc())
            .limit(1)
        )
        if before_message_id is not None:
            stmt = stmt.where(UserQuestion.id < before_message_id, UserQuestion.result_text.is_not(None))
        return self.connection.execute(stmt).scalar_one_or_none()

    def clear_user_context(self, user_id: int) -> int:
        """Сбрасывает контекст пользователя без удаления сообщений."""
        time_border = datetime.now(UTC) - timedelta(minutes=20)
        stmt = (
            update(UserQuestion)
            .where(
                UserQuestion.user_id == user_id,
                UserQuestion.created_at_for_model >= time_border,
            )
            .values(created_at_for_model=datetime(2000, 1, 1, tzinfo=UTC))
        )
        result = self.connection.execute(stmt)
        self.connection.commit()
        return result.rowcount

    def close(self):
        self.connection.close()

    def __del__(self):
        self.close()
