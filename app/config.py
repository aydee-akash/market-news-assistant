"""Settings read from the environment. Nothing secret is ever stored in the repo."""
import os


def _env(name: str, default: str = "") -> str:
    return os.environ.get(name, default).strip()


DB_PATH = _env("DB_PATH", "market_news.db")

# LLM keys (all optional). The service must work with none of them.
ANTHROPIC_API_KEY = _env("ANTHROPIC_API_KEY")
GEMINI_API_KEY = _env("GEMINI_API_KEY")
OPENAI_API_KEY = _env("OPENAI_API_KEY")
LLM_MODEL = _env("LLM_MODEL")  # empty means "provider default"
LLM_DISABLED = _env("LLM_DISABLED") in {"1", "true", "yes"}

# When running inside Docker, "localhost" in the requested feed_url is the
# container itself. FEED_URL_OVERRIDE replaces the feed base URL.
FEED_URL_OVERRIDE = _env("FEED_URL_OVERRIDE")
FEED_API_KEY = _env("FEED_API_KEY", "demo-key")

# Feed client tuning
FEED_TIMEOUT_S = float(_env("FEED_TIMEOUT_S", "5"))
FEED_MAX_ATTEMPTS = int(_env("FEED_MAX_ATTEMPTS", "8"))
FEED_MAX_PAGES = int(_env("FEED_MAX_PAGES", "10000"))
