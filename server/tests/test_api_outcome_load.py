"""The outcome log under load: list pages parsed outside the store's lock, exports streamed one
at a time, imports one at a time and parsed record by record in chunks, the database size cap
and incremental vacuum, the outcome counter, writes after a deletion, and the per-account
limits on writes, reads and exports."""

from __future__ import annotations

import json
import sqlite3
import threading
from contextlib import closing
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from api_helpers import (
    AUTH,
    NOW,
    account_id,
    bare_account,
    make_account,
    running_app,
    services,
    use_session,
)
from sprinter_api import outcomes as outcomes_module
from sprinter_api.limits import Limits, LimitSettings
from sprinter_api.outcomes import AccountGone, OutcomeStore, StorageFull
from sprinter_contracts.outcome import OutcomeExport, OutcomeRecord, StoredOutcome
from test_api_outcomes import DISPLAY, record


def stored(i: int, at: int = NOW) -> dict[str, Any]:
    return {"record": record(f"r{i:05d}", at=at - i), "display": DISPLAY if i % 2 else None}


def fill(client: TestClient, n: int) -> None:
    svc = services(client)
    items = [StoredOutcome.model_validate(stored(i)) for i in range(n)]
    for item in items:
        svc.outcomes.put(account_id(client), item)


def test_the_list_answers_pages_parsed_outside_the_lock(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with running_app(tmp_path) as (client, _):
        fill(client, 12)
        store = services(client).outcomes
        held: list[bool] = []
        real = OutcomeStore._row

        def watching(record: str, display: str | None) -> StoredOutcome | None:
            held.append(store._lock.locked())
            return real(record, display)

        monkeypatch.setattr(OutcomeStore, "_row", staticmethod(watching))
        page = client.get("/api/outcomes?limit=5", headers=AUTH).json()
        assert [o["record"]["id"] for o in page] == [f"r{i:05d}" for i in range(5)]
        assert held and not any(held)  # checked against the contract after the lock is free
        page = client.get("/api/outcomes?offset=10&limit=5", headers=AUTH).json()
        assert [o["record"]["id"] for o in page] == ["r00010", "r00011"]
        assert len(client.get("/api/outcomes", headers=AUTH).json()) == 12  # default page 500
        for bad in ("limit=0", "limit=501", "offset=-1", "limit=x"):
            assert client.get(f"/api/outcomes?{bad}", headers=AUTH).status_code == 422


def test_exports_stream_the_contract_one_at_a_time(tmp_path: Path) -> None:
    with running_app(tmp_path) as (client, _):
        fill(client, 1203)  # more than two pages
        r = client.get("/api/outcomes/export", headers=AUTH)
        assert r.status_code == 200
        export = OutcomeExport.model_validate_json(r.content)
        assert [x.id for x in export.records][:3] == ["r00000", "r00001", "r00002"]
        assert len(export.records) == 1203
        whole = OutcomeExport(
            exported_at=export.exported_at,
            app_version=export.app_version,
            records=services(client).outcomes.records(account_id(client)),
        )
        assert r.content == whole.model_dump_json().encode()  # byte for byte the contract
        account = client.get("/api/account/export", headers=AUTH)
        assert account.status_code == 200 and "attachment" in account.headers["content-disposition"]
        parsed = json.loads(account.content)
        assert len(parsed["outcomes"]) == 1203
        assert parsed["outcomes"][1]["display"] == DISPLAY
        # One export at a time on the server.
        slot = services(client).export_slot
        assert slot.acquire(blocking=False)
        try:
            for path in ("/api/outcomes/export", "/api/account/export"):
                r = client.get(path, headers=AUTH)
                assert (r.status_code, r.json()["code"]) == (503, "busy"), path
        finally:
            slot.release()
        assert client.get("/api/outcomes/export", headers=AUTH).status_code == 200


def test_reads_and_exports_are_limited_per_account(tmp_path: Path) -> None:
    limits = Limits.build(LimitSettings(reads_per_account_minute=3, exports_per_account_hour=2))
    with running_app(tmp_path, limits=limits) as (client, _):
        for _ in range(3):
            assert client.get("/api/outcomes", headers=AUTH).status_code == 200
        r = client.get("/api/status", headers=AUTH)  # status counts as a read too
        assert (r.status_code, r.json()["code"]) == (429, "rate-limited")
        for _ in range(2):
            assert client.get("/api/outcomes/export", headers=AUTH).status_code == 200
        assert client.get("/api/account/export", headers=AUTH).status_code == 429
        _, token = make_account(client, "other")
        other = TestClient(client.app, base_url=client.base_url)
        use_session(other, token)
        assert other.get("/api/outcomes", headers=AUTH).status_code == 200


def test_writes_are_limited_per_account(tmp_path: Path) -> None:
    limits = Limits.build(LimitSettings(writes_per_account_minute=3))
    with running_app(tmp_path, limits=limits) as (client, _):
        for i in range(3):
            assert client.post("/api/outcomes", json=stored(i), headers=AUTH).status_code == 201
        for method, path, body in (
            ("POST", "/api/outcomes", stored(9)),
            ("PATCH", "/api/outcomes/r00000", {"spare_s": 1}),
            ("DELETE", "/api/outcomes/r00000", None),
            ("PUT", "/api/calibration/settings", {"enabled": True, "learnFrom": None}),
        ):
            r = client.request(method, path, json=body, headers=AUTH)
            assert (r.status_code, r.json()["code"]) == (429, "rate-limited"), path


def import_body(n: int, **over: Any) -> bytes:
    file = {
        "exported_at": NOW,
        "app_version": "test",
        "records": [record(f"i{i}") for i in range(n)],
    }
    file.update(over)
    return json.dumps(file).encode()


def test_one_import_at_a_time_parsed_record_by_record_in_chunks(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with running_app(tmp_path) as (client, _):
        svc = services(client)
        slot = svc.import_slot
        assert slot.acquire(blocking=False)
        try:
            r = client.post("/api/outcomes/import", content=import_body(3), headers=AUTH)
            assert (r.status_code, r.json()["code"]) == (503, "busy")
        finally:
            slot.release()
        # The file is never parsed as a whole, and each chunk is its own transaction with the
        # store's lock given back in between.
        whole = OutcomeExport.model_validate_json

        def no_whole(raw: Any, *a: Any, **kw: Any) -> Any:
            assert b'"records":[]' in raw.replace(b" ", b""), "the whole file was parsed"
            return whole(raw, *a, **kw)

        monkeypatch.setattr(OutcomeExport, "model_validate_json", no_whole)
        monkeypatch.setattr(outcomes_module, "IMPORT_CHUNK", 7)
        import sprinter_api.importer as importer

        monkeypatch.setattr(importer, "IMPORT_CHUNK", 7)
        store = svc.outcomes
        between: list[bool] = []
        real_import = store.import_chunks

        def watching(account: str, ids: Any, chunks: Any) -> Any:
            def spy() -> Any:
                for chunk in chunks:
                    between.append(store._lock.locked())
                    yield chunk

            return real_import(account, ids, spy())

        monkeypatch.setattr(store, "import_chunks", watching)
        r = client.post("/api/outcomes/import", content=import_body(30), headers=AUTH)
        assert r.json() == {"added": 30, "skipped": 0}
        assert len(between) == 5 and not any(between)  # 30 records in chunks of 7
        assert store.count(account_id(client)) == 30
        # Problems are named by field, never by value; nothing is written.
        bad = json.loads(import_body(3))
        bad["records"][1]["outcome"] = "secret-value"
        bad["records"][2]["extra"] = 1
        r = client.post("/api/outcomes/import", json={**bad, "format_version": 1}, headers=AUTH)
        assert r.status_code == 422
        assert r.json()["fields"] == ["body.records.1.outcome", "body.records.2"]
        assert "secret" not in r.text
        for broken in (b"{oops", b'{"records": [], "records": []}', b"[]"):
            r = client.post("/api/outcomes/import", content=broken, headers=AUTH)
            assert (r.status_code, r.json()["fields"]) == (422, ["body"]), broken


def test_concurrent_imports_wait_their_turn(tmp_path: Path) -> None:
    with running_app(tmp_path) as (client, _):
        clients = []
        for k in range(4):
            _, token = make_account(client, f"importer{k}")
            c = TestClient(client.app, base_url=client.base_url)
            use_session(c, token)
            clients.append(c)
        body = import_body(2000)
        codes: list[int] = []
        barrier = threading.Barrier(len(clients))

        def send(c: TestClient) -> None:
            barrier.wait()
            codes.append(c.post("/api/outcomes/import", content=body, headers=AUTH).status_code)

        threads = [threading.Thread(target=send, args=(c,)) for c in clients]
        for t in threads:
            t.start()
        for t in threads:
            t.join(120)
        assert 200 in codes and set(codes) <= {200, 503}


def test_the_database_size_cap_refuses_outcome_writes(tmp_path: Path) -> None:
    store = OutcomeStore(tmp_path / "sprinter.db", max_bytes=200 * 1024)
    bare_account(store, "acc")
    with pytest.raises(StorageFull):
        for i in range(2000):
            store.put("acc", StoredOutcome.model_validate(stored(i)))
    store.close()


def test_new_and_migrated_databases_vacuum_incrementally(tmp_path: Path) -> None:
    path = tmp_path / "sprinter.db"
    store = OutcomeStore(path)
    store.count("x")
    store.close()
    with closing(sqlite3.connect(path)) as conn:
        assert conn.execute("PRAGMA auto_vacuum").fetchone()[0] == 2
    old = tmp_path / "old" / "sprinter.db"
    old.parent.mkdir()
    conn = sqlite3.connect(old)
    conn.execute("CREATE TABLE outcomes (id TEXT PRIMARY KEY NOT NULL, at INTEGER NOT NULL,"
                 " record TEXT NOT NULL, display TEXT)")  # fmt: skip
    conn.execute("PRAGMA user_version = 2")
    conn.commit()
    conn.close()
    store = OutcomeStore(old)
    store.count("x")
    store.close()
    with closing(sqlite3.connect(old)) as conn:
        assert conn.execute("PRAGMA auto_vacuum").fetchone()[0] == 2


def test_deleting_an_account_gives_its_pages_back(tmp_path: Path) -> None:
    with running_app(tmp_path) as (client, _):
        bob, _ = make_account(client, "bobby")
        svc = services(client)
        for i in range(3000):
            svc.outcomes.put(bob.id, StoredOutcome.model_validate(stored(i)))
        size = (tmp_path / "sprinter.db").stat().st_size
        assert svc.accounts.delete_account(bob.id, bob.id, svc.now())
        assert (tmp_path / "sprinter.db").stat().st_size < size / 2
        assert svc.outcomes.count(bob.id) == 0


def test_admin_counts_come_from_the_counter(tmp_path: Path) -> None:
    with running_app(tmp_path) as (client, _):
        svc = services(client)
        fill(client, 7)
        client.delete("/api/outcomes/r00000", headers=AUTH)
        file = {"exported_at": NOW, "app_version": "t", "records": [record("i1"), record("i2")]}
        client.post("/api/outcomes/import", json=file, headers=AUTH)
        statements: list[str] = []
        svc.outcomes.run(lambda db: db.set_trace_callback(statements.append))
        try:
            listed = svc.accounts.admin_accounts()
        finally:
            svc.outcomes.run(lambda db: db.set_trace_callback(None))
        assert [a.outcomes for a in listed if a.username == "tester"] == [8]
        assert not any("FROM outcomes" in s for s in statements)


def test_writes_for_a_deleted_account_leave_nothing(tmp_path: Path) -> None:
    with running_app(tmp_path) as (client, _):
        svc = services(client)
        gone, _ = make_account(client, "leaver")
        assert svc.accounts.delete_account(gone.id, gone.id, svc.now())
        item = StoredOutcome.model_validate(stored(1))
        for write in (
            lambda: svc.outcomes.put(gone.id, item),
            lambda: svc.outcomes.put_setting(gone.id, "calibration", "{}"),
            lambda: svc.outcomes.import_records(
                gone.id, [OutcomeRecord.model_validate(record("x"))]
            ),
            lambda: svc.accounts.put_profiles(gone.id, []),
            lambda: svc.accounts.create_session(gone.id, svc.now()),
            lambda: svc.accounts.replace_recovery_codes(gone.id, svc.now()),
        ):
            with pytest.raises(AccountGone):
                write()
        counts = svc.accounts.row_counts(gone.id)
        assert counts == dict.fromkeys(counts, 0)
        # Rows of a vanished account (from before these checks) are swept by the cleanup.
        svc.outcomes.run(
            lambda db: db.execute(
                "INSERT INTO outcomes (account_id, id, at, record) VALUES ('ghost', 'x', 1, '{}')"
            )
        )
        svc.accounts.purge(svc.now(), 365)
        assert svc.outcomes.count("ghost") == 0


def test_a_write_that_lands_after_the_deletion_is_refused(tmp_path: Path) -> None:
    """The guard resolved the session; the account is deleted before the route writes."""
    with running_app(tmp_path) as (client, host):
        _, token = make_account(client, "leaver")
        c = TestClient(client.app, base_url=client.base_url)
        use_session(c, token)
        svc = services(client)
        aid = account_id(client, "leaver")
        real = svc.outcomes.import_chunks

        def deleted_meanwhile(account: str, ids: Any, chunks: Any) -> Any:
            assert svc.accounts.delete_account(account, account, svc.now())
            host.forget(account)
            return real(account, ids, chunks)

        svc.outcomes.import_chunks = deleted_meanwhile  # type: ignore[method-assign]
        r = c.post("/api/outcomes/import", content=import_body(50), headers=AUTH)
        assert (r.status_code, r.json()["code"]) == (401, "signed-out")
        assert svc.outcomes.count(aid) == 0
        assert aid not in host._generation


def test_an_import_holds_its_room_so_it_never_stops_half_way(tmp_path: Path) -> None:
    from sprinter_api.outcomes import LogFull

    store = OutcomeStore(tmp_path / "sprinter.db", max_stored=10)
    bare_account(store, "a")
    for i in range(5):
        store.put("a", StoredOutcome.model_validate(stored(i)))
    records = [OutcomeRecord.model_validate(record(f"new{i}")) for i in range(5)]
    refused: list[str] = []

    def chunks() -> Any:
        yield records[:2]
        try:  # another write while the import runs: the import's room is taken
            store.put("a", StoredOutcome.model_validate(stored(99)))
        except LogFull:
            refused.append("put")
        yield records[2:4]
        yield records[4:]

    result = store.import_chunks("a", [r.id for r in records], chunks())
    assert (result.added, refused, store.count("a")) == (5, ["put"], 10)
    with pytest.raises(LogFull):  # an import that would pass the cap adds nothing
        store.import_chunks("a", ["late"], iter([[OutcomeRecord.model_validate(record("late"))]]))
    assert store.count("a") == 10 and store._reserved == {}
    store.close()


def test_the_orphan_sweep_works_in_chunks_and_keeps_unclaimed_rows(tmp_path: Path) -> None:
    from sprinter_api.accounts.store import DELETE_CHUNK

    with running_app(tmp_path) as (client, _):
        svc = services(client)
        rows = [
            (ghost, f"x{i}", 1, "{}")
            for ghost in ("ghost-a", "ghost-b", "")
            for i in range(DELETE_CHUNK + 10)
        ]
        svc.outcomes.run(
            lambda db: db.executemany(
                "INSERT INTO outcomes (account_id, id, at, record) VALUES (?, ?, ?, ?)", rows
            )
        )
        svc.outcomes.run(
            lambda db: db.execute(
                "INSERT INTO settings (account_id, key, value) VALUES ('ghost-a', 'k', '1')"
            )
        )
        largest = [0]
        real = svc.outcomes.transaction

        def counting(fn: Any) -> Any:
            def measured(db: sqlite3.Connection) -> Any:
                before = db.total_changes
                try:
                    return fn(db)
                finally:
                    largest[0] = max(largest[0], db.total_changes - before)

            return real(measured)

        svc.outcomes.transaction = counting  # type: ignore[method-assign]
        svc.accounts.purge(svc.now(), 365)
        assert svc.outcomes.count("ghost-a") == svc.outcomes.count("ghost-b") == 0
        assert svc.outcomes.count("") == DELETE_CHUNK + 10  # unclaimed rows wait for the claim
        assert svc.outcomes.get_setting("ghost-a", "k") is None
        assert largest[0] <= DELETE_CHUNK  # no transaction deleted more than one chunk
