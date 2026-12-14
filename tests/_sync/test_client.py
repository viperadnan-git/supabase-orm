# DO NOT EDIT — generated from tests/_async/test_client.py by scripts/gen_sync.py.
# Run `python scripts/gen_sync.py` (or rebuild the package) to regenerate.

"""Client lifecycle: ContextVar isolation, use_client."""

from __future__ import annotations

from typing import cast

import pytest
from supabase import Client, create_client

from supabase_orm._sync import (
    SupabaseORMUsageError,
    get_client,
    init,
    set_client,
    shutdown,
    use_client,
)
from supabase_orm._sync._client import _client_override


def test_get_client_without_init_raises():
    set_client(None)
    with pytest.raises(SupabaseORMUsageError, match="not initialized"):
        get_client()


def test_set_and_get_roundtrip():
    sentinel = object()
    try:
        set_client(cast(Client, sentinel))
        assert get_client() is sentinel
    finally:
        set_client(None)


def test_set_none_clears():
    set_client(cast(Client, object()))
    set_client(None)
    with pytest.raises(SupabaseORMUsageError):
        get_client()


# ─── init / shutdown ─────────────────────────────────────────────────────


def _real_client() -> Client:
    """A real supabase-py client; building one sends no requests."""
    return create_client("https://example.supabase.co", "k" * 40)


def _pools(client: Client) -> dict:
    """Every sub-client's HTTP pool (builds the lazy storage/functions ones)."""
    return {
        "postgrest": client.postgrest.session,
        "auth": client.auth._http_client,
        "storage": client.storage.session,
        "functions": client.functions._client,
    }


def test_init_binds_and_returns_client():
    client = _real_client()
    try:
        assert init(client) is client
        assert get_client() is client
    finally:
        shutdown()


def test_shutdown_closes_every_http_pool():
    client = _real_client()
    pools = _pools(client)
    init(client)
    shutdown()
    assert [name for name, pool in pools.items() if not pool.is_closed] == []
    with pytest.raises(SupabaseORMUsageError):
        get_client()


def test_shutdown_does_not_build_unused_sub_clients():
    client = _real_client()
    init(client)
    shutdown()
    assert client._storage is None
    assert client._functions is None


def test_shutdown_does_not_close_set_client_owned():
    """set_client() doesn't transfer ownership: shutdown() unbinds only."""
    client = _real_client()
    pools = _pools(client)
    set_client(client)
    shutdown()
    assert [name for name, pool in pools.items() if pool.is_closed] == []
    with pytest.raises(SupabaseORMUsageError):
        get_client()


def test_init_warns_when_replacing_an_owned_client(caplog):
    first, second = _real_client(), _real_client()
    try:
        init(first)
        with caplog.at_level("WARNING", logger="supabase_orm"):
            init(second)
        assert "still open" in caplog.text
    finally:
        shutdown()


def test_shutdown_idempotent_and_safe_with_no_client():
    shutdown()  # no client ever bound — must not raise
    shutdown()  # repeat — still no-op


# ─── use_client ──────────────────────────────────────────────────────────


def test_use_client_scopes_to_block():
    outer = object()
    inner = object()
    set_client(cast(Client, outer))
    try:
        assert get_client() is outer
        with use_client(cast(Client, inner)):
            assert get_client() is inner
        assert get_client() is outer
    finally:
        set_client(None)


def test_use_client_restores_even_on_exception():
    outer = object()
    set_client(cast(Client, outer))
    try:
        with pytest.raises(RuntimeError):
            with use_client(cast(Client, object())):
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


def test_querybuilder_resolves_client_at_terminal_not_at_chain_start():
    """Build a chain under client A, swap to client B before calling the
    terminal — the request must hit B, not the captured A. Proves the
    per-request RLS / use_client() story works even when chains span
    context boundaries."""
    from supabase_orm._sync import SupabaseModel
    from tests._sync.conftest import FakeClient, FakeResponse

    class Pet(SupabaseModel, table="pets_ctx"):
        id: int
        name: str

    client_a = FakeClient()
    client_b = FakeClient()
    client_b.queue(FakeResponse(data=[{"id": 1, "name": "B-pet"}]))

    set_client(cast(Client, client_a))
    try:
        # Build chain under client A.
        qb = Pet.query.eq("name", "x")
        # Swap client mid-flight (the FastAPI middleware pattern).
        with use_client(cast(Client, client_b)):
            rows = qb.all()
        # Request hit B (we queued B's response and got it back); A was
        # never touched.
        assert client_a.builders == []
        assert len(client_b.builders) == 1
        assert rows[0].name == "B-pet"
    finally:
        set_client(None)
