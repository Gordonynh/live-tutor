"""The question library (docs/V09-ARCH.md): whole papers split into questions, kept in ``data/library.db``.

v0.9a: ``db`` (the SQLite file and its numbered migrations, WP9-0). The store, import runner, REST routes and events
(WP9-B), search (WP9-E), metadata and dedup (WP9-F) and the prep queue (WP9-G) live in sibling modules. Keep this
file free of side effects: importing the package must not touch the disk."""

from .db import DB_NAME, LibraryDB, MigrationError, latest_version, migrate

__all__ = ["DB_NAME", "LibraryDB", "MigrationError", "latest_version", "migrate"]
