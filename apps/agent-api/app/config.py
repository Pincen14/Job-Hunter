import httpx
from pydantic import field_validator
from pydantic_settings import BaseSettings

MIN_SECRET_LENGTH = 32


class Settings(BaseSettings):
    database_url: str = ""
    callback_secret: str = ""
    callback_allowed_prefix: str = "http://n8n:5678/webhook/"

    # LLM lewat endpoint kompatibel OpenAI (Groq, Kenari, OpenRouter, Gemini, ...): ganti provider cukup di .env.
    llm_base_url: str = ""
    llm_api_key: str = ""
    llm_fast: str = ""
    llm_strong: str = ""
    llm_light_effort: str = ""  # mis. "low" untuk gpt-oss: Red Flag Checker berpikir lebih singkat; kosong = bawaan model
    llm_structured_method: str = "json_schema"  # atau function_calling / json_mode jika provider tidak mendukung
    llm_max_concurrency: int = 5
    llm_max_output_tokens: int = 8192  # termasuk token "berpikir"; terlalu kecil → JSON terpotong
    llm_max_retries: int = 2  # retry output tidak valid; setelah itu item → needs_review
    embedding_base_url: str = ""  # kosong = sama dengan llm_base_url
    embedding_api_key: str = ""
    embedding_model: str = ""
    dedup_threshold: float = 0.90
    dedup_window_days: int = 30

    @field_validator("callback_allowed_prefix")
    @classmethod
    def _prefix_has_path(cls, value: str) -> str:
        # Tanpa path & slash penutup, "http://n8n:5678" juga meloloskan "http://n8n:5678.evil.com".
        if not value or httpx.URL(value).path in ("", "/") or not value.endswith("/"):
            raise ValueError("CALLBACK_ALLOWED_PREFIX harus berupa URL dengan path berakhiran '/', mis. http://n8n:5678/webhook/")
        return value

    @property
    def is_callback_secret_valid(self) -> bool:
        secret = self.callback_secret
        return len(secret) >= MIN_SECRET_LENGTH and not secret.startswith("ganti")


settings = Settings()
