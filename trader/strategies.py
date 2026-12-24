"""Saved strategies. Python code written by the AI can't run until the user approves that exact code."""
import json

from pydantic import ValidationError

from . import db
from .errors import TraderError
from .strategy import Strategy


def explain(e: ValidationError) -> str:
    parts = []
    for item in e.errors()[:4]:
        where = " > ".join(str(x) for x in item["loc"])
        parts.append((f"{where}: " if where else "") + item["msg"].removeprefix("Value error, "))
    return "; ".join(parts)


def parse(spec: dict) -> Strategy:
    try:
        return Strategy.model_validate(spec)
    except ValidationError as e:
        raise TraderError(f"The strategy isn't complete. {explain(e)}") from e


def _out(r: dict) -> dict:
    spec = json.loads(r["spec"])
    return {"id": r["id"], "name": r["name"], "author": r["author"], "updated": r["updated"], "spec": spec,
            "needs_approval": spec["kind"] == "python" and spec["code"] != r["approved_code"]}


def all_strategies() -> list[dict]:
    return [_out(r) for r in db.rows("SELECT * FROM strategies ORDER BY updated DESC")]


def get(strategy_id: int) -> dict:
    r = db.row("SELECT * FROM strategies WHERE id=?", (strategy_id,))
    if not r:
        raise TraderError("That strategy doesn't exist.")
    return _out(r)


def save(name: str, spec: Strategy, author: str, strategy_id: int | None = None) -> dict:
    name = name.strip()
    if not name or len(name) > 100:
        raise TraderError("Give the strategy a name of up to 100 characters.")
    body = spec.model_dump_json()
    # Code the user saves from the editor is theirs; the AI's stays unapproved.
    approved = spec.code if author == "you" and spec.kind == "python" else None
    if strategy_id is None:
        strategy_id = db.run("INSERT INTO strategies(name,spec,author,approved_code,updated) VALUES(?,?,?,?,?)",
                             (name, body, author, approved, db.now()))
    else:
        get(strategy_id)
        db.run("UPDATE strategies SET name=?, spec=?, author=?, approved_code=COALESCE(?,approved_code), updated=? WHERE id=?",
               (name, body, author, approved, db.now(), strategy_id))
    return get(strategy_id)


def delete(strategy_id: int) -> None:
    get(strategy_id)
    db.run("DELETE FROM strategies WHERE id=?", (strategy_id,))


def runnable(strategy_id: int) -> tuple[str, Strategy]:
    s = get(strategy_id)
    if s["needs_approval"]:
        raise TraderError(f"\"{s['name']}\" contains Python code written by the AI. Open it in Strategies, read the code, "
                          "then save it to approve it.")
    return s["name"], parse(s["spec"])
