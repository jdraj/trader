"""The Brain: market data collected every night in a private GitHub repository, copied to this computer and asked with SQL.

Optional. Without a key, with a bad one or offline, the rest of the app works as usual and the last copy stays usable.
"""
import hashlib
import json
import logging
import re
import shutil
import threading
import time

import httpx

from . import db, keys
from .errors import TraderError

log = logging.getLogger("trader.brain")
API = "https://api.github.com"
REPO = "jdraj/trader-brain"
KEY = "brain"
SCHEMA = 1  # the newest format this version can read
EVERY = 3600
MAX_BYTES = 1_000_000_000
MAX_ROWS = 100
MAX_CHARS = 12_000  # about 3,000 to 4,000 tokens
NAME = re.compile(r"[a-z0-9_]+\.(parquet|json)")

_sync = threading.Lock()  # one download at a time
_files = threading.Lock()  # files aren't swapped while a question is reading them; Windows wouldn't allow it either


def folder():
    return db.DATA_DIR / "brain"


def _read(name: str) -> dict:
    try:
        return json.loads((folder() / name).read_text("utf-8"))
    except (OSError, ValueError):
        return {}


def ready() -> bool:
    return bool(_read("manifest.json").get("tables"))


def version() -> float | None:
    """Changes whenever new data arrives."""
    return _read("manifest.json").get("last_run", {}).get("time")


def status() -> dict:
    m = _read("manifest.json")
    return {"connected": bool(keys.get(KEY)), "stored_in": keys.where(KEY), "repo": REPO, "ready": bool(m.get("tables")), "checking": _sync.locked(),
            "updated": m.get("last_run", {}).get("time"), "problems": m.get("last_run", {}).get("problems", {}), "message": db.get_setting("brain_message"),
            "tables": [{"name": k, "rows": t["rows"], "updated": t["updated"]} for k, t in m.get("tables", {}).items()]}


def _request(client: httpx.Client, token: str, url: str, accept: str):
    return client.build_request("GET", url, headers={"Authorization": f"Bearer {token}", "Accept": accept, "X-GitHub-Api-Version": "2022-11-28"})


def _refused(code: int) -> TraderError:
    if code == 401:
        return TraderError("GitHub didn't accept the key. It may have expired, so create a new one.")
    if code == 404:
        return TraderError(f"The key can't see {REPO}, or its first refresh hasn't finished. Check that the key covers that repository, with Contents set to Read-only.")
    return TraderError(f"GitHub refused the request ({code}). Trader will try again later.")


def _assets(client: httpx.Client, token: str) -> dict[str, dict]:
    r = client.send(_request(client, token, f"{API}/repos/{REPO}/releases/tags/data", "application/vnd.github+json"))
    if r.status_code != 200:
        raise _refused(r.status_code)
    return {a["name"]: a for a in r.json()["assets"] if NAME.fullmatch(a["name"]) and a.get("state", "uploaded") == "uploaded"}


def _download(client: httpx.Client, token: str, asset: dict, to) -> None:
    request = _request(client, token, f"{API}/repos/{REPO}/releases/assets/{asset['id']}", "application/octet-stream")
    digest, size = hashlib.sha256(), 0
    for _ in range(4):
        r = client.send(request, stream=True)
        try:
            if r.is_redirect:  # GitHub hands files over from another address, which must not see the key
                request = client.build_request("GET", r.headers["location"])
                continue
            if r.status_code != 200:
                raise _refused(r.status_code)
            with open(to, "wb") as f:
                for chunk in r.iter_bytes():
                    size += len(chunk)
                    if size > asset["size"]:
                        break
                    digest.update(chunk)
                    f.write(chunk)
        finally:
            r.close()
        expected = asset.get("digest")
        if size != asset["size"] or (expected and expected != f"sha256:{digest.hexdigest()}"):
            raise TraderError(f"{asset['name']} didn't arrive complete. Trader will try again later.")
        return
    raise TraderError("GitHub redirected too many times.")


def check(token: str) -> None:
    """Raises if the key can't read the Brain."""
    try:
        with httpx.Client(timeout=30) as client:
            _assets(client, token)
    except httpx.HTTPError as e:
        raise TraderError("Couldn't reach GitHub. Check your internet connection.") from e


