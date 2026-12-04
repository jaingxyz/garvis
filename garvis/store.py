"""Durable local memory for Garvis, on plain SQLite (standard library only).

Two kinds of memory live in one database file:

* A **memory graph**: ``entities`` (people and organizations) and ``relations`` (typed
  edges between entities, or literal facts). ``profile_context()`` renders the graph as a
  short text block you can put in a prompt.
* **Open loops**: threads or tasks being tracked, with a *sticky-done* rule so that a
  settled loop is not reopened unless something genuinely newer has arrived.

Handles are lower-cased and stripped. ``"self"`` is the reserved handle for the owner.
"""
from __future__ import annotations

import sqlite3
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Any

import yaml

SCHEMA = """
CREATE TABLE IF NOT EXISTS entities (
  id         INTEGER PRIMARY KEY AUTOINCREMENT,
  handle     TEXT UNIQUE,        -- email / phone / normalized name / 'self'
  name       TEXT,
  kind       TEXT,               -- person | org
  role       TEXT,               -- "family", "relocation", "school", ...
  aliases    TEXT,               -- comma list: "Alex, spouse"
  vip        INTEGER DEFAULT 0,
  notes      TEXT,               -- free-form context
  created_at TEXT, updated_at TEXT
);
-- The graph's edges. subject/object are entity handles ('self' = the owner);
-- object_text holds a literal for facts (relocating_to -> "California").
CREATE TABLE IF NOT EXISTS relations (
  id            INTEGER PRIMARY KEY AUTOINCREMENT,
  subject       TEXT,            -- entity handle
  predicate     TEXT,            -- spouse_of | parent_of | relocating_to | works_at | fact | note
  object_handle TEXT,            -- entity handle, if the edge points at another node
  object_text   TEXT,            -- literal value, if it's a fact/note
  created_at TEXT, updated_at TEXT,
  UNIQUE(subject, predicate, object_handle, object_text)
);
CREATE TABLE IF NOT EXISTS loops (
  id             INTEGER PRIMARY KEY AUTOINCREMENT,
  key            TEXT UNIQUE,    -- stable key (for example source + thread id)
  source         TEXT,
  thread_id      TEXT,
  title          TEXT,           -- short description
  who            TEXT,           -- counterparty
  status         TEXT,           -- open | waiting | done | snoozed
  blocks_id      INTEGER,        -- this loop blocks loop <id>
  last_inbound_at TEXT,          -- ISO time of the latest message FROM the other party
  last_action_at  TEXT,          -- ISO time the status last changed
  snooze_until    TEXT,
  created_at TEXT, updated_at TEXT,
  run_id     INTEGER
);
"""

LOOP_STATUSES = ("open", "waiting", "done", "snoozed")

_REL_ALIASES = {"spouse": "spouse_of", "wife": "spouse_of", "husband": "spouse_of",
                "child": "parent_of", "son": "parent_of", "daughter": "parent_of"}
_REL_WORDS = {"spouse_of": "your spouse", "parent_of": "your child",
              "works_at": "your employer"}

DEFAULT_CONTEXT_HEADER = (
    "WHO'S WHO & YOUR SITUATION (durable memory — use it to judge importance, "
    "relationships, and what a message really means):")


def _now() -> str:
    return datetime.now(UTC).astimezone().isoformat()


def _parse_date(s: str) -> datetime | None:
    """Parse an RFC 2822 or ISO 8601 timestamp; None if empty or unparseable."""
    if not s:
        return None
    try:
        return parsedate_to_datetime(s)
    except (TypeError, ValueError):
        pass
    try:
        return datetime.fromisoformat(s.replace("Z", "+00:00"))
    except ValueError:
        return None


def _newer(a: str | None, b: str | None) -> bool:
    """True if timestamp ``a`` is strictly later than ``b`` (naive times count as UTC)."""
    da, db = _parse_date(a or ""), _parse_date(b or "")
    if da is None:
        return False
    if db is None:
        return True
    da = da if da.tzinfo else da.replace(tzinfo=UTC)
    db = db if db.tzinfo else db.replace(tzinfo=UTC)
    return da > db


def _snooze_active(status: str | None, snooze_until: str | None) -> bool:
    """True while a snoozed loop's snooze window has not yet elapsed."""
    if status != "snoozed":
        return False
    until = _parse_date(snooze_until or "")
    if until is None:
        return False
    until = until if until.tzinfo else until.replace(tzinfo=UTC)
    return until > datetime.now(UTC)


def load_profile(path: str | Path) -> dict[str, Any]:
    """Read a profile YAML file (see config/profile.example.yaml). Missing file -> {}."""
    p = Path(path)
    if not p.exists():
        return {}
    data = yaml.safe_load(p.read_text())
    return data if isinstance(data, dict) else {}


