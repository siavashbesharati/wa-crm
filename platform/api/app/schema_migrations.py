"""Schema upgrade harness for shipped builds — `PRAGMA user_version`, not Alembic.

Why: `Base.metadata.create_all()` only builds *missing tables*; it never adds a column
to an existing one, and this repo has zero Alembic revisions. A desktop install cannot
be told to "run the migration" — the customer double-clicks an icon and expects their
data to still be there. So the version travels in the file, the steps travel in the
binary, and every upgrade takes a verified backup first.

Rules this enforces (architecture/desktop-distribution.md §4a):
  * SCHEMA_VERSION ships in the code, so an update can never demand a schema the
    running binary does not know how to build.
  * A database written by older code is stamped, not guessed.
  * A failed step restores the exact pre-migration file and puts the app in read-only
    mode instead of letting it run on a half-migrated schema.
"""

from __future__ import annotations

import logging
import shutil
import time
from pathlib import Path
from typing import Callable

from sqlalchemy import Engine, inspect

from app.config import get_settings

logger = logging.getLogger("schema")

# The schema produced by create_all() + main._ensure_db_columns() at the time this
# harness was introduced. Any pre-existing database is treated as being here.
BASE_VERSION = 1

# The schema this binary expects. Every step below must be applied to reach it; adding
# a step without raising this number does nothing.
SCHEMA_VERSION = BASE_VERSION

# Set when a migration failed and the backup was restored. main.py turns this into a
# write-blocking middleware so the customer can still read their data.
state: dict = {"read_only": False, "error": "", "backup": "", "from_version": 0, "to_version": 0}

# version -> callable(connection). Keys must be BASE_VERSION < n <= SCHEMA_VERSION and
# are applied in ascending order, one transaction each.
MIGRATIONS: dict[int, Callable] = {}


def current_version(engine: Engine) -> int:
    with engine.connect() as conn:
        return int(conn.exec_driver_sql("PRAGMA user_version").scalar() or 0)


def _set_version(engine: Engine, version: int) -> None:
    with engine.begin() as conn:
        # PRAGMA does not accept bound parameters.
        conn.exec_driver_sql(f"PRAGMA user_version = {int(version)}")


def _integrity(engine: Engine) -> str:
    with engine.connect() as conn:
        return str(conn.exec_driver_sql("PRAGMA integrity_check").scalar())


def _backup_file(engine: Engine, db_path: str) -> str:
    # WAL keeps recent commits outside the main file; without this checkpoint the
    # "backup" would be missing the customer's own most recent data.
    with engine.begin() as conn:
        conn.exec_driver_sql("PRAGMA wal_checkpoint(TRUNCATE)")
    backup_dir = get_settings().data_dir / "backups"
    backup_dir.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S", time.localtime())
    target = backup_dir / f"pre-migration-{stamp}.db"
    shutil.copy2(db_path, target)
    return str(target)


def _restore(db_path: str, backup: str, engine: Engine) -> None:
    engine.dispose()
    shutil.copy2(backup, db_path)
    # Any sidecar now describes the half-migrated database we just threw away.
    for suffix in ("-wal", "-shm"):
        side = Path(db_path + suffix)
        if side.exists():
            side.replace(side.with_name(side.name + ".discarded"))


def run_schema_migrations(engine: Engine) -> dict:
    """Bring the database up to SCHEMA_VERSION. No-op outside SQLite."""
    settings = get_settings()
    state["read_only"] = False
    if not settings.is_sqlite:
        return {"skipped": "not sqlite"}

    db_path = str(engine.url.database or "")
    if not db_path:
        return {"skipped": "no database file"}

    insp = inspect(engine)
    if not insp.get_table_names():
        return {"skipped": "empty database"}

    version = current_version(engine)
    state["from_version"] = version

    if version == 0:
        # Written before this harness existed: stamp it and let create_all +
        # _ensure_db_columns finish the shape, exactly as before the harness shipped.
        _set_version(engine, BASE_VERSION)
        logger.warning("database pre-dates versioning; stamped as version %s", BASE_VERSION)
        version = BASE_VERSION
        state["to_version"] = version

    if version > SCHEMA_VERSION:
        state["error"] = f"schema is version {version} but this build knows {SCHEMA_VERSION}"
        logger.error("%s — refusing to migrate backwards", state["error"])
        return {"ok": False, "version": version, "target": SCHEMA_VERSION, "backwards": True}

    if version == SCHEMA_VERSION:
        state["to_version"] = version
        return {"ok": True, "version": version, "migrated": []}

    if _integrity(engine) != "ok":
        state["error"] = "database failed integrity_check before migration"
        state["read_only"] = True
        logger.error(state["error"])
        return {"ok": False, "version": version, "corrupt": True}

    backup = _backup_file(engine, db_path)
    state["backup"] = backup
    applied: list[int] = []
    try:
        for target in sorted(v for v in MIGRATIONS if version < v <= SCHEMA_VERSION):
            with engine.begin() as conn:
                MIGRATIONS[target](conn)
            _set_version(engine, target)
            applied.append(target)
            logger.info("applied schema step %s", target)
        if _integrity(engine) != "ok":
            raise RuntimeError("integrity_check failed after migration")
    except Exception as exc:  # noqa: BLE001
        logger.exception("schema migration failed; restoring %s", backup)
        _restore(db_path, backup, engine)
        state["read_only"] = True
        state["error"] = str(exc)
        raise
    state["to_version"] = SCHEMA_VERSION
    return {"ok": True, "version": SCHEMA_VERSION, "migrated": applied, "backup": backup}
