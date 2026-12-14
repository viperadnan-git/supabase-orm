---
description: "Install supabase-orm, define Pydantic models for your Supabase tables, and run your first queries and writes, async or sync, including FastAPI."
search:
  boost: 3
---

# Quick start

From install to your first query. Every example uses the same two tables: `owners` and `pets`.

## Install

```bash
uv add supabase-orm
# or
pip install supabase-orm
```

Requires Python 3.11+, `supabase-py 2.34.1+`, `pydantic 2.13+`.

## Define models and query

Each model maps to one table. Open the client once with `lifespan`, then query, write and stream through the model.

```python
from uuid import UUID
from typing import Annotated
from supabase_orm import SupabaseModel, Relation, lifespan


class Owner(SupabaseModel, table="owners"):
    id: UUID
    email: str
    is_active: bool


class Pet(SupabaseModel, table="pets"):
    id: UUID
    name: str
    species: str
    adopted: bool
    owner: Annotated[Owner, Relation(join="inner")]


async with lifespan(SUPABASE_URL, SUPABASE_KEY):
    # Chain-style query (sequential AND)
    cats = await Pet.query.eq("species", "cat").order_by("name").limit(10).all()

    # Typed predicates (OR / NOT / boolean composition)
    rescues = await Pet.query.or_(
        Pet.f.species == "cat",
        (Pet.f.species == "dog") & (Pet.f.adopted == False),
    ).all()

    # Writes
    p = await Pet.create(name="Whiskers", species="cat", adopted=False)
    p.name = "Mr. Whiskers"
    await p.save()

    # Stream every matching row, any table size
    async for pet in Pet.query.eq("adopted", False).iter():
        await process(pet)

    # Bulk update / delete (guards block unfiltered ops)
    await Pet.query.eq("adopted", False).update(adopted=True)
```

## FastAPI

Open the client in the app's lifespan and every request handler can query through the models. Each `SupabaseModel` is a Pydantic model, so it works as a response type as is:

```python
from contextlib import asynccontextmanager

from fastapi import FastAPI
from supabase_orm import lifespan


@asynccontextmanager
async def app_lifespan(app: FastAPI):
    async with lifespan(SUPABASE_URL, SUPABASE_KEY):
        yield


app = FastAPI(lifespan=app_lifespan)


@app.get("/pets/{species}")
async def list_pets(species: str) -> list[Pet]:
    return await Pet.query.eq("species", species).all()
```

For row-level security, bind a per-request client with `use_client()`; see [Client lifecycle](api/client.md).

## Sync code

Same model classes, same chain syntax, same predicates. Switch the import and drop `await` / `async`:

```python
from uuid import UUID
from supabase import create_client
from supabase_orm.sync import SupabaseModel, init, shutdown

class Pet(SupabaseModel, table="pets"):
    id: UUID
    name: str
    species: str

init(create_client(SUPABASE_URL, SUPABASE_KEY))

cats = Pet.query.eq("species", "cat").limit(10).all()
for p in Pet.query.eq("species", "cat").iter():
    process(p)

shutdown()  # optional — process exit drains pools anyway
```

The sync tree is generated from the async source — no second implementation to keep in sync.

## Next

- [Model](api/model.md): every read and write method on `SupabaseModel`.
- [QueryBuilder](api/query.md): filters, ordering, pagination and streaming.
- [Relations & embeds](api/relations.md): how `Relation` builds joins.
- [Client lifecycle](api/client.md): FastAPI lifespan, per-request clients and RLS.
