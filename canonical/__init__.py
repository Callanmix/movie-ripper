"""Canonical DB package (Phase 3): one source of truth for the ripper.

See docs/PHASE3.md for the conflict rules. Entry points:
    from canonical.db import open_canonical
    python -m canonical init|status|backup|check [--db PATH]
"""

from .db import backup_db, connect, migrate, open_canonical  # noqa: F401
