<div align="center">

<img src="https://raw.githubusercontent.com/viperadnan-git/supabase-orm/main/docs/assets/favicon.svg" width="64" height="64" alt="">

# supabase-orm

Your Pydantic model is the table. A typed, async-first ORM for Supabase, with a generated sync mirror.

[![PyPI](https://img.shields.io/pypi/v/supabase-orm)](https://pypi.org/project/supabase-orm/)
[![Python](https://img.shields.io/pypi/pyversions/supabase-orm)](https://pypi.org/project/supabase-orm/)
[![CI](https://github.com/viperadnan-git/supabase-orm/actions/workflows/ci.yml/badge.svg)](https://github.com/viperadnan-git/supabase-orm/actions/workflows/ci.yml)
[![Docs](https://readthedocs.org/projects/supabase-orm/badge/?version=stable)](https://supabase-orm.readthedocs.io/)
[![License](https://img.shields.io/pypi/l/supabase-orm)](https://github.com/viperadnan-git/supabase-orm/blob/main/LICENSE)

**[Documentation](https://supabase-orm.readthedocs.io/)** · [Quick start](https://supabase-orm.readthedocs.io/page/quickstart/) · [API reference](https://supabase-orm.readthedocs.io/page/api/model/)

</div>

## Install

```bash
pip install supabase-orm   # or: uv add supabase-orm
```

Requires Python 3.11+.

## Example

```python
from uuid import UUID

from supabase_orm import SupabaseModel, lifespan


class Pet(SupabaseModel, table="pets"):
    id: UUID
    name: str
    species: str
    adopted: bool


async with lifespan(SUPABASE_URL, SUPABASE_KEY):
    cats = await Pet.query.eq("species", "cat").order_by("name").all()

    pet = await Pet.create(name="Whiskers", species="cat", adopted=False)
    await pet.update(adopted=True)
```

For sync code, import from `supabase_orm.sync` and drop `await`. The [quick start](https://supabase-orm.readthedocs.io/page/quickstart/) covers relations, FastAPI and streaming.

## Highlights

- **Typed queries.** `Pet.query.eq(...)` autocompletes, and an unknown column raises before the request is sent.
- **Composable filters.** `(Pet.f.species == "dog") & (Pet.f.adopted == False)`, combined with `|`, `&` and `~`.
- **Relations.** `Annotated[Owner, Relation()]` builds the embed and join for you, in reads and writes.
- **Streaming.** `Pet.query.iter()` pages through any table size with keyset pagination.
- **Typed RPC.** Call Postgres functions and get validated rows or scalars back.
- **Row-level security.** Bind a per-request client with `use_client()`, isolated between concurrent requests.
- **Safe bulk writes.** Unfiltered `update()` and `delete()` raise unless you opt in.

## Contributing

```bash
uv sync --all-groups
uv run pytest
```

See [CONTRIBUTING.md](https://github.com/viperadnan-git/supabase-orm/blob/main/CONTRIBUTING.md) for the sync-mirror setup, integration tests and docs builds.

## License

[Apache 2.0](https://github.com/viperadnan-git/supabase-orm/blob/main/LICENSE)
