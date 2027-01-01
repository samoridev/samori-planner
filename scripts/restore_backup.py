"""Put a backup back into the database.

    python -m scripts.restore_backup FILE          (asks first)
    python -m scripts.restore_backup FILE --yes    (does not ask)

On the server, the nightly backups are inside the app's container:
    docker exec -it samori-app-app-1 ls /data/backups
    docker exec -it samori-app-app-1 python -m scripts.restore_backup /data/backups/FILE

Everything now in the app is replaced by what is in the file, except the Telegram and AI
keys, which backups never hold. A backup of the present state is saved first.
"""

import argparse
import sys
from pathlib import Path

from app import backup, clock, config, db


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Restore a backup of the daily planner.")
    parser.add_argument("file", type=Path)
    parser.add_argument("--yes", action="store_true", help="do not ask before replacing the data")
    args = parser.parse_args(argv)

    try:
        data = backup.read_backup(args.file.read_bytes())
    except (OSError, ValueError, EOFError) as exc:
        print(f"Cannot read this backup: {exc}", file=sys.stderr)
        return 1
    print(f"Backup from {data.get('created_at', '?')}")
    if not args.yes and input("Replace everything in the app with it? Type yes: ").strip().lower() != "yes":
        print("Nothing changed.")
        return 1

    if db._engine is None:
        db.init_engine(config.settings.database_url)
        db.run_migrations()
    with db.SessionLocal() as session:
        clock.load(session)
        name, content = backup.make_backup(session)
        folder = config.settings.backup_dir
        folder.mkdir(parents=True, exist_ok=True)
        before = folder / f"before-restore_{name}"  # its own name, so the nightly clean-up leaves it alone
        before.write_bytes(content)
        print(f"The present state is saved in {before}")
        counts = backup.restore_data(session, data)
    print("Restored: " + ", ".join(f"{table} {n}" for table, n in counts.items() if n))
    return 0


if __name__ == "__main__":
    sys.exit(main())
