"""The outcome log on the server: /api/outcomes CRUD, export and import, and the SQLite store."""

from __future__ import annotations

import json
import sqlite3
import stat
from contextlib import closing
from pathlib import Path
from typing import Any

import pytest

from api_helpers import AUTH, NOW, bare_account, running_app, use_session
from sprinter_api.limits import IMPORT_BODY_BYTES
from sprinter_api.outcomes import SCHEMA_VERSION, LogFull, OutcomeStore, StoreError
from sprinter_contracts.outcome import OutcomeExport, OutcomeRecord, StoredOutcome


def record(outcome_id: str, at: int = NOW, **extra: Any) -> dict[str, Any]:
    return {
        "id": outcome_id,
        "at": at,
        "transfer": {
            "complex_id": "stoparea:17894",
            "from_platform_id": "rtd-6",
            "to_platform_id": "rtd-14",
            "inbound_trip_id": "T5015@20261214",
            "onward_trip_id": "T28527@20261214",
            "service_date": "20261214",
        },
        "profile_id": "running",
        "predicted": {
            "needed_s": 41.5,
            "available_s": 60,
            "breakdown": {"alight": 8, "horizontal": 20.5, "reserve": 3},
        },
        "outcome": "just",
        **extra,
    }


DISPLAY = {
    "station": "Rotterdam Centraal",
    "fromPlatform": "6",
    "toPlatform": "14",
    "inbound": "Sprinter 5015",
    "onward": "Intercity 28527",
}


def test_outcomes_crud(tmp_path: Path) -> None:
    with running_app(tmp_path) as (client, _):
        assert client.get("/api/outcomes", headers=AUTH).json() == []
        first = {"record": record("a", at=NOW - 60), "display": DISPLAY}
        r = client.post("/api/outcomes", json=first, headers=AUTH)
        assert r.status_code == 201
        assert r.headers["Cache-Control"] == "no-store"
        assert StoredOutcome.model_validate(r.json()).display is not None
        client.post("/api/outcomes", json={"record": record("b"), "display": None}, headers=AUTH)

        listed = client.get("/api/outcomes", headers=AUTH).json()
        assert [o["record"]["id"] for o in listed] == ["b", "a"]  # newest first
        assert listed[1]["display"] == DISPLAY
        assert listed[1]["record"]["spare_s"] is None

        r = client.patch("/api/outcomes/a", json={"spare_s": -12}, headers=AUTH)
        assert r.status_code == 200
        assert r.json()["record"]["spare_s"] == -12
        assert r.json()["display"] == DISPLAY
        cleared = client.patch("/api/outcomes/a", json={"spare_s": None}, headers=AUTH)
        assert cleared.json()["record"]["spare_s"] is None
        for bad in ({"spare_s": 601}, {"spare_s": "5"}, {}, {"spare_s": 1, "x": 2}):
            assert client.patch("/api/outcomes/a", json=bad, headers=AUTH).status_code == 422
        missing = client.patch("/api/outcomes/zz", json={"spare_s": 1}, headers=AUTH)
        assert (missing.status_code, missing.json()["code"]) == (404, "not-found")

        # Posting the same id again replaces the stored outcome (as the app's store does).
        again = {"record": record("a", at=NOW - 60, outcome="missed"), "display": None}
        assert client.post("/api/outcomes", json=again, headers=AUTH).status_code == 201
        listed = client.get("/api/outcomes", headers=AUTH).json()
        assert [(o["record"]["id"], o["record"]["outcome"]) for o in listed] == [
            ("b", "just"),
            ("a", "missed"),
        ]

        assert client.delete("/api/outcomes/a", headers=AUTH).status_code == 204
        assert client.delete("/api/outcomes/a", headers=AUTH).status_code == 404
        assert [o["record"]["id"] for o in client.get("/api/outcomes", headers=AUTH).json()] == [
            "b"
        ]
        assert client.delete("/api/outcomes/" + "x" * 201, headers=AUTH).status_code == 422


NEGATIVE_NEED = {"needed_s": -1, "available_s": 1, "breakdown": {}}


