"""Run the README and quick start examples against fake clients."""

from __future__ import annotations

import ast
import re
import sys
import types
from pathlib import Path
from uuid import uuid4

import pytest
import supabase

from supabase_orm._async import _client as async_client
from supabase_orm._sync import _client as sync_client
from tests._async.conftest import FakeClient as AsyncFakeClient
from tests._async.conftest import FakeResponse
from tests._sync.conftest import FakeClient as SyncFakeClient

ROOT = Path(__file__).parents[1]


def _code(path: str, heading: str) -> str:
    """First python block under ``## heading`` in a Markdown file."""
    text = (ROOT / path).read_text()
    section = re.search(
        rf"^## {re.escape(heading)}\n(.*?)(?=^## |\Z)", text, re.S | re.M
    )
    assert section, f"{path}: no '## {heading}' section"
    code = re.search(r"```python\n(.*?)```", section.group(1), re.S)
    assert code, f"{path}: no python block under '## {heading}'"
    return code.group(1)


@pytest.fixture(autouse=True)
def _isolate_client(monkeypatch: pytest.MonkeyPatch) -> None:
    """Restore the global client after each example; ``lifespan``/``init`` would
    otherwise orphan the integration suite's live client."""
    for mod in (async_client, sync_client):
        monkeypatch.setattr(mod, "_default_client", mod._default_client)
        monkeypatch.setattr(mod, "_owned_client", mod._owned_client)


def _module(name: str, monkeypatch: pytest.MonkeyPatch, **names: object) -> dict:
    """Namespace of a registered module, so pydantic can resolve the models."""
    mod = types.ModuleType(f"example_{name}")
    mod.__dict__.update(SUPABASE_URL="u", SUPABASE_KEY="k", **names)
    monkeypatch.setitem(sys.modules, mod.__name__, mod)
    return mod.__dict__


async def _run_async(
    code: str,
    name: str,
    fake: AsyncFakeClient,
    monkeypatch: pytest.MonkeyPatch,
    **names: object,
) -> dict:
    async def acreate_client(*_: object) -> AsyncFakeClient:
        return fake

    monkeypatch.setattr(async_client, "acreate_client", acreate_client)
    ns = _module(name, monkeypatch, **names)
    await eval(compile(code, name, "exec", flags=ast.PyCF_ALLOW_TOP_LEVEL_AWAIT), ns)
    assert fake.builders, f"{name} made no queries"
    return ns


_PET = {"id": str(uuid4()), "name": "Whiskers", "species": "cat", "adopted": False}


async def test_readme_example(monkeypatch: pytest.MonkeyPatch) -> None:
    fake = AsyncFakeClient()
    # Call order: read, create, update.
    fake.queue(FakeResponse([]), FakeResponse([_PET]))
    fake.queue(FakeResponse([{**_PET, "adopted": True}]))
    ns = await _run_async(_code("README.md", "Example"), "readme", fake, monkeypatch)
    assert ns["pet"].adopted is True


async def test_quickstart(monkeypatch: pytest.MonkeyPatch) -> None:
    pet = {
        **_PET,
        "owner": {"id": str(uuid4()), "email": "o@example.com", "is_active": True},
    }
    renamed = {**pet, "name": "Mr. Whiskers"}
    fake = AsyncFakeClient()
    # Call order: two reads, then create and save, each a write plus an
    # embed refetch; the rest get [].
    fake.queue(FakeResponse([]), FakeResponse([]))
    fake.queue(FakeResponse([pet]), FakeResponse([pet]))
    fake.queue(FakeResponse([renamed]), FakeResponse([renamed]))

    async def process(_: object) -> None: ...

    code = _code("docs/quickstart.md", "Define models and query")
    ns = await _run_async(code, "quickstart", fake, monkeypatch, process=process)
    assert ns["p"].name == "Mr. Whiskers"


def test_quickstart_sync(monkeypatch: pytest.MonkeyPatch) -> None:
    fake = SyncFakeClient()
    monkeypatch.setattr(supabase, "create_client", lambda *_: fake)
    ns = _module("sync", monkeypatch, process=lambda _: None)
    exec(_code("docs/quickstart.md", "Sync code"), ns)
    assert ns["cats"] == []
    assert fake.builders, "sync example made no queries"


def test_quickstart_fastapi_compiles() -> None:
    # ponytail: syntax only; running it needs fastapi + httpx as dev deps.
    compile(_code("docs/quickstart.md", "FastAPI"), "fastapi", "exec")
