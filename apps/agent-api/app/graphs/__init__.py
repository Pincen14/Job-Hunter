from app.graphs import application_kit, chat, echo, learn_preferences, screen_jobs

# Nama graph (dipakai di POST /runs) → fungsi build(checkpointer).
GRAPHS = {
    "echo": echo.build,
    "screen_jobs": screen_jobs.build,
    "application_kit": application_kit.build,
    "learn_preferences": learn_preferences.build,
    "chat": chat.build,
}
