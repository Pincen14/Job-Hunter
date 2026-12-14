"""Pembungkus LLM yang asli (bukan FakeLLM) dengan klien palsu: jalur retry & error provider."""
import asyncio

import httpx
import openai
import pytest
from langsmith.utils import tracing_is_enabled

from app.agents import llm
from app.agents.schemas import RedFlag

REQUEST = httpx.Request("POST", "http://llm.test")
OK = RedFlag(risk="low")


def status_error(cls, status):
    return cls("gagal", response=httpx.Response(status, request=REQUEST), body=None)


class FakeModel:
    def __init__(self, *outcomes):
        self.outcomes = list(outcomes)

    def with_structured_output(self, schema, method):
        return self

    async def ainvoke(self, prompt):
        outcome = self.outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome


def call(monkeypatch, *outcomes):
    model = FakeModel(*outcomes)
    monkeypatch.setattr(llm, "chat_model", lambda role: model)
    return asyncio.run(llm.structured("fast", "prompt", RedFlag)), model


def test_error_provider_sesaat_dicoba_ulang(monkeypatch):
    result, _ = call(monkeypatch, status_error(openai.BadRequestError, 400), OK)

    assert result == OK


def test_gagal_terus_menghasilkan_none_setelah_dua_retry(monkeypatch):
    errors = [openai.APITimeoutError(request=REQUEST)] * 3

    result, model = call(monkeypatch, *errors, OK)

    assert result is None
    assert model.outcomes == [OK]  # tepat 3 percobaan


def test_api_key_salah_gagal_keras(monkeypatch):
    with pytest.raises(openai.AuthenticationError):
        call(monkeypatch, status_error(openai.AuthenticationError, 401), OK)


def test_tracing_langsmith_mati_selama_tes():
    assert not tracing_is_enabled()
