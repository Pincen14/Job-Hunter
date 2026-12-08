from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command

from app.graphs import echo
from app.tracing import LangfuseTracer


class FakeObservation:
    """Meniru trace/span Langfuse; mencatat setiap start & end ke log bersama."""

    def __init__(self, log: list, name: str):
        self.log = log
        self.name = name

    def span(self, name, input=None):
        self.log.append(("start", name))
        return FakeObservation(self.log, name)

    def end(self, **kwargs):
        self.log.append(("end", self.name, kwargs.get("level"), kwargs.get("status_message")))

    def update(self, **kwargs):
        self.log.append(("trace_output", self.name))


def _run(graph, value, thread_id):
    log: list = []
    config = {"configurable": {"thread_id": thread_id}, "callbacks": [LangfuseTracer(FakeObservation(log, "echo"))]}
    graph.invoke(value, config)
    return log


def test_interrupt_dicatat_sebagai_berhenti_bukan_error():
    log = _run(echo.build(InMemorySaver()), {"message": "halo"}, "t1")

    ask_end = [entry for entry in log if entry[0] == "end" and entry[1] == "ask"]
    assert ask_end == [("end", "ask", None, "interrupted")]
    assert not [entry for entry in log if entry[0] == "end" and entry[2] == "ERROR"]


def test_setiap_span_yang_dibuka_ditutup_setelah_resume():
    graph = echo.build(InMemorySaver())
    _run(graph, {"message": "halo"}, "t2")

    log = _run(graph, Command(resume="dunia"), "t2")

    started = [entry[1] for entry in log if entry[0] == "start"]
    ended = [entry[1] for entry in log if entry[0] == "end"]
    assert "respond" in started
    assert sorted(started) == sorted(ended)
    assert ("trace_output", "echo") in log