def test_outcome_input_is_validated(tmp_path: Path) -> None:
    with running_app(tmp_path) as (client, _):
        cases = [
            {"record": record("a", outcome="maybe"), "display": None},
            {"record": record("a", profile_id="ninja"), "display": None},
            {"record": record("a", spare_s=1000), "display": None},
            {"record": record("a", unknown=1), "display": None},
            {"record": record("a" * 201), "display": None},
            {"record": record("a")},
            {"record": {**record("a"), "predicted": NEGATIVE_NEED}, "display": None},
        ]
        for body in cases:
            r = client.post("/api/outcomes", json=body, headers=AUTH)
            assert r.status_code == 422, body
            assert r.json()["code"] == "invalid-request"
        nan = '{"record": ' + json.dumps(record("a")).replace("41.5", "NaN") + ', "display": null}'
        r = client.post(
            "/api/outcomes", content=nan, headers={**AUTH, "Content-Type": "application/json"}
        )
        assert r.status_code == 422
        big = {"record": record("a"), "display": {**DISPLAY, "station": "x" * 20_000}}
        assert client.post("/api/outcomes", json=big, headers=AUTH).status_code == 413
        assert client.get("/api/outcomes", headers=AUTH).json() == []
        use_session(client, None)
        assert client.get("/api/outcomes").status_code == 401


def test_export_import_round_trip_is_idempotent(tmp_path: Path) -> None:
    with running_app(tmp_path) as (client, _):
        for i in range(3):
            body = {"record": record(f"r{i}", at=NOW - i, spare_s=i), "display": DISPLAY}
            client.post("/api/outcomes", json=body, headers=AUTH)
        r = client.get("/api/outcomes/export", headers=AUTH)
        assert r.status_code == 200
        export = OutcomeExport.model_validate(r.json())
        assert export.exported_at == NOW
        assert export.app_version.startswith("sprinter-server ")
        assert [x.id for x in export.records] == ["r0", "r1", "r2"]

    other = tmp_path / "other"
    with running_app(other) as (client, _):
        r = client.post("/api/outcomes/import", json=export.model_dump(mode="json"), headers=AUTH)
        assert r.json() == {"added": 3, "skipped": 0}
        again = client.post(
            "/api/outcomes/import", json=export.model_dump(mode="json"), headers=AUTH
        )
        assert again.json() == {"added": 0, "skipped": 3}
        listed = client.get("/api/outcomes", headers=AUTH).json()
        assert [o["record"] for o in listed] == [x.model_dump(mode="json") for x in export.records]
        assert all(o["display"] is None for o in listed)  # names are never exported

        # Duplicates inside one file count once; the app's export without format_version works.
        file = {"exported_at": NOW, "app_version": "0.1.0", "records": [record("n"), record("n")]}
        r = client.post("/api/outcomes/import", json=file, headers=AUTH)
        assert r.json() == {"added": 1, "skipped": 1}

        bad = {**file, "records": [record("m", outcome="maybe")]}
        r = client.post("/api/outcomes/import", json=bad, headers=AUTH)
        assert r.status_code == 422
        assert "maybe" not in r.text
        assert r.json()["fields"] == ["body.records.0.outcome"]
        assert (
            client.post(
                "/api/outcomes/import", json={**file, "format_version": 2}, headers=AUTH
            ).status_code
            == 422
        )

        # Larger than the 16 KiB of a single outcome, within the 26 MiB import limit.
        many = {**file, "records": [record(f"bulk{i}") for i in range(400)]}
        assert len(json.dumps(many)) > 64 * 1024
        r = client.post("/api/outcomes/import", json=many, headers=AUTH)
        assert r.json() == {"added": 400, "skipped": 0}
        huge = json.dumps(file)[:-1] + " " * IMPORT_BODY_BYTES + "}"
        r = client.post(
            "/api/outcomes/import",
            content=huge,
            headers={**AUTH, "Content-Type": "application/json"},
        )
        assert r.status_code == 413


LIVE = {
    "platform_code": "12",
    "platform_changed": True,
    "available_s": 95,
    "needed_s": 68.4,
    "age_s": 75,
}


