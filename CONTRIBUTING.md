# Contributing

```bash
git clone https://github.com/viperadnan-git/supabase-orm
cd supabase-orm
uv sync --all-groups
uv run pytest                # mock suite (always runs)
```

## Architecture

- `src/supabase_orm/_async/` is the canonical implementation.
- `src/supabase_orm/_sync/` is **generated** by `scripts/gen_sync.py` (`unasync`-based token rewrite + prose regex + skip-block directive).
- Tests mirror the same layout: `tests/_async/` is the source, `tests/_sync/` is generated.
- A pre-commit hook (`nizm`) auto-regenerates and stages the sync mirror whenever `_async/**/*.py` changes. CI also runs `python scripts/gen_sync.py --check` to fail on drift.

### Skip-block directive

Wrap async-only test code (e.g. concurrency tests using `asyncio.gather`) so the sync mirror omits it:

```python
# gen_sync: skip-block
async def test_async_only():
    ...
# gen_sync: end-skip
```

## Running tests

```bash
uv run pytest                      # mock only (default)
uv run pytest -m integration       # live Supabase
```

Integration tests need a Supabase project with the test schema. See [`tests/integration/README.md`](https://github.com/viperadnan-git/supabase-orm/blob/main/tests/integration/README.md).

## Building docs locally

```bash
uv sync --group docs
uv run zensical serve   # http://localhost:8000
```
