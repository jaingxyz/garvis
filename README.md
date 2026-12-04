# Garvis

A small, local **memory library**. Garvis keeps durable personal memory in one SQLite file:

- a **memory graph** of the people and organizations in your life: entities (who they are,
  their role, whether they are a VIP) and relations (`self --spouse_of--> alex`, plus plain
  facts such as "relocating in June"), and
- **open loops**: threads or tasks you are tracking (`open`, `waiting`, `snoozed`, `done`),
  with a *sticky-done* rule so a settled loop is not reopened by one mistaken observation.

It uses only the Python standard library, plus PyYAML to read an optional profile file.
There is no network access, no model, and no background process: you call it from your own
code.

> **History.** Garvis started as a local email/text triage assistant (Ollama, LangChain,
> MCP servers, a voice daemon). That assistant is no longer used, so it was removed and the
> repository now contains only the memory layer. The assistant code is still in the git
> history before the "memory-only" change if you ever want it back.

## Install

```bash
git clone https://github.com/jaingxyz/garvis.git
cd garvis
python3 -m venv .venv && . .venv/bin/activate
pip install .            # or: pip install -e ".[test,dev]" for development
python -c "import garvis; print(garvis.__version__)"
```

Requires Python 3.12 or newer. The only runtime dependency is `pyyaml`.

## Quick start

```python
from garvis import Store, load_profile

store = Store("state/garvis.db")            # created if missing, including the folder

# 1. Load a profile (people, relationships, facts). Safe to repeat.
store.sync_profile(load_profile("config/profile.yaml"))

# 2. Or build the graph by hand.
store.upsert_entity("alex@example.com", name="Alex", role="family", vip=True)
store.upsert_relation("self", "spouse_of", object_handle="alex@example.com")
store.upsert_relation("self", "fact", object_text="relocating in June")

# 3. Render the graph as a short text block for a prompt.
print(store.profile_context())

# 4. Track loops.
store.observe_loop("gmail:thread-42", status="open", title="School form",
                   who="school@example.com", inbound_at="2026-12-01T09:00:00+00:00")
store.mark_done("school form")              # fuzzy match on title and counterparty
print([row["title"] for row in store.open_loops()])
```

Copy `config/profile.example.yaml` to `config/profile.yaml` to describe yourself and the
people you know. The real profile and the database (`state/`, `*.db`) are gitignored
because they contain personal details.

## API

All of it lives on `garvis.Store` (`Store(path)`; `":memory:"` works too). Rows come back
as `sqlite3.Row`, so you can read columns by name.

| Method | What it does |
| --- | --- |
| `upsert_entity(handle, *, name, kind, role, aliases, vip, notes)` | Create or update a person or org. Handles are lower-cased. Blank text arguments keep the stored value. |
| `get_entity(handle)` / `list_entities()` | Read entities. |
| `seed_entities(vip_handles)` | Make sure each handle exists as a VIP person. |
| `upsert_relation(subject, predicate, *, object_handle, object_text)` | Add an edge to another entity, or a literal fact. Repeats are ignored. |
| `relations_for(handle)` | Every relation where the handle is the subject or the object. |
| `sync_profile(profile)` | Load a profile dict (`self`, `people`) into the graph. |
| `profile_context(header=...)` | Render the graph as a "who's who and your situation" text block. Empty string if the graph is empty. |
| `observe_loop(key, *, status, title, who, source, thread_id, inbound_at, run_id)` | Record one observation of a loop and return the stored status. Applies the sticky-done rule. |
| `snooze_loop(key, until)` | Snooze a loop until an ISO timestamp. |
| `mark_done(phrase)` | Mark the best fuzzy match among open and waiting loops as done. Returns its title, or `None`. |
| `get_loop(key)` / `open_loops()` | Read loops. `open_loops()` includes snoozed loops whose snooze time has passed. |
| `load_profile(path)` | Module function: read a profile YAML file; `{}` if it is missing. |

**Sticky-done rule.** `observe_loop` will not move a `done` loop (or a loop snoozed into the
future) back to `open` or `waiting` unless the `inbound_at` you pass is newer than when the
loop was settled.

**Schema.** Three tables, `entities`, `relations` and `loops`, defined in `garvis/store.py`.
Databases written by the older assistant also contain tables the library no longer uses
(`runs`, `actions`, `seen`, `snippet_seen`). They are left alone and harmless.

## How the software factory uses it

The Hermes memory provider in the local-llm-software-factory (the `garvis` plugin that
Hermes loads) does **not import this package**. It is implemented inside the factory, as
`factory.memory.provider` and `factory.kb.server`, and it stores memories as files in a
separate knowledge-base folder. The two share a name and the same idea (durable personal
memory) but no code, so changing or installing this library does not affect the factory.
If you want to use the graph and loop tracker from the factory, add `garvis` as a
dependency and call `Store` from your own code.

## Development

```bash
pip install -e ".[test,dev]"
ruff check .
mypy garvis
pytest -q
```

CI runs the same checks on Python 3.12 and 3.13 with hash-pinned dependencies
(`requirements-ci.txt`, regenerated with
`uv pip compile requirements-ci.in --universal --generate-hashes -o requirements-ci.txt`),
plus CodeQL, Semgrep and OpenSSF Scorecard.

## Security

See [SECURITY.md](SECURITY.md).

## License

[MIT](LICENSE)
