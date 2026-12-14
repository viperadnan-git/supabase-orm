"""SupabaseModel behavior — subclass setup, get/find/create/save/update/delete."""

from __future__ import annotations

from typing import Annotated, Any
from uuid import UUID, uuid4

import pytest

from supabase_orm._async import (
    Relation,
    SupabaseModel,
    SupabaseORMDoesNotExist,
    SupabaseORMUsageError,
)

from .conftest import FakeResponse

# ─── Models used across tests ────────────────────────────────────────────


class User(SupabaseModel, table="users_base"):
    id: UUID
    email: str


class Pet(SupabaseModel, table="pets_base"):
    id: UUID
    name: str
    species: str
    adopted: bool


class PetWithOwner(SupabaseModel, table="pets_owner_base"):
    id: UUID
    name: str
    owner: Annotated[User, Relation(join="inner")]


# ─── Subclass setup ──────────────────────────────────────────────────────


def test_table_metadata_populated():
    assert Pet.__table__ == "pets_base"
    assert Pet.__pk__ == "id"
    assert Pet.__select__ == "id,name,species,adopted"
    assert Pet.__list_adapter__ is not None


def test_custom_pk():
    class Thing(SupabaseModel, table="things", pk="slug"):
        slug: str
        name: str

    assert Thing.__pk__ == "slug"


def test_query_without_table_raises():
    class Abstract(SupabaseModel):
        x: int = 0

    with pytest.raises(SupabaseORMUsageError, match="no __table__"):
        Abstract.query  # noqa: B018  (descriptor call)


def test_validate_column_known():
    Pet._validate_column("name")
    Pet._validate_column("species.id")  # relation.column form is allowed


def test_validate_column_unknown():
    with pytest.raises(AttributeError, match="no column"):
        Pet._validate_column("nope")


# ─── get / find ──────────────────────────────────────────────────────────


async def test_get_returns_validated_row(fake_client):
    pid = uuid4()
    fake_client.queue(
        FakeResponse(
            data=[
                {
                    "id": str(pid),
                    "name": "Whiskers",
                    "species": "cat",
                    "adopted": False,
                }
            ]
        )
    )
    p = await Pet.get(pid)
    assert isinstance(p, Pet)
    assert p.id == pid
    assert p.name == "Whiskers"


async def test_get_missing_raises(fake_client):
    fake_client.queue(FakeResponse(data=[]))
    with pytest.raises(SupabaseORMDoesNotExist):
        await Pet.get(uuid4())


async def test_find_returns_none_on_miss(fake_client):
    fake_client.queue(FakeResponse(data=[]))
    assert await Pet.find(uuid4()) is None


async def test_find_returns_row_on_hit(fake_client):
    pid = uuid4()
    fake_client.queue(
        FakeResponse(
            data=[
                {
                    "id": str(pid),
                    "name": "x",
                    "species": "cat",
                    "adopted": True,
                }
            ]
        )
    )
    p = await Pet.find(pid)
    assert p is not None and p.id == pid


# ─── create / bulk_create ────────────────────────────────────────────────


async def test_create_flat_uses_insert_response_directly(fake_client):
    pid = uuid4()
    fake_client.queue(
        FakeResponse(
            data=[
                {
                    "id": str(pid),
                    "name": "Whiskers",
                    "species": "cat",
                    "adopted": False,
                }
            ]
        )
    )
    p = await Pet.create(id=pid, name="Whiskers", species="cat", adopted=False)
    assert isinstance(p, Pet) and p.id == pid

    # Insert payload should have UUID stringified.
    builder = fake_client.builders[0]
    insert_call = next(c for c in builder.calls if c[0] == "insert")
    payload = insert_call[1][0]
    assert payload["id"] == str(pid)
    assert payload["name"] == "Whiskers"


async def test_create_returns_no_rows_raises(fake_client):
    fake_client.queue(FakeResponse(data=[]))
    with pytest.raises(ValueError, match="returned no rows"):
        await Pet.create(id=uuid4(), name="x", species="cat", adopted=False)