def sync() -> bool:
    """Copies what changed. Everything is downloaded and checked before any file is replaced. Returns whether something was new."""
    token = keys.get(KEY)
    if not token:
        raise TraderError("Add a GitHub key in Settings to use the Brain.")
    with _sync:
        new = db.DATA_DIR / "brain-new"
        try:
            with httpx.Client(timeout=60) as client:
                assets = _assets(client, token)
                if "manifest.json" not in assets:
                    raise TraderError("The Brain is being refreshed right now. Trader will try again later.")
                have = _read("have.json")
                changed = [a for n, a in assets.items() if have.get(n) != a["id"] or not (folder() / n).exists()]
                if not changed:
                    return False
                shutil.rmtree(new, ignore_errors=True)
                new.mkdir(parents=True)
                _download(client, token, assets["manifest.json"], new / "manifest.json")
                manifest = json.loads((new / "manifest.json").read_text("utf-8"))
                if manifest.get("schema", 1) > SCHEMA:
                    raise TraderError("The Brain uses a newer format. Update Trader to get new data. The last copy still works.")
                wanted = {f"{t}.parquet": about["bytes"] for t, about in manifest["tables"].items()}
                if any(not NAME.fullmatch(n) for n in wanted) or sum(wanted.values()) > MAX_BYTES:
                    raise TraderError("The Brain's list of files isn't one Trader accepts.")
                if any(n not in assets or assets[n]["size"] != size for n, size in wanted.items()):
                    raise TraderError("The Brain is being refreshed right now. Trader will try again later.")
                keep = [*wanted, *(["brief.json"] if "brief.json" in assets else [])]
                if shutil.disk_usage(new).free < 2 * sum(wanted.values()):
                    raise TraderError("There isn't enough free disk space for the Brain.")
                for a in changed:
                    if a["name"] in keep:
                        _download(client, token, a, new / a["name"])
        except httpx.HTTPError as e:
            raise TraderError("Couldn't reach GitHub. Trader will try again later.") from e
        except (KeyError, TypeError, ValueError) as e:
            raise TraderError("The Brain sent something Trader can't read.") from e
        with _files:
            for name in keep:
                if not (new / name).exists():  # unchanged, so reuse the copy that is here
                    shutil.copy2(folder() / name, new / name)
            (new / "have.json").write_text(json.dumps({n: assets[n]["id"] for n in [*keep, "manifest.json"]}), "utf-8")
            old = db.DATA_DIR / "brain-old"
            shutil.rmtree(old, ignore_errors=True)
            if folder().exists():
                folder().replace(old)
            new.replace(folder())
        shutil.rmtree(old, ignore_errors=True)
        return True


def refresh() -> dict:
    """Checks now and remembers what went wrong, if anything."""
    try:
        sync()
        message = None
    except TraderError as e:
        message = str(e)
    db.set_setting("brain_message", message)
    db.set_setting("brain_checked", time.time())
    return status()


def tick() -> None:
    if keys.get(KEY) and time.time() - (db.get_setting("brain_checked") or 0) > EVERY:
        refresh()


def connect(token: str) -> None:
    check(token)
    keys.save(KEY, token)
    db.set_setting("brain_message", None)
    db.set_setting("brain_checked", 0)
    threading.Thread(target=refresh, name="brain", daemon=True).start()


def disconnect() -> None:
    """Forgets the key and deletes the copy."""
    keys.remove(KEY)
    db.set_setting("brain_message", None)
    with _sync, _files:
        shutil.rmtree(folder(), ignore_errors=True)


# ---- Reading ----

def _need() -> dict:
    m = _read("manifest.json")
    if not m.get("tables"):
        raise TraderError("The Brain has no data here yet. " + ("It is still downloading." if keys.get(KEY) else "The user can connect it in Settings."))
    return m


def brief() -> dict:
    _need()
    return _read("brief.json")


def tables() -> list[dict]:
    return [{"table": n, "about": t["about"], "rows": t["rows"], "columns": [c for c, _ in t["columns"]]} for n, t in _need()["tables"].items()]


def _plain(v):
    if isinstance(v, float):
        return float(f"{v:.5g}") if abs(v) < float("inf") else None
    return v if v is None or isinstance(v, (bool, int, str)) else str(v)


def query(sql: str, values: dict | None = None, limit: int = 1000, seconds: float = 15) -> tuple[list[str], list[tuple]]:
    """Runs one SELECT over the tables. It can read the Brain's files and nothing else on the computer."""
    import duckdb

    m = _need()
    with _files, duckdb.connect(config={"threads": 4, "memory_limit": "1GB"}) as con:
        try:
            con.execute("SET allowed_directories=[$dir]", {"dir": str(folder().resolve())})
            con.execute("SET enable_external_access=false")
            for name in m["tables"]:
                file = str((folder() / f"{name}.parquet").resolve()).replace("'", "''")
                con.execute(f'CREATE VIEW "{name}" AS SELECT * FROM read_parquet(\'{file}\')')
            con.execute("SET lock_configuration=true")
            statements = con.extract_statements(sql)
        except duckdb.Error as e:
            raise TraderError(f"That question couldn't be read: {e}") from e
        if len(statements) != 1 or statements[0].type != duckdb.StatementType.SELECT:
            raise TraderError("Ask with one SELECT statement.")
        timer = threading.Timer(seconds, con.interrupt)
        timer.start()
        try:
            cursor = con.execute(statements[0], values) if values else con.execute(statements[0])
            return [c[0] for c in cursor.description], cursor.fetchmany(limit)
        except duckdb.InterruptException as e:
            raise TraderError(f"That took longer than {seconds:g} seconds. Ask about fewer symbols or a shorter period.") from e
        except duckdb.Error as e:
            raise TraderError(str(e)) from e
        finally:
            timer.cancel()


def ask(sql: str, limit: int = 50) -> dict:
    """A small answer for the assistant, cut to fit so it never uses many tokens."""
    limit = max(1, min(limit, MAX_ROWS))
    columns, found = query(sql, limit=limit + 1)
    rows, size = [], 0
    for r in found[:limit]:
        r = [_plain(v) for v in r]
        size += len(json.dumps(r))
        if size > MAX_CHARS:
            break
        rows.append(r)
    return {"columns": columns, "rows": rows, "more_rows": len(rows) < len(found)}
