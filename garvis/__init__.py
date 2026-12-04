"""Garvis: a small, local, dependency-light memory library.

Garvis stores durable personal memory in a single SQLite file: a graph of people and
organizations (entities and relations) plus open loops with a sticky-done rule. It uses
only the Python standard library, plus PyYAML to read an optional profile file.

    from garvis import Store

    store = Store("state/garvis.db")
    store.upsert_entity("alex@example.com", name="Alex", role="family", vip=True)
    store.upsert_relation("self", "spouse_of", object_handle="alex@example.com")
    print(store.profile_context())
"""
from .store import Store, load_profile

__all__ = ["Store", "__version__", "load_profile"]
__version__ = "0.2.0"
