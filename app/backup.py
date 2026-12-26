"""Backups: every table as JSON, gzipped. Works the same on PostgreSQL and SQLite.

Nightly, the scheduler saves one to DATA_DIR/backups (the last 14 are kept) and,
if Telegram is connected, sends it to the private chat as well.
Restore into an empty or existing database with:  python -m scripts.restore_backup FILE
"""

import gzip
import json
import logging
from datetime import date, datetime, time
from pathlib import Path

from sqlalchemy import Date, Time, delete, select, text
from sqlalchemy.orm import Session

from app import config, prefs
from app.db import UTCDateTime, utcnow
from app.models import (
    AICall,
    AssistantMessage,
    Attempt,
    Block,
    Counter,
    Day,
    Event,
    ExerciseProgress,
    JournalEntry,
    Pref,
    Routine,
    RoutineCheck,
    Task,
    TemplateBlock,
    WeekReview,
)

log = logging.getLogger(__name__)
FORMAT = 1
KEEP = 14
# Parents before children, so a restore never breaks a foreign key.
MODELS = [
    Pref, TemplateBlock, Day, Block, Task, Routine, RoutineCheck, ExerciseProgress, Attempt, Counter,
    AICall, WeekReview, Event, JournalEntry, AssistantMessage,
]


def _encode(value):
    if isinstance(value, (datetime, date, time)):
        return value.isoformat()
    return value


def _decode(column, value):
    if value is None:
        return None
    if isinstance(column.type, UTCDateTime):
        return datetime.fromisoformat(value)
    if isinstance(column.type, Date):
        return date.fromisoformat(value)
    if isinstance(column.type, Time):
        return time.fromisoformat(value)
    return value


def export_data(db: Session) -> dict:
    tables = {}
    for model in MODELS:
        columns = model.__table__.columns
        rows = []
        for obj in db.scalars(select(model)):
            if model is Pref and obj.key in prefs.SECRET_KEYS:
                continue
            rows.append({c.key: _encode(getattr(obj, c.key)) for c in columns})
        tables[model.__tablename__] = rows
    return {
        "format": FORMAT,
        "created_at": utcnow().isoformat(),
        "version": config.settings.version,
        "tables": tables,
    }


def restore_data(db: Session, data: dict) -> dict[str, int]:
    """Replace everything in the backed-up tables with the backup's rows."""
    if data.get("format") != FORMAT:
        raise ValueError("Unknown backup format")
    keep_secrets = {p.key: p.value for p in db.scalars(select(Pref)) if p.key in prefs.SECRET_KEYS}
    for model in reversed(MODELS):
        db.execute(delete(model))
    counts = {}
    for model in MODELS:
        columns = {c.key: c for c in model.__table__.columns}
        rows = data["tables"].get(model.__tablename__, [])
        for row in rows:
            db.add(model(**{k: _decode(columns[k], v) for k, v in row.items() if k in columns}))
        db.flush()
        counts[model.__tablename__] = len(rows)
    for key, value in keep_secrets.items():
        db.merge(Pref(key=key, value=value))
    db.commit()
    _reset_sequences(db)
    return counts


def _reset_sequences(db: Session) -> None:
    """PostgreSQL only: make new ids continue after the restored ones."""
    if db.get_bind().dialect.name != "postgresql":
        return
    for model in MODELS:
        table = model.__tablename__
        if "id" in model.__table__.columns:
            db.execute(
                text(
                    f"SELECT setval(pg_get_serial_sequence('{table}', 'id'), "
                    f"COALESCE((SELECT MAX(id) FROM {table}), 1))"
                )
            )
    db.commit()


def make_backup(db: Session) -> tuple[str, bytes]:
    data = json.dumps(export_data(db), ensure_ascii=False, separators=(",", ":")).encode()
    stamp = datetime.now(config.settings.timezone).strftime("%Y-%m-%d_%H%M")
    return f"samori-planner_{stamp}.json.gz", gzip.compress(data, mtime=0)


def save_local(filename: str, content: bytes) -> Path:
    folder = config.settings.backup_dir
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / filename
    path.write_bytes(content)
    for old in sorted(folder.glob("samori-planner_*.json.gz"))[:-KEEP]:
        old.unlink()
    return path


def list_local() -> list[Path]:
    folder = config.settings.backup_dir
    if not folder.exists():
        return []
    return sorted(folder.glob("samori-planner_*.json.gz"), reverse=True)


def read_backup(content: bytes) -> dict:
    return json.loads(gzip.decompress(content))
