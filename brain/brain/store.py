"""Where the data lives: one Parquet file per table, a manifest saying what each holds, and read-only questions over them."""
import json
import os
import threading
import time
from pathlib import Path

import duckdb
import pandas as pd

DATA = Path(os.environ.get("BRAIN_DATA_DIR", Path(__file__).resolve().parent.parent / "data"))
MAX_ROWS = 100
MAX_CHARS = 12_000  # about 3,000 to 4,000 tokens


class BrainError(Exception):
    """A problem worth showing to the user as it is."""


def path(table: str) -> Path:
    return DATA / f"{table}.parquet"


def manifest() -> dict:
    file = DATA / "manifest.json"
    return json.loads(file.read_text()) if file.exists() else {"tables": {}}


def _write_json(file: Path, value) -> None:
    part = file.with_suffix(".part")
    part.write_text(json.dumps(value, indent=1, allow_nan=False))
    part.replace(file)


def save(table: str, frame: pd.DataFrame, about: str, source: str) -> None:
    """Replaces a table. The old file stays until the new one is complete."""
    if frame.empty:
        raise BrainError(f"{table}: the source returned nothing, so the previous data was kept.")
    DATA.mkdir(parents=True, exist_ok=True)
    part = path(table).with_suffix(".part")
    with duckdb.connect() as con:
        con.register("frame", frame)
        con.execute(f"COPY frame TO '{str(part).replace(chr(39), chr(39) * 2)}' (FORMAT parquet, COMPRESSION zstd)")
        columns = [[name, kind] for name, kind, *_ in con.execute("DESCRIBE frame").fetchall()]
    part.replace(path(table))
    m = manifest()
    m["tables"][table] = {"about": about, "source": source, "rows": len(frame), "updated": time.time(), "columns": columns,
                          "bytes": path(table).stat().st_size}
    _write_json(DATA / "manifest.json", m)


def load(table: str) -> pd.DataFrame | None:
    if not path(table).exists():
        return None
    with duckdb.connect() as con:
        return con.read_parquet(str(path(table))).df()


def note_run(problems: dict[str, str]) -> None:
    m = manifest()
    m["last_run"] = {"time": time.time(), "problems": problems}
    _write_json(DATA / "manifest.json", m)


def _open() -> duckdb.DuckDBPyConnection:
    """A connection that can read the Brain's own files and nothing else."""
    con = duckdb.connect(config={"threads": 4, "memory_limit": "1GB"})
    con.execute("SET allowed_directories=[$dir]", {"dir": str(DATA.resolve())})
    con.execute("SET enable_external_access=false")
    for table in manifest()["tables"]:
        file = str(path(table).resolve()).replace("'", "''")
        con.execute(f"CREATE VIEW {table} AS SELECT * FROM read_parquet('{file}')")
    con.execute("SET lock_configuration=true")
    return con


def ask(sql: str, limit: int = 50, seconds: float = 15) -> dict:
    """Runs one SELECT and returns a small table, cut to fit so an answer never floods the AI."""
    limit = max(1, min(int(limit), MAX_ROWS))
    with _open() as con:
        try:
            statements = con.extract_statements(sql)
        except duckdb.Error as e:
            raise BrainError(f"That question couldn't be read: {e}") from e
        if len(statements) != 1 or statements[0].type != duckdb.StatementType.SELECT:
            raise BrainError("Ask with one SELECT statement. The Brain can't be changed from here.")
        timer = threading.Timer(seconds, con.interrupt)
        timer.start()
        try:
            cursor = con.execute(statements[0])
            columns = [c[0] for c in cursor.description]
            found = cursor.fetchmany(limit + 1)
        except duckdb.InterruptException as e:
            raise BrainError(f"That took longer than {seconds:g} seconds. Ask for fewer symbols or a shorter period.") from e
        except duckdb.Error as e:
            raise BrainError(str(e)) from e
        finally:
            timer.cancel()
    rows, size = [], 0
    for row in found[:limit]:
        row = [_plain(v) for v in row]
        size += len(json.dumps(row))
        if size > MAX_CHARS:
            break
        rows.append(row)
    return {"columns": columns, "rows": rows, "more_rows": len(rows) < len(found)}


def _plain(v):
    if isinstance(v, float):
        return float(f"{v:.5g}") if abs(v) < float("inf") else None
    return v if v is None or isinstance(v, (bool, int, str)) else str(v)


def catalog() -> str:
    """What the AI needs to know to ask questions, as short text."""
    lines = []
    for name, t in manifest()["tables"].items():
        lines.append(f"{name} ({t['rows']} rows): {t['about']}\n  " + ", ".join(c for c, _ in t["columns"]))
    return "\n".join(lines)
