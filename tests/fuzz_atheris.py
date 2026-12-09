"""Coverage-guided Atheris fuzz harness for Garvis memory graph & loop store."""

from __future__ import annotations

import sys

import atheris

with atheris.instrument_imports():
    from garvis import Store
    from garvis.store import _newer


def test_one_input(data: bytes) -> None:
    text = data.decode("utf-8", errors="replace")
    mid = len(text) // 2
    left, right = text[:mid], text[mid:]
    _newer(left, right)

    store = Store(":memory:")
    try:
        if left.strip():
            store.upsert_entity(left, name=right, role="contact", notes=left)
            store.observe_loop(left, status="open", title=right, who=left)
            store.mark_done(right)
            store.profile_context()
    except ValueError:
        pass
    finally:
        store.close()


def main() -> None:
    atheris.Setup(sys.argv, test_one_input)
    atheris.Fuzz()


if __name__ == "__main__":
    main()
