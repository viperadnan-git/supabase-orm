---
description: "Manage the Supabase client in supabase-orm: lifespan for FastAPI, init and shutdown, set_client, get_client and use_client, async or sync."
search:
  boost: 2
---

# Client lifecycle

Pick the entry point that matches your runtime. All four manage the same `ContextVar` — the difference is who owns the client and when it's closed.

=== "async / FastAPI"

    ```python
    from supabase_orm import lifespan

    async with lifespan(SUPABASE_URL, SUPABASE_KEY):
        # the orm sees the client for the duration of this block
        rows = await Pet.query.all()
    ```

=== "async / manual"

    ```python
    from supabase import acreate_client
    from supabase_orm import init, shutdown

    init(await acreate_client(SUPABASE_URL, SUPABASE_KEY))
    try:
        rows = await Pet.query.all()
    finally:
        await shutdown()
    ```

=== "sync (scripts, Celery, cron)"

    ```python
    from supabase import create_client
    from supabase_orm.sync import init, shutdown

    init(create_client(SUPABASE_URL, SUPABASE_KEY))
    try:
        rows = Pet.query.all()
    finally:
        shutdown()
    ```

## Per-request clients for row-level security

Bind a client authenticated as the caller for one request with `use_client()`. Build request clients on one shared HTTP pool, so each request doesn't open, and leave open, a pool of its own:

```python
import httpx
from supabase import AsyncClientOptions, acreate_client
from supabase_orm import use_client

http = httpx.AsyncClient()  # close it in your app's lifespan


@app.middleware("http")
async def per_request_client(request, call_next):
    if auth := request.headers.get("authorization"):
        client = await acreate_client(
            SUPABASE_URL, SUPABASE_ANON_KEY, AsyncClientOptions(httpx_client=http)
        )
        client.postgrest.auth(auth.removeprefix("Bearer "))
        async with use_client(client):
            return await call_next(request)
    return await call_next(request)
```

The token is set on each request client, not on the shared pool, so concurrent requests never see each other's token. Don't call `shutdown()` on request clients: it closes the shared pool.

---

::: supabase_orm.lifespan

::: supabase_orm.init

::: supabase_orm.shutdown

::: supabase_orm.set_client

::: supabase_orm.get_client

::: supabase_orm.use_client