async def test_create_with_relations_does_followup_get(fake_client):
    pid = uuid4()
    uid = uuid4()
    # 1st response: insert returns the row (no embeds).
    # 2nd response: follow-up GET with embed.
    fake_client.queue(
        FakeResponse(data=[{"id": str(pid), "name": "P", "owner_id": str(uid)}]),
        FakeResponse(
            data=[
                {
                    "id": str(pid),
                    "name": "P",
                    "owner": {"id": str(uid), "email": "a@b.c"},
                }
            ]
        ),
    )
    p = await PetWithOwner.create(id=pid, name="P", owner_id=uid)
    assert p.owner.email == "a@b.c"
    # Two round-trips for relation models.
    assert len(fake_client.builders) == 2


async def test_bulk_create_empty_list_is_noop(fake_client):
    out = await Pet.bulk_create([])
    assert out == []
    assert fake_client.builders == []


async def test_bulk_create_flat_returns_validated_list(fake_client):
    a, b = uuid4(), uuid4()
    fake_client.queue(
        FakeResponse(
            data=[
                {"id": str(a), "name": "A", "species": "cat", "adopted": False},
                {"id": str(b), "name": "B", "species": "dog", "adopted": True},
            ]
        )
    )
    rows = await Pet.bulk_create(
        [
            {"id": a, "name": "A", "species": "cat", "adopted": False},
            {"id": b, "name": "B", "species": "dog", "adopted": True},
        ]
    )
    assert [r.name for r in rows] == ["A", "B"]
    # Payload list should be wire-serialized.
    insert_call = next(c for c in fake_client.builders[0].calls if c[0] == "insert")
    assert insert_call[1][0][0]["id"] == str(a)


async def test_bulk_create_empty_response(fake_client):
    fake_client.queue(FakeResponse(data=[]))
    out = await Pet.bulk_create(
        [{"id": uuid4(), "name": "n", "species": "c", "adopted": True}]
    )
    assert out == []


# ─── save / update / delete / refresh ───────────────────────────────────


async def test_save_persists_dirty_fields_only(fake_client):
    pid = uuid4()
    p = Pet(id=pid, name="A", species="cat", adopted=False)
    # Field-set is cleared after construction once we touch one attribute.
    object.__setattr__(p, "__pydantic_fields_set__", set())
    p.name = "B"

    fake_client.queue(
        FakeResponse(
            data=[{"id": str(pid), "name": "B", "species": "cat", "adopted": False}]
        )
    )
    await p.save()
    # The update payload should ONLY contain ``name``.
    update_call = next(c for c in fake_client.builders[0].calls if c[0] == "update")
    payload = update_call[1][0]
    assert payload == {"name": "B"}


async def test_save_with_no_dirty_returns_self_without_request(fake_client):
    pid = uuid4()
    p = Pet(id=pid, name="A", species="cat", adopted=False)
    object.__setattr__(p, "__pydantic_fields_set__", set())
    out = await p.save()
    assert out is p
    assert fake_client.builders == []


async def test_save_missing_row_raises(fake_client):
    pid = uuid4()
    p = Pet(id=pid, name="A", species="cat", adopted=False)
    p.name = "B"
    fake_client.queue(FakeResponse(data=[]))
    with pytest.raises(SupabaseORMDoesNotExist):
        await p.save()


async def test_instance_update_assigns_and_saves(fake_client):
    pid = uuid4()
    p = Pet(id=pid, name="A", species="cat", adopted=False)
    fake_client.queue(
        FakeResponse(
            data=[{"id": str(pid), "name": "Z", "species": "cat", "adopted": True}]
        )
    )
    await p.update(name="Z", adopted=True)
    assert p.name == "Z"
    assert p.adopted is True


async def test_instance_update_rejects_no_kwargs(fake_client):
    p = Pet(id=uuid4(), name="A", species="cat", adopted=False)
    with pytest.raises(SupabaseORMUsageError, match="at least one"):
        await p.update()


async def test_instance_update_rejects_pk_change(fake_client):
    p = Pet(id=uuid4(), name="A", species="cat", adopted=False)
    with pytest.raises(SupabaseORMUsageError, match="primary key"):
        await p.update(id=uuid4())


