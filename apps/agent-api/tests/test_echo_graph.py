from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command

from app.graphs import echo


def _config(thread_id: str) -> dict:
    return {"configurable": {"thread_id": thread_id}}


def test_echo_berhenti_di_interrupt_dengan_pertanyaan():
    graph = echo.build(InMemorySaver())

    result = graph.invoke({"message": "halo"}, _config("t1"))

    assert result["__interrupt__"][0].value == {"question": "Balas pesan ini: halo"}
    assert "echo" not in result


def test_echo_selesai_setelah_resume():
    graph = echo.build(InMemorySaver())
    graph.invoke({"message": "halo"}, _config("t2"))

    result = graph.invoke(Command(resume="dunia"), _config("t2"))

    assert result["echo"] == "halo -> dunia"
    assert "__interrupt__" not in result


def test_thread_berbeda_tidak_saling_mengganggu():
    graph = echo.build(InMemorySaver())
    graph.invoke({"message": "a"}, _config("x"))
    graph.invoke({"message": "b"}, _config("y"))

    assert graph.invoke(Command(resume="1"), _config("y"))["echo"] == "b -> 1"
    assert graph.invoke(Command(resume="2"), _config("x"))["echo"] == "a -> 2"
