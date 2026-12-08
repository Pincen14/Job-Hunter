"""Tracing ke Langfuse self-host v2.

Handler LangChain bawaan SDK v2 tidak jalan di LangChain 1.x (mengimpor modul yang sudah dihapus),
jadi di sini handler kecil sendiri: tiap graph/node → span, tiap panggilan LLM → generation + token.
ponytail: handler minimal; ganti ke Langfuse v3 + `langfuse.langchain.CallbackHandler` saat pindah ke server besar.
"""
import logging
from uuid import UUID

from langchain_core.callbacks import BaseCallbackHandler
from langgraph.errors import GraphBubbleUp

from app.config import settings

log = logging.getLogger(__name__)
_client = None


def _get_client():
    global _client
    if _client is None and settings.is_tracing_enabled:
        from langfuse import Langfuse

        _client = Langfuse(
            public_key=settings.langfuse_public_key,
            secret_key=settings.langfuse_secret_key,
            host=settings.langfuse_host,
        )
    return _client


def callbacks(run_id: str, graph_name: str) -> list:
    """Satu trace per eksekusi; run awal & resume dikelompokkan lewat session_id = run_id."""
    try:
        client = _get_client()
        if client is None:
            return []
        return [LangfuseTracer(client.trace(name=graph_name, session_id=run_id))]
    except Exception:  # tracing tidak boleh menggagalkan run
        log.exception("gagal menyiapkan tracing Langfuse; run jalan tanpa trace")
        return []


def flush() -> None:
    if _client is not None:
        _client.flush()


class LangfuseTracer(BaseCallbackHandler):
    def __init__(self, trace):
        self.trace = trace
        self.observations: dict[UUID, object] = {}

    def _parent(self, parent_run_id: UUID | None):
        return self.observations.get(parent_run_id, self.trace)

    def on_chain_start(self, serialized, inputs, *, run_id, parent_run_id=None, **kwargs):
        name = kwargs.get("name") or (serialized or {}).get("name") or "chain"
        self.observations[run_id] = self._parent(parent_run_id).span(name=name, input=inputs)

    def on_chain_end(self, outputs, *, run_id, parent_run_id=None, **kwargs):
        span = self.observations.pop(run_id, None)
        if span is not None:
            span.end(output=outputs)
        if parent_run_id is None:
            self.trace.update(output=outputs)

    def on_chain_error(self, error, *, run_id, **kwargs):
        span = self.observations.pop(run_id, None)
        if span is None:
            return
        if isinstance(error, GraphBubbleUp):  # interrupt = berhenti menunggu jawaban, bukan error
            span.end(status_message="interrupted")
        else:
            span.end(level="ERROR", status_message=repr(error))

    def on_chat_model_start(self, serialized, messages, *, run_id, parent_run_id=None,
                            invocation_params=None, metadata=None, **kwargs):
        params = invocation_params or {}
        model = params.get("model") or params.get("model_name") or (metadata or {}).get("ls_model_name")
        self.observations[run_id] = self._parent(parent_run_id).generation(
            name=kwargs.get("name") or "llm", model=model, input=messages
        )

    def on_llm_end(self, response, *, run_id, **kwargs):
        generation = self.observations.pop(run_id, None)
        if generation is None:
            return
        first = response.generations[0][0] if response.generations and response.generations[0] else None
        usage = getattr(getattr(first, "message", None), "usage_metadata", None)
        generation.end(
            output=first.text if first else None,
            usage_details={"input": usage["input_tokens"], "output": usage["output_tokens"]} if usage else None,
        )

    def on_llm_error(self, error, *, run_id, **kwargs):
        generation = self.observations.pop(run_id, None)
        if generation is not None:
            generation.end(level="ERROR", status_message=repr(error))
