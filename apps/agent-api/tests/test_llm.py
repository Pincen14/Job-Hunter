"""Pembungkus LLM yang asli (bukan FakeLLM) dengan klien palsu: jalur retry & error provider."""
import asyncio
import json

import httpx
import openai
import pytest
from langchain_openai import ChatOpenAI
from langsmith.utils import tracing_is_enabled

from app.agents import llm, schemas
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


def strict_violations(node):
    """Aturan strict mode Groq: semua field required, additionalProperties false, tanpa default."""
    if isinstance(node, list):
        return [v for item in node for v in strict_violations(item)]
    if not isinstance(node, dict):
        return []
    found = ["default"] if "default" in node else []
    if node.get("type") == "object":
        if node.get("additionalProperties") is not False:
            found.append("additionalProperties")
        if set(node.get("properties", {})) != set(node.get("required", [])):
            found.append("required")
    return found + [v for value in node.values() for v in strict_violations(value)]


@pytest.mark.parametrize("schema", [schemas.NormalizedJob, schemas.RedFlag, schemas.FitJudgment, schemas.GapAnalysis,
                                    schemas.CvSuggestion, schemas.CoverLetterDraft, schemas.ClaimReview,
                                    schemas.PreferenceProposal])
def test_skema_yang_dikirim_patuh_strict_mode(schema):
    sent = []

    def handler(request):
        sent.append(json.loads(request.content))
        return httpx.Response(400, json={"error": {"message": "stop"}})

    model = ChatOpenAI(model="m", base_url="http://llm.test/v1", api_key="x", max_retries=0,
                       http_client=httpx.Client(transport=httpx.MockTransport(handler)))
    with pytest.raises(openai.BadRequestError):
        model.with_structured_output(schema, method="json_schema").invoke("x")

    assert strict_violations(sent[0]["response_format"]["json_schema"]["schema"]) == []