class Store:
    """SQLite-backed memory graph and loop tracker."""

    def __init__(self, path: str | Path):
        if str(path) != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(str(path))
        self.db.row_factory = sqlite3.Row
        self.db.executescript(SCHEMA)
        self._migrate()

    def close(self) -> None:
        self.db.close()

    def _migrate(self) -> None:
        """Add columns introduced after a table first shipped (older databases)."""
        cols = {r["name"] for r in self.db.execute("PRAGMA table_info(entities)")}
        if "aliases" not in cols:
            self.db.execute("ALTER TABLE entities ADD COLUMN aliases TEXT")
            self.db.commit()

    # --- memory graph: entities + relations ---
    def seed_entities(self, vip_handles: list[str]) -> None:
        """Make sure each handle exists as a VIP person entity (idempotent)."""
        for h in vip_handles:
            self.db.execute(
                "INSERT INTO entities (handle, kind, vip, created_at, updated_at) "
                "VALUES (?,?,1,?,?) ON CONFLICT(handle) DO UPDATE SET vip=1, updated_at=?",
                (h.lower().strip(), "person", _now(), _now(), _now()))
        self.db.commit()

    def upsert_entity(self, handle: str, *, name: str = "", kind: str = "person",
                      role: str = "", aliases: str = "", vip: bool = False,
                      notes: str = "") -> None:
        h = handle.lower().strip()
        self.db.execute(
            "INSERT INTO entities (handle, name, kind, role, aliases, vip, notes, "
            "created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?) "
            "ON CONFLICT(handle) DO UPDATE SET "
            "name=COALESCE(NULLIF(excluded.name,''), entities.name), "
            "kind=excluded.kind, "
            "role=COALESCE(NULLIF(excluded.role,''), entities.role), "
            "aliases=COALESCE(NULLIF(excluded.aliases,''), entities.aliases), "
            "vip=excluded.vip, "
            "notes=COALESCE(NULLIF(excluded.notes,''), entities.notes), "
            "updated_at=excluded.updated_at",
            (h, name, kind, role, aliases, int(vip), notes, _now(), _now()))
        self.db.commit()

    def get_entity(self, handle: str) -> sqlite3.Row | None:
        row: sqlite3.Row | None = self.db.execute(
            "SELECT * FROM entities WHERE handle=?", (handle.lower().strip(),)).fetchone()
        return row

    def list_entities(self) -> list[sqlite3.Row]:
        return self.db.execute("SELECT * FROM entities ORDER BY handle").fetchall()

    def upsert_relation(self, subject: str, predicate: str, *,
                        object_handle: str = "", object_text: str = "") -> None:
        self.db.execute(
            "INSERT INTO relations (subject, predicate, object_handle, object_text, "
            "created_at, updated_at) VALUES (?,?,?,?,?,?) "
            "ON CONFLICT(subject, predicate, object_handle, object_text) "
            "DO UPDATE SET updated_at=excluded.updated_at",
            (subject.lower().strip(), predicate, (object_handle or "").lower().strip(),
             object_text, _now(), _now()))
        self.db.commit()

    def relations_for(self, handle: str) -> list[sqlite3.Row]:
        """Every relation where ``handle`` is the subject or the object."""
        h = handle.lower().strip()
        return self.db.execute(
            "SELECT * FROM relations WHERE subject=? OR object_handle=? ORDER BY id",
            (h, h)).fetchall()

    def sync_profile(self, profile: dict) -> None:
        """Idempotently load a profile dict (self + people + facts) into the graph."""
        if not profile:
            return
        me = profile.get("self", {}) or {}
        self.upsert_entity("self", name=me.get("name", "You"), kind="person",
                           role="self", vip=True,
                           aliases=", ".join(me.get("handles", []) or []))
        for fact in me.get("facts", []) or []:
            self.upsert_relation("self", "fact", object_text=str(fact))
        for p in profile.get("people", []) or []:
            handle = (p.get("handle") or p.get("name", "")).lower()
            if not handle:
                continue
            self.upsert_entity(
                handle, name=p.get("name", ""), kind=p.get("kind", "person"),
                role=p.get("role", ""), vip=bool(p.get("vip")),
                aliases=", ".join(p.get("aliases", []) or []),
                notes=p.get("context", ""))
            rel = p.get("relation")
            if rel:
                self.upsert_relation("self", _REL_ALIASES.get(rel, rel), object_handle=handle)
            if p.get("org"):
                self.upsert_relation(handle, "affiliated_with", object_text=p["org"])

    def profile_context(self, header: str = DEFAULT_CONTEXT_HEADER) -> str:
        """Render the graph as a compact 'who's who + your situation' block for prompts.

        Returns an empty string when the graph is empty.
        """
        ents = {r["handle"]: r for r in self.db.execute("SELECT * FROM entities")}
        rels = self.db.execute("SELECT * FROM relations").fetchall()
        if not ents and not rels:
            return ""
        me = ents.get("self")
        lines: list[str] = []
        facts = [r["object_text"] for r in rels
                 if r["subject"] == "self" and r["predicate"] in ("fact", "relocating_to")]
        if me or facts:
            who = (me["name"] if me else "You")
            tail = f" — {'; '.join(facts)}" if facts else ""
            lines.append(f"- You ({who}){tail}")
        # edges from self to people, to describe relationships in plain words
        person_rel: dict[str, str] = {}
        for r in rels:
            if r["subject"] == "self" and r["object_handle"]:
                person_rel[r["object_handle"]] = _REL_WORDS.get(r["predicate"], r["predicate"])
        for h, e in ents.items():
            if h == "self":
                continue
            bits = [e["name"] or h]
            if e["handle"] and e["handle"] != (e["name"] or "").lower():
                bits.append(f"<{e['handle']}>")
            tags = [t for t in (person_rel.get(h), e["role"]) if t]
            if e["vip"]:
                tags.append("VIP")
            head = f"- {' '.join(bits)}" + (f" — {', '.join(tags)}" if tags else "")
            if e["notes"]:
                head += f". {e['notes']}"
            lines.append(head)
        return header + "\n" + "\n".join(lines)

    # --- open loops ---
    def observe_loop(self, key: str, *, status: str, title: str = "", who: str = "",
                     source: str = "", thread_id: str = "",
                     inbound_at: str | None = None, run_id: int | None = None) -> str:
        """Record one observation of a loop and return the status that was stored.

        Sticky-done rule: an observation may not flip a ``done`` loop (or a ``snoozed``
        loop whose snooze window is still active) back to ``open``/``waiting`` unless
        ``inbound_at`` is genuinely newer than when the loop was settled. One mistaken
        observation therefore cannot silently reopen a closed thread.
        """
        if status not in LOOP_STATUSES:
            raise ValueError(f"status must be one of {LOOP_STATUSES}, got {status!r}")
        now = _now()
        row = self.db.execute("SELECT * FROM loops WHERE key=?", (key,)).fetchone()
        if row is None:
            self.db.execute(
                "INSERT INTO loops (key, source, thread_id, title, who, status, "
                "last_inbound_at, last_action_at, created_at, updated_at, run_id) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                (key, source, thread_id, title, who, status, inbound_at, now, now, now,
                 run_id))
            self.db.commit()
            return status
        stored, last_action = status, now
        # 'done' is settled; 'snoozed' is settled only until snooze_until passes.
        snooze_active = _snooze_active(row["status"], row["snooze_until"])
        settled = row["status"] == "done" or snooze_active
        if settled and status in ("open", "waiting"):
            if inbound_at and _newer(inbound_at, row["last_action_at"]):
                stored, last_action = status, now
            else:
                stored, last_action = row["status"], row["last_action_at"]
        elif status == row["status"]:
            last_action = row["last_action_at"]  # unchanged; keep the original timestamp
        self.db.execute(
            "UPDATE loops SET source=?, thread_id=?, title=?, who=?, status=?, "
            "last_inbound_at=COALESCE(?, last_inbound_at), last_action_at=?, "
            "updated_at=?, run_id=? WHERE key=?",
            (source, thread_id, title, who, stored, inbound_at, last_action, now,
             run_id, key))
        self.db.commit()
        return stored

    def snooze_loop(self, key: str, until: str) -> bool:
        """Snooze a loop until a timestamp (ISO 8601 or RFC 2822).

        Returns False if the key is unknown. Raises ValueError if ``until`` can't be parsed.
        """
        when = _parse_date(until)
        if when is None:
            raise ValueError(f"unparseable snooze time: {until!r}")
        when = when if when.tzinfo else when.replace(tzinfo=UTC)
        now = _now()
        cur = self.db.execute(
            "UPDATE loops SET status='snoozed', snooze_until=?, last_action_at=?, "
            "updated_at=? WHERE key=?", (when.astimezone().isoformat(), now, now, key))
        self.db.commit()
        return cur.rowcount > 0

    def mark_done(self, phrase: str) -> str | None:
        """Mark the best-matching open/waiting loop done (fuzzy match on title and who).

        Words of three or more letters in ``phrase`` are matched against the loop's title
        and counterparty. Returns the matched title, or None when nothing matches.
        """
        words = [w for w in phrase.lower().split() if len(w) > 2]
        rows = self.db.execute(
            "SELECT * FROM loops WHERE status IN ('open','waiting')").fetchall()
        best, best_score = None, 0
        for r in rows:
            hay = f"{r['title']} {r['who'] or ''}".lower()
            score = sum(1 for w in words if w in hay)
            if score > best_score:
                best, best_score = r, score
        if best is None:
            return None
        now = _now()
        self.db.execute(
            "UPDATE loops SET status='done', last_action_at=?, updated_at=? WHERE id=?",
            (now, now, best["id"]))
        self.db.commit()
        return str(best["title"])

    def get_loop(self, key: str) -> sqlite3.Row | None:
        row: sqlite3.Row | None = self.db.execute(
            "SELECT * FROM loops WHERE key=?", (key,)).fetchone()
        return row

    def open_loops(self) -> list[sqlite3.Row]:
        """Open and waiting loops, plus snoozed loops whose snooze window has elapsed."""
        rows = self.db.execute(
            "SELECT * FROM loops WHERE status IN ('open','waiting','snoozed') "
            "ORDER BY status, updated_at DESC").fetchall()
        return [r for r in rows
                if r["status"] != "snoozed" or not _snooze_active(r["status"], r["snooze_until"])]
