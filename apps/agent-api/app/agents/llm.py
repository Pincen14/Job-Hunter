"""Satu pintu ke LLM & embedding. Node/agent memanggil `structured()` dan `embed()`; tes menggantinya dengan versi palsu."""
import asyncio
import json
import logging
from functools import cache
from pathlib import Path
from typing import Literal, TypeVar

import openai
from langchain_core.exceptions import OutputParserException
from langchain_openai import ChatOpenAI, OpenAIEmbeddings
from pydantic import BaseModel, ValidationError

from app.config import settings

log = logging.getLogger(__name__)

PROMPTS_DIR = Path(__file__).parent / "prompts"
PROVIDER_RETRIES = 6  # 429 / 5xx ditangani klien OpenAI dengan backoff

CONFIG_ERRORS = (openai.AuthenticationError, openai.PermissionDeniedError, openai.NotFoundError)

# light = model fast dengan porsi berpikir dikurangi (Red Flag). Normalizer tidak memakainya: terbukti 9/30 gagal format.
Role = Literal["light", "fast", "strong"]
T = TypeVar("T", bound=BaseModel)


@cache
def _semaphore() -> asyncio.Semaphore:
    return asyncio.Semaphore(settings.llm_max_concurrency)


@cache
def chat_model(role: Role) -> ChatOpenAI:
    model = settings.llm_strong if role == "strong" else settings.llm_fast
    if not (model and settings.llm_base_url):
        raise RuntimeError("LLM belum dikonfigurasi: isi LLM_BASE_URL, LLM_API_KEY, LLM_FAST, LLM_STRONG di .env")
    return ChatOpenAI(
        model=model, base_url=settings.llm_base_url, api_key=settings.llm_api_key,
        temperature=0, max_retries=PROVIDER_RETRIES, max_tokens=settings.llm_max_output_tokens,
        reasoning_effort=(settings.llm_light_effort or None) if role == "light" else None,
    )


@cache
def _embeddings() -> OpenAIEmbeddings:
    if not settings.embedding_model:
        raise RuntimeError("EMBEDDING_MODEL belum dikonfigurasi di .env")
    return OpenAIEmbeddings(
        model=settings.embedding_model,
        base_url=settings.embedding_base_url or settings.llm_base_url,
        api_key=settings.embedding_api_key or settings.llm_api_key,
        check_embedding_ctx_length=False,  # tokenizer tiktoken hanya cocok untuk model OpenAI
        max_retries=PROVIDER_RETRIES,
    )


@cache
def load_prompt(name: str) -> str:
    return (PROMPTS_DIR / f"{name}.md").read_text(encoding="utf-8")


def as_json(obj) -> str:
    return json.dumps(obj, ensure_ascii=False, default=str, indent=1)


def render(name: str, **values: str) -> str:
    # Bukan str.format: prompt berisi contoh JSON dengan kurung kurawal.
    text = load_prompt(name)
    for key, value in values.items():
        text = text.replace("{" + key + "}", value)
    return text


async def structured(role: Role, prompt: str, schema: type[T]) -> T | None:
    """Panggil LLM dengan output terstruktur. Gagal validasi → retry; tetap gagal → None (caller: needs_review)."""
    runnable = chat_model(role).with_structured_output(schema, method=settings.llm_structured_method)
    for attempt in range(1 + settings.llm_max_retries):
        try:
            async with _semaphore():
                result = await runnable.ainvoke(prompt)
            if result is not None:
                return result
        except CONFIG_ERRORS:
            raise  # key salah / tidak punya akses: harus gagal keras, bukan diam-diam needs_review
        except (ValidationError, OutputParserException, ValueError, openai.OpenAIError) as exc:
            # Termasuk 400 json_validate_failed (Groq), output terpotong, timeout/5xx setelah retry klien:
            # satu item gagal → item itu needs_review, batch tetap jalan.
            log.warning("output %s gagal (percobaan %d): %s", schema.__name__, attempt + 1, exc)
    return None


async def embed(texts: list[str]) -> list[list[float]]:
    if not texts:
        return []
    async with _semaphore():
        return await _embeddings().aembed_documents(texts)