async def test_instance_update_rejects_relation_field(fake_client):
    p = PetWithOwner(
        id=uuid4(),
        name="x",
        owner=User(id=uuid4(), email="a@b.c"),
    )
    with pytest.raises(SupabaseORMUsageError, match="relation"):
        await p.update(owner=User(id=uuid4(), email="z@b.c"))


async def test_delete_runs_eq_pk(fake_client):
    pid = uuid4()
    p = Pet(id=pid, name="A", species="cat", adopted=False)
    fake_client.queue(FakeResponse(data=[]))
    await p.delete()
    calls = fake_client.builders[0].calls
    assert ("delete", (), {"returning": "minimal"}) in calls
    eq_call = next(c for c in calls if c[0] == "eq")
    assert eq_call[1] == ("id", str(pid))


async def test_refresh_replaces_state(fake_client):
    pid = uuid4()
    p = Pet(id=pid, name="A", species="cat", adopted=False)
    fake_client.queue(
        FakeResponse(
            data=[{"id": str(pid), "name": "Z", "species": "dog", "adopted": True}]
        )
    )
    await p.refresh()
    assert p.name == "Z"
    assert p.species == "dog"
    assert p.adopted is True


# ─── Custom query_class hook ─────────────────────────────────────────────


def test_default_query_class_is_querybuilder():
    from supabase_orm._async import QueryBuilder

    class M(SupabaseModel, table="qc_default"):
        id: int

    assert M.__query_class__ is QueryBuilder


async def test_per_model_query_class_kwarg(fake_client):
    from supabase_orm._async import QueryBuilder

    from .conftest import FakeResponse

    class PaginatedQB(QueryBuilder):
        async def paginate(self, *, page: int, per_page: int):
            return await self.range(page * per_page, (page + 1) * per_page - 1).all()

    class M(SupabaseModel, table="qc_inline", query_class=PaginatedQB):
        id: int

    assert M.__query_class__ is PaginatedQB
    assert isinstance(M.query, PaginatedQB)

    fake_client.queue(FakeResponse(data=[{"id": 1}]))
    rows = await M.query.eq("id", 1).paginate(page=0, per_page=10)
    assert rows[0].id == 1


def test_query_class_inherited_via_base_class():
    """The MRO-inheritance pattern: define a base model with __query_class__
    set, every subclass picks it up without specifying ``query_class=``."""
    from supabase_orm._async import QueryBuilder

    class _AppQB(QueryBuilder):
        marker = "app-qb"

    class _AppModel(SupabaseModel):
        __query_class__ = _AppQB

    class A(_AppModel, table="qc_inh_a"):
        id: int

    class B(_AppModel, table="qc_inh_b"):
        id: int

    assert A.__query_class__ is _AppQB
    assert B.__query_class__ is _AppQB
    assert isinstance(A.query, _AppQB)
    assert A.query.marker == "app-qb"


def test_per_model_kwarg_overrides_inherited():
    """An inline ``query_class=`` on a child overrides the base's choice."""
    from supabase_orm._async import QueryBuilder

    class BaseQB(QueryBuilder):
        marker = "base"

    class OverrideQB(QueryBuilder):
        marker = "override"

    class _Base(SupabaseModel):
        __query_class__ = BaseQB

    class A(_Base, table="qc_ovr_a"):
        id: int

    class B(_Base, table="qc_ovr_b", query_class=OverrideQB):
        id: int

    assert A.__query_class__ is BaseQB
    assert B.__query_class__ is OverrideQB


# ─── upsert / bulk_upsert ─────────────────────────────────────────────────


async def test_upsert_flat_uses_upsert_response_directly(fake_client):
    pid = uuid4()
    fake_client.queue(
        FakeResponse(
            data=[
                {"id": str(pid), "name": "Whiskers", "species": "cat", "adopted": True}
            ]
        )
    )
    p = await Pet.upsert(
        id=pid,
        name="Whiskers",
        species="cat",
        adopted=True,
        on_conflict="id",
    )
    assert isinstance(p, Pet) and p.adopted is True

    builder = fake_client.builders[0]
    upsert_call = next(c for c in builder.calls if c[0] == "upsert")
    payload, kwargs = upsert_call[1][0], upsert_call[2]
    assert payload["id"] == str(pid)
    assert kwargs["on_conflict"] == "id"
    assert kwargs["ignore_duplicates"] is False


