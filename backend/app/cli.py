"""python -m app.cli backup|restore|inspect"""
import argparse
import getpass
import os
import shutil
import sqlite3
import sys
import tarfile
import tempfile
from datetime import datetime
from pathlib import Path

from .config import get_settings


def backup(dest: str) -> Path:
    """A consistent copy even while the app is running (SQLite online backup)."""
    s = get_settings()
    out = Path(dest)
    out.mkdir(parents=True, exist_ok=True)
    target = out / f"expenses-{datetime.now():%Y%m%d-%H%M%S}.tar.gz"
    with tempfile.TemporaryDirectory(dir=out) as tmp:
        copy = Path(tmp) / "expenses.sqlite3"
        src, dst = sqlite3.connect(s.db_path), sqlite3.connect(copy)
        with dst:
            src.backup(dst)
        ok = dst.execute("PRAGMA integrity_check").fetchone()[0]
        src.close()
        dst.close()
        if ok != "ok":
            raise SystemExit(f"Backup failed its integrity check: {ok}")
        part = Path(tmp) / "backup.tar.gz"
        with tarfile.open(part, "w:gz") as tar:
            tar.add(copy, "expenses.sqlite3")
            tar.add(s.files_dir, "originals")
        part.chmod(0o600)
        os.replace(part, target)
    return target


def restore(archive: str, yes: bool):
    """Run with the app stopped. The current data is moved aside, not deleted."""
    s = get_settings()
    if not yes:
        raise SystemExit("Stop the app first, then add --yes. Current data will be moved aside.")
    with tempfile.TemporaryDirectory(dir=s.data_dir) as tmp:
        with tarfile.open(archive) as tar:
            tar.extractall(tmp, filter="data")
        new = Path(tmp) / "expenses.sqlite3"
        if not new.exists() or sqlite3.connect(new).execute("PRAGMA integrity_check").fetchone()[0] != "ok":
            raise SystemExit("This archive does not hold a valid backup.")
        aside = s.data_dir / f"before-restore-{datetime.now():%Y%m%d-%H%M%S}"
        aside.mkdir()
        for p in (s.db_path, Path(f"{s.db_path}-wal"), Path(f"{s.db_path}-shm"), s.files_dir):
            if p.exists():
                shutil.move(str(p), aside / p.name)
        shutil.move(str(new), s.db_path)
        shutil.move(str(Path(tmp) / "originals"), s.files_dir)
    print(f"Restored. Previous data is in {aside}")


def main(argv=None):
    p = argparse.ArgumentParser(prog="python -m app.cli")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("backup").add_argument("--dest", default=str(get_settings().data_dir / "backups"))
    r = sub.add_parser("restore")
    r.add_argument("archive")
    r.add_argument("--yes", action="store_true")
    i = sub.add_parser("inspect", help="print a PDF's layout with its contents masked; reads stdin when file is -")
    i.add_argument("file")
    i.add_argument("--password", action="store_true", help="ask for the PDF password")
    a = p.parse_args(argv)
    if a.cmd == "backup":
        print(backup(a.dest))
    elif a.cmd == "restore":
        restore(a.archive, a.yes)
    else:
        from .ingest.pdf.parser import inspect
        pw = getpass.getpass("PDF password: ") if a.password else os.environ.get("PDF_PASSWORD", "")
        data = sys.stdin.buffer.read() if a.file == "-" else Path(a.file).read_bytes()
        print(inspect(data, [pw]))


if __name__ == "__main__":
    main()