def test_live_context_is_stored_exported_and_imported(tmp_path: Path) -> None:
    """An outcome logged in live mode keeps what live data showed, through export and import;
    a record without it (logged from a search, or older) stays valid and reads back as null."""
    stored = {**LIVE, "movement_s": None}  # optional; written back as null
    with running_app(tmp_path) as (client, _):
        logged = {"record": record("live", live=LIVE), "display": DISPLAY}
        r = client.post("/api/outcomes", json=logged, headers=AUTH)
        assert (r.status_code, r.json()["record"]["live"]) == (201, stored)
        plain = {"record": record("plain", at=NOW - 1), "display": None}
        assert client.post("/api/outcomes", json=plain, headers=AUTH).status_code == 201
        patched = client.patch("/api/outcomes/live", json={"spare_s": 4}, headers=AUTH)
        assert patched.json()["record"]["live"] == stored
        export = client.get("/api/outcomes/export", headers=AUTH).json()
        assert [x.get("live") for x in export["records"]] == [stored, None]

    with running_app(tmp_path / "other") as (client, _):
        r = client.post("/api/outcomes/import", json=export, headers=AUTH)
        assert r.json() == {"added": 2, "skipped": 0}
        listed = client.get("/api/outcomes", headers=AUTH).json()
        assert [o["record"]["live"] for o in listed] == [stored, None]


def test_a_bus_platform_code_with_spaces_is_stored_and_exported(tmp_path: Path) -> None:
    """Bus stations name some platforms as a range ("B5 - B7"): such a code is kept as it is."""
    live = {**LIVE, "platform_code": "B5 - B7"}
    with running_app(tmp_path) as (client, _):
        r = client.post(
            "/api/outcomes", json={"record": record("bus", live=live), "display": None}, headers=AUTH
        )
        assert (r.status_code, r.json()["record"]["live"]["platform_code"]) == (201, "B5 - B7")
        export = client.get("/api/outcomes/export", headers=AUTH).json()
        assert [x["live"]["platform_code"] for x in export["records"]] == ["B5 - B7"]


@pytest.mark.parametrize(
    ("live", "field"),
    [
        ({**LIVE, "platform_code": " 12"}, "body.record.live.platform_code"),
        ({**LIVE, "platform_code": "12 "}, "body.record.live.platform_code"),
        ({**LIVE, "platform_code": "B5\tB7"}, "body.record.live.platform_code"),
        ({**LIVE, "platform_code": "x" * 17}, "body.record.live.platform_code"),
        ({**LIVE, "needed_s": -1}, "body.record.live.needed_s"),
        ({**LIVE, "available_s": "95"}, "body.record.live.available_s"),
        ({**LIVE, "platform_changed": 1}, "body.record.live.platform_changed"),
        ({k: v for k, v in LIVE.items() if k != "needed_s"}, "body.record.live.needed_s"),
        ({**LIVE, "extra": 1}, "body.record.live"),
        ({**LIVE, "age_s": -1}, "body.record.live.age_s"),
        ({**LIVE, "age_s": 7.5}, "body.record.live.age_s"),
        ({**LIVE, "age_s": "75"}, "body.record.live.age_s"),
        ({**LIVE, "age_s": 2**32}, "body.record.live.age_s"),
        ({**LIVE, "movement_s": -1}, "body.record.live.movement_s"),
        ({**LIVE, "movement_s": 86_401}, "body.record.live.movement_s"),
        ({**LIVE, "available_s": 86_401}, "body.record.live.available_s"),
    ],
)
def test_live_context_is_validated(tmp_path: Path, live: dict[str, Any], field: str) -> None:
    with running_app(tmp_path) as (client, _):
        body = {"record": record("bad", live=live), "display": None}
        r = client.post("/api/outcomes", json=body, headers=AUTH)
        assert r.status_code == 422
        assert r.json()["fields"] == [field]


def test_a_live_context_without_its_age_is_kept_with_age_null(tmp_path: Path) -> None:
    """``age_s`` is optional: a live context without it is accepted and reads back, exports and
    imports with ``age_s`` null; one with it keeps its value."""
    ageless = {k: v for k, v in LIVE.items() if k != "age_s"}
    with running_app(tmp_path) as (client, _):
        for outcome_id, live in (("ageless", ageless), ("aged", LIVE)):
            body = {"record": record(outcome_id, live=live), "display": None}
            assert client.post("/api/outcomes", json=body, headers=AUTH).status_code == 201
        export = client.get("/api/outcomes/export", headers=AUTH).json()
    ages = {x["id"]: x["live"]["age_s"] for x in export["records"]}
    assert ages == {"ageless": None, "aged": 75}
    with running_app(tmp_path / "other") as (client, _):
        r = client.post("/api/outcomes/import", json=export, headers=AUTH)
        assert r.json() == {"added": 2, "skipped": 0}
        listed = client.get("/api/outcomes", headers=AUTH).json()
        assert {o["record"]["id"]: o["record"]["live"]["age_s"] for o in listed} == ages


