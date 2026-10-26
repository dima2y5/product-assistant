import os

from loguru import logger

# Provide required env vars before any module loads Settings()
os.environ.setdefault("DATABASE_URL", "sqlite:///./test.db")
os.environ.setdefault("GEMINI_API_KEY", "test-gemini-key")
os.environ.setdefault("MAX_BOT_TOKEN", "test-max-token")

logger.disable("max_messenger")