async def test_upsert_ignore_duplicates_passes_through(fake_client):
    fake_client.queue(
        FakeResponse(
            data=[{"id": str(uuid4()), "name": "a", "species": "cat", "adopted": False}]
        )
    )
    await Pet.upsert(name="a", species="cat", adopted=False, ignore_duplicates=True)
    builder = fake_client.builders[0]
    upsert_call = next(c for c in builder.calls if c[0] == "upsert")
    assert upsert_call[2]["ignore_duplicates"] is True


async def test_upsert_returns_no_rows_raises(fake_client):
    fake_client.queue(FakeResponse(data=[]))
    with pytest.raises(ValueError, match="returned no rows"):
        await Pet.upsert(name="x", species="cat", adopted=False)


async def test_upsert_ignore_duplicates_no_data_returns_none(fake_client):
    fake_client.queue(FakeResponse(data=[]))
    result = await Pet.upsert(
        name="x", species="cat", adopted=False, ignore_duplicates=True
    )
    assert result is None


async def test_upsert_ignore_duplicates_with_data_returns_row(fake_client):
    pid = uuid4()
    fake_client.queue(
        FakeResponse(
            data=[{"id": str(pid), "name": "x", "species": "cat", "adopted": False}]
        )
    )
    result = await Pet.upsert(
        name="x", species="cat", adopted=False, ignore_duplicates=True
    )
    assert result is not None
    assert result.id == pid


async def test_bulk_upsert_validates_each_row(fake_client):
    rows: list[dict[str, Any]] = [
        {"id": str(uuid4()), "name": "A", "species": "cat", "adopted": False},
        {"id": str(uuid4()), "name": "B", "species": "dog", "adopted": True},
    ]
    fake_client.queue(FakeResponse(data=rows))
    out = await Pet.bulk_upsert(
        [
            {
                "id": UUID(r["id"]),
                "name": r["name"],
                "species": r["species"],
                "adopted": r["adopted"],
            }
            for r in rows
        ],
        on_conflict="id",
    )
    assert [p.name for p in out] == ["A", "B"]


async def test_bulk_upsert_empty_list_no_call(fake_client):
    assert await Pet.bulk_upsert([]) == []
    assert fake_client.builders == []


# ─── get_or_create / update_or_create ─────────────────────────────────────


async def test_get_or_create_returns_existing_when_found(fake_client):
    pid = uuid4()
    fake_client.queue(
        FakeResponse(
            data=[
                {"id": str(pid), "name": "Whiskers", "species": "cat", "adopted": False}
            ]
        )
    )
    p, created = await Pet.get_or_create(species="cat", defaults={"name": "X"})
    assert created is False and p.name == "Whiskers"
    # Only one round-trip — the lookup.
    assert len(fake_client.builders) == 1
    assert any(c[0] == "select" for c in fake_client.builders[0].calls)


async def test_get_or_create_creates_when_missing(fake_client):
    pid = uuid4()
    # 1st: lookup returns empty. 2nd: insert returns the new row.
    fake_client.queue(
        FakeResponse(data=[]),
        FakeResponse(
            data=[
                {"id": str(pid), "name": "Whiskers", "species": "cat", "adopted": False}
            ]
        ),
    )
    p, created = await Pet.get_or_create(
        species="cat",
        defaults={"id": pid, "name": "Whiskers", "adopted": False},
    )
    assert created is True and p.id == pid
    # Two round-trips — lookup + insert.
    assert len(fake_client.builders) == 2
    insert_call = next(c for c in fake_client.builders[1].calls if c[0] == "insert")
    payload = insert_call[1][0]
    assert payload["species"] == "cat" and payload["name"] == "Whiskers"


