from pathlib import Path

from psycopg.rows import dict_row
from psycopg_pool import AsyncConnectionPool

MIGRATIONS_DIR = Path(__file__).parent / "migrations"

# Diisi saat startup (main.py / cli.py); dipakai node graph & tool chat lewat app.repo.
pool: AsyncConnectionPool | None = None


def make_pool(url: str) -> AsyncConnectionPool:
    # autocommit + prepare_threshold=0 diwajibkan checkpointer LangGraph yang berbagi pool ini.
    return AsyncConnectionPool(
        url,
        open=False,
        kwargs={"autocommit": True, "row_factory": dict_row, "prepare_threshold": 0},
    )


async def migrate(pool: AsyncConnectionPool) -> None:
    """Jalankan file migrations/*.sql yang belum pernah dijalankan, urut nama file."""
    # ponytail: tanpa advisory lock, aman selama agent-api cuma satu instance.
    async with pool.connection() as conn:
        await conn.execute(
            "CREATE TABLE IF NOT EXISTS schema_migrations "
            "(name text PRIMARY KEY, applied_at timestamptz NOT NULL DEFAULT now())"
        )
        cur = await conn.execute("SELECT name FROM schema_migrations")
        applied = {row["name"] for row in await cur.fetchall()}
        for path in sorted(MIGRATIONS_DIR.glob("*.sql")):
            if path.name in applied:
                continue
            async with conn.transaction():
                # prepare=False: file migrasi berisi banyak perintah, tidak bisa jadi prepared statement.
                await conn.execute(path.read_text(encoding="utf-8"), prepare=False)
                await conn.execute("INSERT INTO schema_migrations (name) VALUES (%s)", (path.name,))
