"""Graph untuk LangGraph Studio (langgraph.json). Checkpointer disediakan server Studio, jadi di sini None."""
from app.graphs import GRAPHS

echo = GRAPHS["echo"](None)
screen_jobs = GRAPHS["screen_jobs"](None)
application_kit = GRAPHS["application_kit"](None)
learn_preferences = GRAPHS["learn_preferences"](None)
chat = GRAPHS["chat"](None)