async def test_update_or_create_updates_when_found(fake_client):
    pid = uuid4()
    # 1st: lookup. 2nd: UPDATE round-trip from instance.update().
    fake_client.queue(
        FakeResponse(
            data=[
                {"id": str(pid), "name": "Whiskers", "species": "cat", "adopted": False}
            ]
        ),
        FakeResponse(
            data=[{"id": str(pid), "name": "Mr.W", "species": "cat", "adopted": True}]
        ),
    )
    p, created = await Pet.update_or_create(
        species="cat",
        defaults={"name": "Mr.W", "adopted": True},
    )
    assert created is False and p.name == "Mr.W" and p.adopted is True


async def test_update_or_create_creates_when_missing(fake_client):
    pid = uuid4()
    fake_client.queue(
        FakeResponse(data=[]),
        FakeResponse(
            data=[
                {"id": str(pid), "name": "Whiskers", "species": "cat", "adopted": False}
            ]
        ),
    )
    p, created = await Pet.update_or_create(
        species="cat",
        defaults={"id": pid, "name": "Whiskers", "adopted": False},
    )
    assert created is True and p.id == pid


async def test_upsert_accepts_typed_column(fake_client):
    pid = uuid4()
    fake_client.queue(
        FakeResponse(
            data=[{"id": str(pid), "name": "x", "species": "cat", "adopted": False}]
        )
    )
    await Pet.upsert(
        id=pid, name="x", species="cat", adopted=False, on_conflict=Pet.f.id
    )
    upsert_call = next(c for c in fake_client.builders[0].calls if c[0] == "upsert")
    assert upsert_call[2]["on_conflict"] == "id"


async def test_upsert_accepts_list_of_columns_for_composite(fake_client):
    pid = uuid4()
    fake_client.queue(
        FakeResponse(
            data=[{"id": str(pid), "name": "x", "species": "cat", "adopted": False}]
        )
    )
    await Pet.upsert(
        id=pid,
        name="x",
        species="cat",
        adopted=False,
        on_conflict=[Pet.f.name, Pet.f.species],
    )
    upsert_call = next(c for c in fake_client.builders[0].calls if c[0] == "upsert")
    assert upsert_call[2]["on_conflict"] == "name,species"


async def test_upsert_typo_in_column_raises_at_call_site():
    """Pet.f.<typo> raises before any wire call — the type-safety win."""
    with pytest.raises(AttributeError, match="no column 'speceis'"):
        _ = Pet.f.speceis  # noqa: F841


async def test_bulk_upsert_accepts_column_list_for_composite(fake_client):
    fake_client.queue(
        FakeResponse(
            data=[
                {"id": str(uuid4()), "name": "A", "species": "cat", "adopted": False},
            ]
        )
    )
    await Pet.bulk_upsert(
        [{"name": "A", "species": "cat", "adopted": False}],
        on_conflict=[Pet.f.name, Pet.f.species],
    )
    upsert_call = next(c for c in fake_client.builders[0].calls if c[0] == "upsert")
    assert upsert_call[2]["on_conflict"] == "name,species"


# ─── returning= mode (create / bulk_create / upsert / bulk_upsert) ───────


async def test_create_default_passes_representation(fake_client):
    pid = uuid4()
    fake_client.queue(
        FakeResponse(
            data=[{"id": str(pid), "name": "x", "species": "cat", "adopted": False}]
        )
    )
    obj = await Pet.create(name="x", species="cat", adopted=False)
    assert obj is not None
    ins = next(c for c in fake_client.builders[-1].calls if c[0] == "insert")
    assert ins[2] == {"returning": "representation"}


async def test_create_minimal_returns_none_and_sets_kwarg(fake_client):
    fake_client.queue(FakeResponse(data=None))
    result = await Pet.create(
        name="x", species="cat", adopted=False, returning="minimal"
    )
    assert result is None
    ins = next(c for c in fake_client.builders[-1].calls if c[0] == "insert")
    assert ins[2] == {"returning": "minimal"}


async def test_bulk_create_minimal_returns_none(fake_client):
    fake_client.queue(FakeResponse(data=None))
    result = await Pet.bulk_create(
        [{"name": "a", "species": "cat", "adopted": False}], returning="minimal"
    )
    assert result is None
    ins = next(c for c in fake_client.builders[-1].calls if c[0] == "insert")
    assert ins[2] == {"returning": "minimal", "default_to_null": False}


