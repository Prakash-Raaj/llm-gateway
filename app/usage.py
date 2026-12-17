import asyncio
import logging

from pydantic import BaseModel

log = logging.getLogger(__name__)


# One row in usage_logs

class UsageRecord(BaseModel):
    api_key_id: int
    model: str
    provider: str | None = None
    provider_model: str | None = None
    stream: bool = False
    status_code: int
    prompt_tokens: int = 0
    completion_tokens: int = 0
    latency_ms : int
    cost_usd : float = 0.0
    error: str | None = None
    fallback : bool = False # served by a fallback, not the requestor model
    cache_hit:bool = False
    cache_status: str | None = None  # HIT, SEMANTIC_HIT, MISS, BYPASS

INSERT_SQL = """
INSERT INTO usage_logs (api_key_id, model, provider, provider_model, stream, status_code,
                        prompt_tokens, completion_tokens, latency_ms, cost_usd, 
                        error, fallback, cache_hit, cache_status)
VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12, $13, $14)
"""


# One row in provider_errors: a single failed (or skipped) provider attempt
class ProviderErrorRecord(BaseModel):
    api_key_id: int
    model: str
    provider: str
    provider_model: str
    error_type: str
    error: str | None = None


ERROR_INSERT_SQL = """
INSERT INTO provider_errors (api_key_id, model, provider, provider_model, error_type, error)
VALUES ($1, $2, $3, $4, $5, $6)
"""

LogRecord = UsageRecord | ProviderErrorRecord

# Collects records in memory and writes them to Postgres in the background

class UsageLogger:

    def __init__(self, pool, max_queue: int = 10_000, batch_size : int = 100):
        self.pool = pool
        self.queue : asyncio.Queue[LogRecord] = asyncio.Queue(maxsize=max_queue)
        self.batch_size = batch_size
        self._task : asyncio.Task | None = None

    # Start the background worker (call once at startup)
    def start(self) -> None:
        self._task = asyncio.create_task(self._run())

    # Called by the endpoint: instant, never waits for the database
    def log(self, record: LogRecord) -> None:
        try:
            self.queue.put_nowait(record)
        except asyncio.QueueFull:
            log.warning("Usage queue full, dropping record")
    
    # Worker loop: wait for a record, grab any others already waiting, write them together
    async def _run(self) -> None:
        while True:
            batch = [await self.queue.get()]
            while len(batch) < self.batch_size and not self.queue.empty():
                batch.append(self.queue.get_nowait())
            try:
                await self._write(batch)
            except Exception:
                log.exception("Failed to write %d usage records", len(batch))

    # One executemany per table in the batch
    async def _write(self, batch: list[LogRecord])-> None:
        usage = [r for r in batch if isinstance(r, UsageRecord)]
        errors = [r for r in batch if isinstance(r, ProviderErrorRecord)]
        if usage:
            await self.pool.executemany(INSERT_SQL, [
                (r.api_key_id, r.model, r.provider, r.provider_model, r.stream,
                 r.status_code, r.prompt_tokens, r.completion_tokens, r.latency_ms,
                 r.cost_usd, r.error, r.fallback, r.cache_hit, r.cache_status) for r in usage
            ])
        if errors:
            await self.pool.executemany(ERROR_INSERT_SQL, [
                (r.api_key_id, r.model, r.provider, r.provider_model, r.error_type, r.error) for r in errors
            ])

    # Stop the worker and write whatever is still in the queue (call at shutdown)
    async def stop(self) -> None:
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
        remaining = []
        while not self.queue.empty():
            remaining.append(self.queue.get_nowait())
        if remaining:
            await self._write(remaining)