def test_records_stored_without_the_live_field_still_read(tmp_path: Path) -> None:
    store = OutcomeStore(tmp_path / "sprinter.db")
    bare_account(store, "acc")
    store.put("acc", StoredOutcome.model_validate({"record": record("old"), "display": None}))
    store.close()
    with closing(sqlite3.connect(tmp_path / "sprinter.db")) as db:
        (raw,) = db.execute("SELECT record FROM outcomes").fetchone()
        stripped = {k: v for k, v in json.loads(raw).items() if k != "live"}
        db.execute("UPDATE outcomes SET record = ?", (json.dumps(stripped),))
        db.commit()
    store = OutcomeStore(tmp_path / "sprinter.db")
    assert store.list_outcomes("acc")[0].record.live is None
    assert store.list_outcomes("other") == []
    store.close()


def test_database_file_is_private_and_versioned(tmp_path: Path) -> None:
    with running_app(tmp_path) as (client, _):
        client.post("/api/outcomes", json={"record": record("a"), "display": None}, headers=AUTH)
    db = tmp_path / "sprinter.db"
    assert stat.S_IMODE(db.stat().st_mode) == 0o600
    with closing(sqlite3.connect(db)) as conn:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION
        assert conn.execute("SELECT id, at FROM outcomes").fetchall() == [("a", NOW)]


def test_store_refuses_newer_schema_and_tightens_mode(tmp_path: Path) -> None:
    db = tmp_path / "sprinter.db"
    with closing(sqlite3.connect(db)) as conn:
        conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION + 1}")
        conn.commit()
    db.chmod(0o644)
    store = OutcomeStore(db)
    with pytest.raises(StoreError, match="schema version"):
        store.list_outcomes("acc")
    assert stat.S_IMODE(db.stat().st_mode) == 0o600

    with running_app(tmp_path, signed_in=False) as (client, _):
        use_session(client, "x" * 43)  # a session cookie: the guard must read the database
        r = client.get("/api/outcomes", headers=AUTH)
        assert (r.status_code, r.json()["code"]) == (503, "failed")
        r = client.get("/api/auth/state")
        assert (r.status_code, r.json()["code"]) == (503, "failed")


def test_store_limits_and_odd_rows(tmp_path: Path) -> None:
    store = OutcomeStore(tmp_path / "db" / "sprinter.db", max_stored=2)
    bare_account(store, "acc")
    bare_account(store, "other")
    item = StoredOutcome.model_validate({"record": record("a"), "display": None})
    store.put("acc", item)
    store.put("acc", item)  # replacing does not count
    store.put("acc", StoredOutcome.model_validate({"record": record("b"), "display": None}))
    with pytest.raises(LogFull):
        store.put("acc", StoredOutcome.model_validate({"record": record("c"), "display": None}))
    with pytest.raises(LogFull):
        store.import_records("acc", [OutcomeRecord.model_validate(record("d"))])
    assert store.import_records("acc", [OutcomeRecord.model_validate(record("a"))]).skipped == 1
    assert store.set_spare("acc", "nope", 1) is None
    assert store.delete("acc", "nope") is False
    # The cap is per account: another account has room of its own, and the same ids.
    store.put("other", item)
    assert store.count("other") == 1 and store.count("acc") == 2
    assert store.delete("other", "a") and store.count("acc") == 2

    # A row that no longer matches the contract is skipped, not served.
    store.close()
    with pytest.raises(StoreError, match="closed"):
        store.list_outcomes("acc")  # a closed store never opens the file again
    with closing(sqlite3.connect(tmp_path / "db" / "sprinter.db")) as conn:
        conn.execute("UPDATE outcomes SET record = ? WHERE id = ?", ('{"id": "b"}', "b"))
        conn.commit()
    store = OutcomeStore(tmp_path / "db" / "sprinter.db", max_stored=2)
    assert [o.record.id for o in store.list_outcomes("acc")] == ["a"]
    assert store.set_spare("acc", "b", 3) is None
    store.close()


def test_outcome_log_full_answers_409(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "sprinter_api.app.OutcomeStore",
        lambda path, **kw: OutcomeStore(path, max_stored=1, **kw),
    )
    with running_app(tmp_path) as (client, _):
        client.post("/api/outcomes", json={"record": record("a"), "display": None}, headers=AUTH)
        r = client.post(
            "/api/outcomes", json={"record": record("b"), "display": None}, headers=AUTH
        )
        assert (r.status_code, r.json()["code"]) == (409, "outcome-log-full")
