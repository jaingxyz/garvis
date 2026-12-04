"""Tests for the memory graph and the loop tracker."""
from __future__ import annotations

import sqlite3
from datetime import UTC, datetime, timedelta

import pytest

from garvis import Store, load_profile
from garvis.store import _newer


def ago(**kw: float) -> str:
    return (datetime.now(UTC) - timedelta(**kw)).isoformat()


@pytest.fixture
def store(tmp_path):
    s = Store(tmp_path / "nested" / "g.db")
    yield s
    s.close()


PROFILE = {
    "self": {"name": "Pat", "handles": ["pat@example.com"], "facts": ["moving in June"]},
    "people": [
        {"name": "Alex", "handle": "Alex@Example.com", "aliases": ["partner"], "role": "family",
         "relation": "spouse", "vip": True, "context": "Shares my calendar."},
        {"name": "Coordinator", "handle": "move@example.com", "org": "Acme Moving"},
    ],
}


def test_creates_parent_dir_and_in_memory(tmp_path):
    Store(tmp_path / "a" / "b" / "x.db").close()
    assert (tmp_path / "a" / "b" / "x.db").exists()
    Store(":memory:").close()


def test_upsert_entity_keeps_existing_text_when_blank(store):
    store.upsert_entity("A@x.com", name="Alex", role="family", notes="n")
    store.upsert_entity("a@x.com", vip=True)
    e = store.get_entity(" A@X.com ")
    assert (e["name"], e["role"], e["notes"], e["vip"]) == ("Alex", "family", "n", 1)
    assert len(store.list_entities()) == 1


def test_relations_are_unique_and_queryable(store):
    for _ in range(2):
        store.upsert_relation("self", "spouse_of", object_handle="Alex@x.com")
    store.upsert_relation("self", "fact", object_text="likes tea")
    assert len(store.relations_for("self")) == 2
    assert len(store.relations_for("alex@x.com")) == 1


def test_sync_profile_is_idempotent_and_builds_graph(store):
    store.sync_profile(PROFILE)
    store.sync_profile(PROFILE)
    assert {e["handle"] for e in store.list_entities()} == {
        "self", "alex@example.com", "move@example.com"}
    preds = {(r["subject"], r["predicate"]) for r in store.relations_for("self")}
    assert ("self", "spouse_of") in preds and ("self", "fact") in preds
    assert store.get_entity("alex@example.com")["aliases"] == "partner"
    org = list(store.relations_for("move@example.com"))
    assert org[0]["predicate"] == "affiliated_with" and org[0]["object_text"] == "Acme Moving"


def test_sync_profile_ignores_empty(store):
    store.sync_profile({})
    assert store.profile_context() == ""


def test_profile_context_renders_who_is_who(store):
    store.sync_profile(PROFILE)
    ctx = store.profile_context()
    assert ctx.startswith("WHO'S WHO")
    assert "- You (Pat) — moving in June" in ctx
    assert "Alex <alex@example.com> — your spouse, family, VIP. Shares my calendar." in ctx
    assert store.profile_context(header="H").startswith("H\n")


def test_seed_entities_marks_vip(store):
    store.seed_entities(["Boss@x.com"])
    store.seed_entities(["boss@x.com"])
    assert store.get_entity("boss@x.com")["vip"] == 1


def test_load_profile(tmp_path):
    assert load_profile(tmp_path / "missing.yaml") == {}
    p = tmp_path / "p.yaml"
    p.write_text("self:\n  name: Pat\n")
    assert load_profile(p) == {"self": {"name": "Pat"}}
    p.write_text("- just\n- a list\n")
    assert load_profile(p) == {}


def test_example_profile_loads(store):
    from pathlib import Path
    prof = load_profile(Path(__file__).parent.parent / "config" / "profile.example.yaml")
    store.sync_profile(prof)
    assert store.get_entity("self") is not None
    assert "VIP" in store.profile_context()


def test_new_loop_is_stored(store):
    assert store.observe_loop("gmail:t1", status="open", title="Invoice", who="a@x.com",
                              source="gmail", thread_id="t1") == "open"
    assert [r["key"] for r in store.open_loops()] == ["gmail:t1"]


def test_invalid_status_rejected(store):
    with pytest.raises(ValueError):
        store.observe_loop("k", status="bogus")


def test_unchanged_status_preserves_timestamp(store):
    store.observe_loop("k", status="waiting", title="t")
    first = store.get_loop("k")["last_action_at"]
    store.observe_loop("k", status="waiting", title="t2")
    row = store.get_loop("k")
    assert row["last_action_at"] == first and row["title"] == "t2"


def test_done_loop_is_sticky_without_newer_inbound(store):
    store.observe_loop("k", status="open", title="t")
    store.db.execute("UPDATE loops SET status='done', last_action_at=?", (ago(hours=1),))
    # a mistaken re-observation with no inbound time, or an older one, stays done
    assert store.observe_loop("k", status="open") == "done"
    assert store.observe_loop("k", status="open", inbound_at=ago(hours=5)) == "done"
    assert store.get_loop("k")["status"] == "done"


def test_done_loop_reopens_on_newer_inbound(store):
    store.observe_loop("k", status="open", title="t")
    store.db.execute("UPDATE loops SET status='done', last_action_at=?", (ago(hours=3),))
    assert store.observe_loop("k", status="open", inbound_at=ago(hours=1)) == "open"
    assert store.get_loop("k")["status"] == "open"


def test_done_observation_closes_a_loop(store):
    store.observe_loop("k", status="open", title="t")
    assert store.observe_loop("k", status="done") == "done"
    assert store.open_loops() == []


def test_snooze_hides_loop_until_due(store):
    store.observe_loop("k", status="open", title="t")
    assert store.snooze_loop("k", (datetime.now(UTC) + timedelta(days=1)).astimezone().isoformat())
    assert store.open_loops() == []
    assert store.observe_loop("k", status="open") == "snoozed"  # still sticky
    store.snooze_loop("k", ago(minutes=1))
    assert [r["key"] for r in store.open_loops()] == ["k"]
    assert store.snooze_loop("nope", ago(minutes=1)) is False
    with pytest.raises(ValueError):
        store.snooze_loop("k", "not a time")


def test_mark_done_fuzzy_match(store):
    store.observe_loop("a", status="open", title="School registration form", who="school@x.com")
    store.observe_loop("b", status="waiting", title="Moving quote", who="move@x.com")
    assert store.mark_done("the moving quote please") == "Moving quote"
    assert store.get_loop("b")["status"] == "done"
    assert store.get_loop("a")["status"] == "open"
    assert store.mark_done("nothing relevant here") is None


def test_newer_helper():
    assert _newer(ago(hours=1), ago(hours=2))
    assert not _newer(ago(hours=2), ago(hours=1))
    assert not _newer("", ago(hours=1))
    assert not _newer("garbage", ago(hours=1))
    assert _newer(ago(hours=1), None)
    assert _newer("Wed, 17 Sep 2026 07:00:00 -0700", "2026-09-17T13:00:00")


def test_migrates_old_entities_table(tmp_path):
    path = tmp_path / "old.db"
    db = sqlite3.connect(path)
    db.execute("CREATE TABLE entities (id INTEGER PRIMARY KEY AUTOINCREMENT, handle TEXT UNIQUE, "
               "name TEXT, kind TEXT, role TEXT, vip INTEGER DEFAULT 0, notes TEXT, "
               "created_at TEXT, updated_at TEXT)")
    db.commit()
    db.close()
    s = Store(path)
    s.upsert_entity("a@x.com", aliases="al")
    assert s.get_entity("a@x.com")["aliases"] == "al"
