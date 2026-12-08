"""Graph dummy Fase 1: menguji interrupt → resume lewat API."""
from typing import Any, TypedDict

from langgraph.graph import END, START, StateGraph
from langgraph.types import interrupt


class EchoState(TypedDict, total=False):
    message: str
    reply: Any
    echo: str


def ask(state: EchoState) -> EchoState:
    reply = interrupt({"question": f"Balas pesan ini: {state['message']}"})
    return {"reply": reply}


def respond(state: EchoState) -> EchoState:
    return {"echo": f"{state['message']} -> {state['reply']}"}


def build(checkpointer):
    graph = StateGraph(EchoState)
    graph.add_node("ask", ask)
    graph.add_node("respond", respond)
    graph.add_edge(START, "ask")
    graph.add_edge("ask", "respond")
    graph.add_edge("respond", END)
    return graph.compile(checkpointer=checkpointer)
