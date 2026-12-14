"""LLM & embedding palsu: tes tidak butuh API key dan hasilnya pasti."""
import os

# Tes tidak boleh mengirim trace ke LangSmith, walaupun .env menyalakannya. Harus sebelum LangChain diimpor.
for _key in ("LANGSMITH_TRACING", "LANGSMITH_TRACING_V2", "LANGCHAIN_TRACING", "LANGCHAIN_TRACING_V2"):
    os.environ[_key] = "false"

import pytest

from app.agents import llm


class FakeLLM:
    def __init__(self):
        self.responders = {}  # schema → fungsi(prompt) → instance schema | None
        self.vectors = {}  # potongan teks → vektor
        self.calls = []

    def on(self, schema, responder):
        self.responders[schema] = responder

    async def structured(self, role, prompt, schema):
        self.calls.append((role, schema.__name__, prompt))
        return self.responders[schema](prompt)

    async def embed(self, texts):
        def vector_for(text):
            return next((v for key, v in self.vectors.items() if key in text), [0.0, 0.0, 1.0])
        return [vector_for(t) for t in texts]


@pytest.fixture
def fake_llm(monkeypatch):
    fake = FakeLLM()
    monkeypatch.setattr(llm, "structured", fake.structured)
    monkeypatch.setattr(llm, "embed", fake.embed)
    return fake
