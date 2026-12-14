"""Client lifecycle: ContextVar isolation, use_client."""

from __future__ import annotations

from typing import cast

import pytest
from supabase import AsyncClient, acreate_client

from supabase_orm._async import (
    SupabaseORMUsageError,
    get_client,
    init,
    set_client,
    shutdown,
    use_client,
)
from supabase_orm._async._client import _client_override


def test_get_client_without_init_raises():
    set_client(None)
    with pytest.raises(SupabaseORMUsageError, match="not initialized"):
        get_client()


def test_set_and_get_roundtrip():
    sentinel = object()
    try:
        set_client(cast(AsyncClient, sentinel))
        assert get_client() is sentinel
    finally:
        set_client(None)


def test_set_none_clears():
    set_client(cast(AsyncClient, object()))
    set_client(None)
    with pytest.raises(SupabaseORMUsageError):
        get_client()


# ─── init / shutdown ─────────────────────────────────────────────────────


async def _real_client() -> AsyncClient:
    """A real supabase-py client; building one sends no requests."""
    return await acreate_client("https://example.supabase.co", "k" * 40)


def _pools(client: AsyncClient) -> dict:
    """Every sub-client's HTTP pool (builds the lazy storage/functions ones)."""
    return {
        "postgrest": client.postgrest.session,
        "auth": client.auth._http_client,
        "storage": client.storage.session,
        "functions": client.functions._client,
    }


async def test_init_binds_and_returns_client():
    client = await _real_client()
    try:
        assert init(client) is client
        assert get_client() is client
    finally:
        await shutdown()


async def test_shutdown_closes_every_http_pool():
    client = await _real_client()
    pools = _pools(client)
    init(client)
    await shutdown()
    assert [name for name, pool in pools.items() if not pool.is_closed] == []
    with pytest.raises(SupabaseORMUsageError):
        get_client()


async def test_shutdown_does_not_build_unused_sub_clients():
    client = await _real_client()
    init(client)
    await shutdown()
    assert client._storage is None
    assert client._functions is None


async def test_shutdown_does_not_close_set_client_owned():
    """set_client() doesn't transfer ownership: shutdown() unbinds only."""
    client = await _real_client()
    pools = _pools(client)
    set_client(client)
    await shutdown()
    assert [name for name, pool in pools.items() if pool.is_closed] == []
    with pytest.raises(SupabaseORMUsageError):
        get_client()


async def test_init_warns_when_replacing_an_owned_client(caplog):
    first, second = await _real_client(), await _real_client()
    try:
        init(first)
        with caplog.at_level("WARNING", logger="supabase_orm"):
            init(second)
        assert "still open" in caplog.text
    finally:
        await shutdown()


async def test_shutdown_idempotent_and_safe_with_no_client():
    await shutdown()  # no client ever bound — must not raise
    await shutdown()  # repeat — still no-op


# ─── use_client ──────────────────────────────────────────────────────────


async def test_use_client_scopes_to_block():
    outer = object()
    inner = object()
    set_client(cast(AsyncClient, outer))
    try:
        assert get_client() is outer
        async with use_client(cast(AsyncClient, inner)):
            assert get_client() is inner
        assert get_client() is outer
    finally:
        set_client(None)


async def test_use_client_restores_even_on_exception():
    outer = object()
    set_client(cast(AsyncClient, outer))
    try:
        with pytest.raises(RuntimeError):
            async with use_client(cast(AsyncClient, object())):
                raise RuntimeError("boom")
        assert get_client() is outer
    finally:
        set_client(None)


# ─── ContextVar semantics ────────────────────────────────────────────────


def test_override_is_a_contextvar():
    """Sanity check: the per-request override backend is a ContextVar so
    use_client() doesn't leak across concurrent requests."""
    from contextvars import ContextVar

    assert isinstance(_client_override, ContextVar)


# ─── QueryBuilder resolves client at terminal time, not chain start ──────


async def test_querybuilder_resolves_client_at_terminal_not_at_chain_start():
    """Build a chain under client A, swap to client B before calling the
    terminal — the request must hit B, not the captured A. Proves the
    per-request RLS / use_client() story works even when chains span
    context boundaries."""
    from supabase_orm._async import SupabaseModel
    from tests._async.conftest import FakeClient, FakeResponse

    class Pet(SupabaseModel, table="pets_ctx"):
        id: int
        name: str

    client_a = FakeClient()
    client_b = FakeClient()
    client_b.queue(FakeResponse(data=[{"id": 1, "name": "B-pet"}]))

    set_client(cast(AsyncClient, client_a))
    try:
        # Build chain under client A.
        qb = Pet.query.eq("name", "x")
        # Swap client mid-flight (the FastAPI middleware pattern).
        async with use_client(cast(AsyncClient, client_b)):
            rows = await qb.all()
        # Request hit B (we queued B's response and got it back); A was
        # never touched.
        assert client_a.builders == []
        assert len(client_b.builders) == 1
        assert rows[0].name == "B-pet"
    finally:
        set_client(None)


# gen_sync: skip-block
# ─── Asyncio-specific concurrency regressions ────────────────────────────
#
# Sibling-task isolation under asyncio.gather / asyncio.create_task. No
# sync analog — sync use_client is thread-scoped, not task-scoped.
import asyncio


async def test_use_client_isolates_concurrent_tasks():
    """Each task gets its own ContextVar copy — JWTs cannot leak across
    concurrent requests."""
    set_client(cast(AsyncClient, object()))

    async def task(label: str) -> object:
        marker = f"client-{label}"
        async with use_client(cast(AsyncClient, marker)):
            # Yield control so the other task gets to run between set & read.
            await asyncio.sleep(0)
            return get_client()

    try:
        results = await asyncio.gather(task("a"), task("b"), task("c"))
        assert results == ["client-a", "client-b", "client-c"]
    finally:
        set_client(None)


async def test_set_client_visible_across_independent_tasks():
    """Reproduces the bug a ContextVar-only design has under ASGI servers.

    Uvicorn runs ``lifespan`` in one task and each request handler in a
    separate, sibling task. ``ContextVar.set()`` only mutates the
    setter's own context; sibling tasks (request handlers) inherit
    uvicorn's root context, where the var is still its default.

    set_client() must therefore propagate to ALL tasks — not just
    descendants of the setter — by storing in a module global. This test
    spawns the setter as a finished sibling task, then a separate reader
    task; the reader must see what the setter wrote."""
    sentinel = object()

    async def setter() -> None:
        set_client(cast(AsyncClient, sentinel))

    async def reader():
        return get_client()

    try:
        await asyncio.create_task(setter())  # completes before we read
        result = await asyncio.create_task(reader())
        assert result is sentinel
    finally:
        set_client(None)


async def test_use_client_override_still_isolated_per_task():
    """The default is a global, but per-request use_client() overrides
    must STILL be ContextVar-isolated — otherwise concurrent requests
    overwrite each other's RLS-scoped client."""
    default = object()
    set_client(cast(AsyncClient, default))

    async def request(label: str) -> tuple[object, object]:
        per_request = f"client-{label}"
        async with use_client(cast(AsyncClient, per_request)):
            await asyncio.sleep(0)  # let other tasks run between set & read
            return get_client(), per_request

    try:
        results = await asyncio.gather(request("a"), request("b"), request("c"))
        # Each task saw its own override, not anyone else's.
        for got, expected in results:
            assert got == expected
        # After all overrides exit, default is back.
        assert get_client() is default
    finally:
        set_client(None)


# gen_sync: end-skip
