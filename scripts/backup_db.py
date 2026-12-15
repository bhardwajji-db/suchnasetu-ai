"""Safe online SQLite backup utility for SuchnaSetu AI (WAL-compatible)."""

from __future__ import annotations

import argparse
import sqlite3
import time
from pathlib import Path


def backup_sqlite(source_path: Path, backup_dir: Path) -> Path:
    if not source_path.is_file():
        raise FileNotFoundError(f"Source database not found: {source_path}")
    backup_dir.mkdir(parents=True, exist_ok=True)
    ts = time.strftime("%Y%m%d_%H%M%S", time.gmtime())
    dest_path = backup_dir / f"{source_path.stem}_{ts}.db"

    src = sqlite3.connect(str(source_path), timeout=30.0)
    dst = sqlite3.connect(str(dest_path), timeout=30.0)
    try:
        src.backup(dst)
        dst.commit()
        check = dst.execute("PRAGMA integrity_check").fetchone()[0]
        if check != "ok":
            raise RuntimeError(f"Backup integrity check failed: {check}")
    finally:
        dst.close()
        src.close()
    return dest_path


def main() -> None:
    parser = argparse.ArgumentParser(description="Create a verified online SQLite backup.")
    parser.add_argument("--source", default="data/suchnasetu.db", help="Source SQLite DB path")
    parser.add_argument("--dest-dir", default="data/backups", help="Backup output directory")
    args = parser.parse_args()
    out = backup_sqlite(Path(args.source), Path(args.dest_dir))
    print(f"BACKUP_VERIFIED: {out} ({out.stat().st_size} bytes)")


if __name__ == "__main__":
    main()
