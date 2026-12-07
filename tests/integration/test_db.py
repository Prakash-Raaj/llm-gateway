import asyncpg
import pytest

from app.db import init_db
from app.main import app


# One vector of the table's size, mostly zeros
def vec(*first: float, dims: int = 768) -> list[float]:
    return list(first) + [0.0] * (dims - len(first))


async def test_semantic_cache_table_has_configured_dimensions(client):
    dims = await app.state.db.fetchval(
        "SELECT atttypmod FROM pg_attribute WHERE attrelid = 'semantic_cache'::regclass AND attname = 'embedding'"
    )
    assert dims == 768


async def test_hnsw_index_uses_cosine_distance(client):
    indexdef = await app.state.db.fetchval(
        "SELECT indexdef FROM pg_indexes WHERE indexname = 'semantic_cache_embedding_hnsw'"
    )
    assert "hnsw" in indexdef
    assert "vector_cosine_ops" in indexdef


async def test_python_list_round_trips_through_vector_column(client):
    v = vec(0.1, 0.2, 0.3)
    await app.state.db.execute(
        "INSERT INTO semantic_cache (model, prompt, embedding, response) VALUES ($1, $2, $3, $4)",
        "mock", "hello", v, '{"answer": "hi"}',
    )
    stored = await app.state.db.fetchval("SELECT embedding FROM semantic_cache")
    assert stored.to_list() == pytest.approx(v)  # float32 in Postgres, so not exactly equal


async def test_wrong_vector_size_is_rejected(client):
    with pytest.raises(asyncpg.DataError, match="expected 768 dimensions"):
        await app.state.db.execute(
            "INSERT INTO semantic_cache (model, prompt, embedding, response) VALUES ($1, $2, $3, $4)",
            "mock", "hello", [0.1, 0.2, 0.3], "{}",
        )


async def test_startup_fails_if_config_dimensions_change(client):
    async with app.state.db.acquire() as conn:
        with pytest.raises(RuntimeError, match=r"vector\(768\) but config says 1024"):
            await init_db(conn, 1024)


async def test_nearest_neighbour_query_can_use_hnsw_index(client):
    async with app.state.db.acquire() as conn, conn.transaction():
        await conn.execute("SET LOCAL enable_seqscan = off")  # tiny table: force the planner to show the index
        plan = await conn.fetch(
            "EXPLAIN SELECT id FROM semantic_cache ORDER BY embedding <=> $1 LIMIT 5", vec(1.0)
        )
    assert "semantic_cache_embedding_hnsw" in "\n".join(r[0] for r in plan)