async def test_bulk_create_empty_minimal_returns_none(fake_client):
    assert await Pet.bulk_create([], returning="minimal") is None
    assert fake_client.builders == []


async def test_bulk_create_empty_default_returns_empty_list(fake_client):
    assert await Pet.bulk_create([]) == []
    assert fake_client.builders == []


async def test_upsert_minimal_returns_none(fake_client):
    fake_client.queue(FakeResponse(data=None))
    result = await Pet.upsert(
        name="x", species="cat", adopted=False, returning="minimal"
    )
    assert result is None
    up = next(c for c in fake_client.builders[-1].calls if c[0] == "upsert")
    assert up[2]["returning"] == "minimal"


async def test_bulk_upsert_minimal_returns_none(fake_client):
    fake_client.queue(FakeResponse(data=None))
    result = await Pet.bulk_upsert(
        [{"name": "a", "species": "cat", "adopted": False}], returning="minimal"
    )
    assert result is None


async def test_instance_delete_silently_uses_minimal(fake_client):
    pid = uuid4()
    fake_client.queue(
        FakeResponse(
            data=[{"id": str(pid), "name": "x", "species": "cat", "adopted": False}]
        )
    )
    pet = await Pet.create(name="x", species="cat", adopted=False)
    fake_client.queue(FakeResponse(data=None))
    await pet.delete()
    d = next(c for c in fake_client.builders[-1].calls if c[0] == "delete")
    assert d[2] == {"returning": "minimal"}


async def test_invalid_returning_raises():
    with pytest.raises(SupabaseORMUsageError, match="returning must be"):
        await Pet.create(name="x", species="cat", adopted=False, returning="bogus")  # ty: ignore[no-matching-overload]


class PetWithOwnerLeft(SupabaseModel, table="pets_owner_left_base"):
    id: UUID
    name: str
    owner: Annotated[User | None, Relation()] = None


def test_write_select_skips_inner_and_filtered_relations():
    class Filtered(SupabaseModel, table="pets_filtered_base"):
        id: UUID
        owner: Annotated[User | None, Relation(filter={"email": "x"})] = None

    assert Pet.__write_select__ == Pet.__select__
    assert PetWithOwnerLeft.__write_select__ == PetWithOwnerLeft.__select__
    assert PetWithOwner.__write_select__ is None
    assert Filtered.__write_select__ is None


async def test_create_with_left_relation_embeds_in_one_round_trip(fake_client):
    pid, uid = uuid4(), uuid4()
    fake_client.queue(
        FakeResponse(
            data=[
                {
                    "id": str(pid),
                    "name": "P",
                    "owner": {"id": str(uid), "email": "a@b.c"},
                }
            ]
        )
    )
    p = await PetWithOwnerLeft.create(id=pid, name="P", owner_id=uid)
    assert p.owner is not None
    assert p.owner.email == "a@b.c"
    assert len(fake_client.builders) == 1
    calls = [c[:2] for c in fake_client.builders[0].calls]
    assert ("select", (PetWithOwnerLeft.__select__,)) in calls


async def test_create_minimal_does_not_select(fake_client):
    await Pet.create(
        returning="minimal", id=uuid4(), name="x", species="c", adopted=False
    )
    assert all(c[0] != "select" for c in fake_client.builders[0].calls)


# ─── bulk writes: mixed keys, relation refetch ───────────────────────────


@pytest.mark.parametrize("method", ["bulk_create", "bulk_upsert"])
async def test_bulk_write_missing_keys_use_column_defaults(fake_client, method):
    """Rows with different keys: missing columns take the DB default, not NULL."""
    await getattr(Pet, method)(
        [{"id": uuid4(), "name": "A"}, {"id": uuid4(), "name": "B", "adopted": True}],
        returning="minimal",
    )
    write = fake_client.builders[0].calls[0]
    assert write[2].get("default_to_null") is False


def _owned(pid: UUID, name: str) -> dict[str, Any]:
    return {"id": str(pid), "name": name, "owner": {"id": str(uuid4()), "email": "o@x"}}


