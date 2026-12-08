"""Graph chat: Chat Assistant RAG (docs/ARCHITECTURE.md §8a).

receive → assistant ⇄ tools (tool tulis: interrupt konfirmasi) → finish
Riwayat percakapan tersimpan di checkpointer per thread_id (ID chat Telegram).
"""
import json
from typing import TypedDict

from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage, trim_messages
from langgraph.graph import END, START, MessagesState, StateGraph
from langgraph.prebuilt import ToolNode, tools_condition

from app import repo
from app.agents import llm
from app.agents.chat_tools import TOOLS, WRITE_TOOLS

HISTORY_MESSAGES = 30  # riwayat yang dikirim ke LLM; yang lebih lama tetap di checkpoint
PROFILE_SUMMARY_FIELDS = ("skills", "interests", "location", "expectations", "dealbreakers")


class ChatInput(TypedDict):
    message: str


class ChatState(MessagesState, total=False):
    message: str
    reply: str
    citations: list


class ChatOutput(TypedDict, total=False):
    reply: str
    citations: list


def receive(state: ChatState) -> dict:
    # Pesan baru datang saat konfirmasi Ya/Batal belum dijawab → tutup tool call yang menggantung,
    # kalau tidak provider LLM menolak riwayat (tool call tanpa jawaban).
    messages = state.get("messages") or []
    last = messages[-1] if messages else None
    pending = last.tool_calls if isinstance(last, AIMessage) else []
    cancelled = [ToolMessage("dibatalkan: pengguna mengirim pesan baru", tool_call_id=call["id"]) for call in pending]
    return {"messages": [*cancelled, HumanMessage(state["message"])]}


async def assistant(state: ChatState) -> dict:
    profile = await repo.load_profile()
    summary = {k: profile.get(k) for k in PROFILE_SUMMARY_FIELDS} if profile else "profil belum diisi"
    system = SystemMessage(llm.render("chat_assistant", profile_summary=llm.as_json(summary)))
    history = trim_messages(state["messages"], max_tokens=HISTORY_MESSAGES, token_counter=len,
                            strategy="last", start_on="human")
    model = llm.chat_model("fast").bind_tools(TOOLS)
    return {"messages": [one_write_at_most(await model.ainvoke([system, *history]))]}


def one_write_at_most(message: AIMessage) -> AIMessage:
    """Tool tulis memakai interrupt; dua interrupt dalam satu langkah membuat jawaban Ya/Batal bisa nyasar
    ke tool lain. Jika ada tool tulis, jalankan hanya tool tulis pertama (sisanya bisa diminta lagi oleh LLM)."""
    writes = [c for c in message.tool_calls if c["name"] in WRITE_TOOLS]
    if not writes or len(message.tool_calls) == 1:
        return message
    return message.model_copy(update={"tool_calls": writes[:1]})


def parse_reply(content: str) -> dict:
    """Prompt meminta JSON {reply, citations}; jika model menjawab teks biasa, pakai apa adanya."""
    text = content.strip().removeprefix("```json").removeprefix("```").removesuffix("```").strip()
    try:
        data = json.loads(text)
        if isinstance(data, dict) and isinstance(data.get("reply"), str):
            return {"reply": data["reply"], "citations": data.get("citations") or []}
    except json.JSONDecodeError:
        pass
    return {"reply": content.strip(), "citations": []}


def finish(state: ChatState) -> dict:
    last = state["messages"][-1]
    content = last.content if isinstance(last, AIMessage) and isinstance(last.content, str) else ""
    return parse_reply(content or "Maaf, aku belum bisa menjawab. Coba ulangi pertanyaannya.")


def build(checkpointer):
    graph = StateGraph(ChatState, input_schema=ChatInput, output_schema=ChatOutput)
    graph.add_node("receive", receive)
    graph.add_node("assistant", assistant)
    # handle_tool_errors: error di tool (mis. job_id tidak valid) dikembalikan ke LLM, bukan menggagalkan chat.
    graph.add_node("tools", ToolNode(TOOLS, handle_tool_errors=True))
    graph.add_node("finish", finish)
    graph.add_edge(START, "receive")
    graph.add_edge("receive", "assistant")
    graph.add_conditional_edges("assistant", tools_condition, {"tools": "tools", END: "finish"})
    graph.add_edge("tools", "assistant")
    graph.add_edge("finish", END)
    return graph.compile(checkpointer=checkpointer)
