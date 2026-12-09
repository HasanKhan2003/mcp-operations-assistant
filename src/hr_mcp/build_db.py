"""Build the SQLite HR database from the MySQL "employees" sample dumps.

Usage::

    uv run hr-build-db                 # download dumps if missing, then build data/hr.db
    uv run hr-build-db --force         # rebuild even if data/hr.db exists

Steps:

1. Download the eight ``load_*.dump`` files from a pinned commit of
   github.com/datacharmer/test_db into ``data/raw/`` and check each file's
   SHA-256, so every build starts from the same bytes.
2. Check that every line of each dump is a plain ``INSERT INTO `<table>```
   statement for the expected table. The dumps are downloaded files, so they
   are not executed until they pass this check.
3. Load them into a new database file, add indexes, and check row counts
   and foreign keys against the published figures, and that no employee has
   two departments, titles or salaries on the same date.
4. Write the ``meta`` facts and move the finished file into place. A failed
   build never leaves a half-built ``hr.db`` behind.
"""

from __future__ import annotations

import argparse
import hashlib
import os
import re
import sqlite3
import sys
import urllib.request
from datetime import UTC, datetime
from pathlib import Path

from hr_mcp.schema import CURRENT_MARKER, SOURCE_TABLES, create_indexes, create_tables

SOURCE_COMMIT = "56a76a99ec409d70764319a97fa426f7ecaa1ffe"
SOURCE_URL = f"https://raw.githubusercontent.com/datacharmer/test_db/{SOURCE_COMMIT}"
SOURCE_REPO = "https://github.com/datacharmer/test_db"
SOURCE_LICENSE = "CC BY-SA 3.0"

# Dump file -> (table it fills, SHA-256 of the file at SOURCE_COMMIT).
# Order matters: parents are loaded before the tables that reference them.
DUMPS: dict[str, tuple[str, str]] = {
    "load_departments.dump": ("departments", "2271cfef20852e395ec72ce269a119b2c799a973a9277c971409ea53d5a17cfa"),
    "load_employees.dump": ("employees", "ba004ebc5fcdad59544fd8ced262d1793ca02c7936c5d7668a355c6a683d6fa8"),
    "load_dept_emp.dump": ("dept_emp", "52cc6dbc1b139254533264bd5d44a6012377f34ecf1eef693ddfb349aeb40ed6"),
    "load_dept_manager.dump": ("dept_manager", "d9cff691f09f2399f5490e435deb8c932946246aaf483b8f1cbef0bc556aa1dc"),
    "load_titles.dump": ("titles", "dcd382989c46719e1e216ffef4919483f0f71d52da517c37c22d39cdaf9bc044"),
    "load_salaries1.dump": ("salaries", "aa485ea7b1553f1660d6db5a93e9ede0a0c182cb923f9471a39594f7ca967c5b"),
    "load_salaries2.dump": ("salaries", "cad589bff736cb575358d7806e4e4a13e28a2e9c714c2fb51fbe4db74a5706fa"),
    "load_salaries3.dump": ("salaries", "75fc473d2472341fbfd635d6f4853c63645051829a9c7a1a18ee819fe5816f45"),
}

# Row counts published in the source repository's README.
EXPECTED_COUNTS = {
    "employees": 300_024,
    "departments": 9,
    "dept_manager": 24,
    "dept_emp": 331_603,
    "titles": 443_308,
    "salaries": 2_844_047,
}

DEFAULT_RAW_DIR = Path("data/raw")
DEFAULT_OUT = Path("data/hr.db")


class BuildError(Exception):
    """Raised when the build cannot produce a correct database."""


