"""AsyncClient lifecycle.

Bind a client once at startup, optionally override per-request::

    # FastAPI / ASGI
    async with lifespan(URL, KEY):
        ...

    # scripts, cron, Celery
    init(await acreate_client(URL, KEY))
    ...
    await shutdown()

    # per-request RLS (FastAPI middleware); request clients share one HTTP
    # pool, so none is left open per request
    http = httpx.AsyncClient()

    @app.middleware("http")
    async def per_request_client(request, call_next):
        if (auth := request.headers.get("authorization")):
            client = await acreate_client(
                URL, ANON_KEY, AsyncClientOptions(httpx_client=http)
            )
            client.postgrest.auth(auth.removeprefix("Bearer "))
            async with use_client(client):
                return await call_next(request)
        return await call_next(request)

Per-request ``use_client()`` is the only safe pattern for RLS under
concurrent load: mutating headers on the app-wide client leaks across
overlapping requests because the postgrest sub-client is shared.
``ContextVar`` isolates references, not the objects they point at.
"""

from __future__ import annotations

import logging
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from contextvars import ContextVar

from supabase import AsyncClient, AsyncClientOptions, acreate_client

from .._exceptions import SupabaseORMUsageError

_log = logging.getLogger("supabase_orm")

# Two-level lookup: a module global for the app-wide default (visible to
# every task — ASGI request handlers are siblings of the lifespan task,
# not children, so ContextVar inheritance wouldn't reach them), plus a
# ContextVar override for per-request scoping via use_client().
_default_client: AsyncClient | None = None
_client_override: ContextVar[AsyncClient | None] = ContextVar(
    "supabase_orm_client_override", default=None
)
# Non-None iff init()/lifespan() registered ownership; shutdown() closes.
_owned_client: AsyncClient | None = None


def get_client() -> AsyncClient:
    c = _client_override.get() or _default_client
    if c is None:
        raise SupabaseORMUsageError(
            "Supabase AsyncClient not initialized. "
            "Wrap your app startup in `async with lifespan(url, key):` "
            "or call `set_client(client)` directly."
        )
    return c


def set_client(client: AsyncClient | None) -> None:
    """Bind ``client`` as the app-wide default; caller keeps ownership.

    ``shutdown()`` unbinds but does not close. For ownership transfer use
    :func:`init`.
    """
    global _default_client
    _default_client = client


def init(client: AsyncClient) -> AsyncClient:
    """Bind ``client`` and transfer ownership: ``shutdown()`` will close it.

    Returns ``client`` for inline composition::

        init(await acreate_client(URL, KEY))
    """
    global _owned_client
    if _owned_client is not None and _owned_client is not client:
        _log.warning(
            "supabase_orm: init() replaced an owned client that is still open; "
            "call shutdown() first to close it."
        )
    _owned_client = client
    set_client(client)
    return client


async def shutdown() -> None:
    """Unbind the app-wide client. Closes it if :func:`init` registered ownership.

    Idempotent; no-op when nothing was bound. Subclient close failures
    are logged, not raised.
    """
    global _owned_client
    set_client(None)
    if _owned_client is None:
        return
    client, _owned_client = _owned_client, None
    # No AsyncClient close: close each sub-client pool. Private attrs, so a
    # rename (or a lazy sub-client never built) is skipped, not a crash.
    for sub, attr in (
        ("_postgrest", "session"),
        ("auth", "_http_client"),
        ("_storage", "session"),
        ("_functions", "_client"),
    ):
        pool = getattr(getattr(client, sub, None), attr, None)
        if pool is None:
            continue
        try:
            await pool.aclose()
        except Exception as exc:  # noqa: BLE001
            _log.warning("supabase_orm: failed to close %s: %r", sub, exc)


@asynccontextmanager
async def use_client(client: AsyncClient) -> AsyncGenerator[AsyncClient]:
    """Bind ``client`` for the duration of the ``async with`` block only.

    Per-task isolated — concurrent requests don't see each other's
    overrides.
    """
    token = _client_override.set(client)
    try:
        yield client
    finally:
        _client_override.reset(token)


@asynccontextmanager
async def lifespan(
    url: str, key: str, options: AsyncClientOptions | None = None
) -> AsyncGenerator[AsyncClient]:
    """Context manager that owns one ``AsyncClient`` for its lifetime.

    Builds the client, hands ownership to the orm via :func:`init`,
    drains pools on exit via :func:`shutdown`.

    Args:
        url: Supabase project URL.
        key: API key.
        options: Passed to ``acreate_client``, e.g.
            ``AsyncClientOptions(postgrest_client_retry=False)``.
    """
    client = init(await acreate_client(url, key, options))
    try:
        yield client
    finally:
        await shutdown()