async def test_bulk_create_refetch_keeps_input_order(fake_client):
    a, b = uuid4(), uuid4()
    fake_client.queue(
        FakeResponse(data=[{"id": str(a)}, {"id": str(b)}]),  # insert
        FakeResponse(data=[_owned(b, "B"), _owned(a, "A")]),  # refetch, any order
    )
    rows = await PetWithOwner.bulk_create(
        [{"id": a, "name": "A"}, {"id": b, "name": "B"}]
    )
    assert [r.name for r in rows] == ["A", "B"]


async def test_bulk_create_refetch_is_chunked(fake_client):
    ids = [uuid4() for _ in range(450)]
    fake_client.queue(FakeResponse(data=[{"id": str(i)} for i in ids]))
    for start in range(0, 450, 200):
        chunk = ids[start : start + 200]
        fake_client.queue(FakeResponse(data=[_owned(i, str(i)) for i in chunk]))
    rows = await PetWithOwner.bulk_create([{"id": i, "name": str(i)} for i in ids])
    assert [r.id for r in rows] == ids
    refetches = [c for b in fake_client.builders[1:] for c in b.calls if c[0] == "in_"]
    assert [len(c[1][1]) for c in refetches] == [200, 200, 50]


# ─── save() after loading ────────────────────────────────────────────────


async def test_save_after_get_sends_only_changed_fields(fake_client):
    row = {"id": str(uuid4()), "name": "A", "species": "cat", "adopted": False}
    fake_client.queue(FakeResponse(data=[row]))
    pet = await Pet.get(row["id"])
    pet.name = "B"
    fake_client.queue(FakeResponse(data=[{**row, "name": "B"}]))
    await pet.save()
    update = next(c for c in fake_client.builders[-1].calls if c[0] == "update")
    assert update[1][0] == {"name": "B"}


def test_constructed_instance_keeps_its_fields_dirty():
    pet = Pet(id=uuid4(), name="A", species="cat", adopted=False)
    assert pet.model_fields_set == {"id", "name", "species", "adopted"}


# ─── query.update()/delete() on relations a write can't embed ────────────


class PetActiveOwner(SupabaseModel, table="pets_active_owner_base"):
    id: UUID
    name: str
    owner: Annotated[User | None, Relation(filter={"email": "x"})] = None


def _calls(builder) -> list[str]:
    return [c[0] for c in builder.calls]


async def test_query_update_on_inner_relation_refetches_with_embeds(fake_client):
    a = uuid4()
    fake_client.queue(
        FakeResponse(data=[_owned(a, "A")]),  # matching rows
        FakeResponse(data=None),  # update by pk
        FakeResponse(data=[_owned(a, "Z")]),  # refetch with embeds
    )
    rows = await PetWithOwner.query.eq("name", "A").update(name="Z")
    assert [r.name for r in rows] == ["Z"]
    assert rows[0].owner.email == "o@x"
    write = fake_client.builders[1]
    assert _calls(write)[:2] == ["update", "in_"]


async def test_query_delete_on_inner_relation_returns_rows_read_before(fake_client):
    a = uuid4()
    fake_client.queue(FakeResponse(data=[_owned(a, "A")]), FakeResponse(data=None))
    rows = await PetWithOwner.query.eq("name", "A").delete()
    assert [r.name for r in rows] == ["A"]
    assert _calls(fake_client.builders[1])[:2] == ["delete", "in_"]


async def test_query_write_on_filtered_relation_keeps_filter_off_the_write(fake_client):
    """The relation filter narrows the read; the write is by primary key only."""
    a = uuid4()
    fake_client.queue(FakeResponse(data=[_owned(a, "A")]), FakeResponse(data=None))
    await PetActiveOwner.query.eq("name", "A").delete(returning="minimal")
    read, write = fake_client.builders
    assert ("eq", ("owner.email", "x"), {}) in read.calls
    assert "eq" not in _calls(write)


async def test_query_write_with_no_matching_rows_skips_the_write(fake_client):
    fake_client.queue(FakeResponse(data=[]))
    assert await PetWithOwner.query.eq("name", "none").update(name="Z") == []
    assert len(fake_client.builders) == 1