def sha256_of(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def download_dumps(raw_dir: Path) -> None:
    """Download any missing dump file and check every file's checksum."""
    raw_dir.mkdir(parents=True, exist_ok=True)
    for name, (_, expected_sha) in DUMPS.items():
        path = raw_dir / name
        if not path.exists():
            print(f"  downloading {name} ...", flush=True)
            tmp = path.with_suffix(".part")
            urllib.request.urlretrieve(f"{SOURCE_URL}/{name}", tmp)
            tmp.replace(path)
        actual = sha256_of(path)
        if actual != expected_sha:
            raise BuildError(
                f"{name}: checksum mismatch (expected {expected_sha[:12]}..., got {actual[:12]}...). "
                f"Delete {path} and run again."
            )


# One row of values: numbers or quoted strings, separated by commas, ending in
# "," (more rows follow) or ";" (end of the INSERT). Nothing else may follow.
_VALUE = r"(?:-?\d+(?:\.\d+)?|NULL|'(?:[^'\\]|''|\\.)*')"
_ROW = re.compile(rf"^\({_VALUE}(?:,{_VALUE})*\)[,;]$")


def check_dump_text(text: str, table: str, name: str) -> None:
    """Allow only INSERT statements into the expected table, one row of values per line."""
    prefix = f"INSERT INTO `{table}` VALUES"
    for number, line in enumerate(text.splitlines(), start=1):
        row = line.strip()
        if row.startswith(prefix):
            # The source uses both layouts: the first row on the INSERT line, or on the next line.
            row = row[len(prefix):].strip()
        if not row:
            continue
        if not _ROW.match(row):
            raise BuildError(f"{name}, line {number}: unexpected content {line.strip()[:60]!r}")


def load_dump(conn: sqlite3.Connection, path: Path, table: str) -> None:
    text = path.read_text(encoding="utf-8")
    check_dump_text(text, table, path.name)
    conn.executescript(f"BEGIN;\n{text}\nCOMMIT;")


def table_counts(conn: sqlite3.Connection) -> dict[str, int]:
    return {t: conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in SOURCE_TABLES}


def overlapping_records(conn: sqlite3.Connection, table: str) -> int:
    """Rows that start before an earlier row for the same employee has ended."""
    sql = f"""
        SELECT COUNT(*) FROM (
            SELECT from_date,
                   MAX(to_date) OVER (PARTITION BY emp_no ORDER BY from_date, to_date
                                      ROWS BETWEEN UNBOUNDED PRECEDING AND 1 PRECEDING) AS earlier_end
            FROM {table})
        WHERE from_date < earlier_end
    """
    return conn.execute(sql).fetchone()[0]


def data_end_date(conn: sqlite3.Connection) -> str:
    """Latest real date in the data: the dataset's 'today'."""
    parts = []
    for table in ("dept_emp", "titles", "salaries", "dept_manager"):
        parts.append(f"SELECT MAX(from_date) FROM {table}")
        parts.append(f"SELECT MAX(to_date) FROM {table} WHERE to_date <> '{CURRENT_MARKER}'")
    parts.append("SELECT MAX(hire_date) FROM employees")
    query = " UNION ALL ".join(parts)
    return max(row[0] for row in conn.execute(query) if row[0])


def build(raw_dir: Path, out: Path, expected_counts: dict[str, int] | None = EXPECTED_COUNTS) -> dict[str, int]:
    """Build ``out`` from the dumps in ``raw_dir``. Returns row counts per table."""
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_name(out.name + ".building")
    tmp.unlink(missing_ok=True)

    conn = sqlite3.connect(tmp)
    try:
        conn.execute("PRAGMA journal_mode = OFF")
        conn.execute("PRAGMA synchronous = OFF")
        create_tables(conn)
        for name, (table, _) in DUMPS.items():
            path = raw_dir / name
            if not path.exists():
                raise BuildError(f"missing {path}")
            print(f"  loading {name} -> {table}", flush=True)
            load_dump(conn, path, table)

        print("  creating indexes", flush=True)
        create_indexes(conn)

        counts = table_counts(conn)
        if expected_counts is not None and counts != expected_counts:
            raise BuildError(f"row counts differ from the published figures: {counts}")

        broken = conn.execute("PRAGMA foreign_key_check").fetchall()
        if broken:
            raise BuildError(f"{len(broken)} rows reference missing records, first: {broken[0]}")

        # The tools rely on each person having at most one department, title and salary on any date.
        for table in ("dept_emp", "titles", "salaries"):
            overlaps = overlapping_records(conn, table)
            if overlaps:
                raise BuildError(f"{table}: {overlaps} records overlap an earlier record for the same employee")

        meta = {
            "data_end_date": data_end_date(conn),
            "current_marker": CURRENT_MARKER,
            "source": SOURCE_REPO,
            "source_commit": SOURCE_COMMIT,
            "license": SOURCE_LICENSE,
            "built_at": datetime.now(UTC).isoformat(timespec="seconds"),
        }
        conn.executemany("INSERT OR REPLACE INTO meta (key, value) VALUES (?, ?)", meta.items())
        conn.commit()
        conn.execute("ANALYZE")
        conn.commit()
    except BaseException:
        conn.close()
        tmp.unlink(missing_ok=True)
        raise
    conn.close()
    os.replace(tmp, out)
    return counts


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--raw-dir", type=Path, default=DEFAULT_RAW_DIR, help="folder for the downloaded dumps")
    parser.add_argument("--out", type=Path, default=Path(os.environ.get("HR_DB_PATH", DEFAULT_OUT)))
    parser.add_argument("--force", action="store_true", help="rebuild even if the database exists")
    parser.add_argument("--no-download", action="store_true", help="use only dumps already in --raw-dir")
    args = parser.parse_args(argv)

    if args.out.exists() and not args.force:
        print(f"{args.out} already exists. Use --force to rebuild.")
        return 0
    try:
        if not args.no_download:
            print(f"Fetching dumps into {args.raw_dir}")
            download_dumps(args.raw_dir)
        print(f"Building {args.out}")
        counts = build(args.raw_dir, args.out)
    except (BuildError, OSError) as exc:
        print(f"Build failed: {exc}", file=sys.stderr)
        return 1
    for table, n in counts.items():
        print(f"  {table:<13}{n:>10,}")
    print("Done.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
