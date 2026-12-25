"""Alerts: a price is reached, a share moves a lot in a day, chart rules come true, major news breaks, or a
US company files something important with the SEC.

They are checked in the background while the app runs. After a gap, such as a sleeping computer, price alerts also look at
the minutes that were missed.
"""
import json
import logging
import re
import time
from typing import Literal

import pandas as pd
from pydantic import BaseModel, Field, ValidationError, model_validator

from . import announcements, db, filings, indicators, live, market, news, odds
from .errors import TraderError
from .strategy import Group, Strict, with_group

log = logging.getLogger("trader.alerts")
MOST = 100
KEEP = 60 * 86400


class PriceAlert(Strict):
    kind: Literal["price"] = "price"
    side: Literal["above", "below"]
    value: float = Field(gt=0, allow_inf_nan=False)


class MoveAlert(Strict):
    kind: Literal["move"] = "move"
    percent: float = Field(gt=0, le=100, allow_inf_nan=False)


class RulesAlert(Strict):
    kind: Literal["rules"] = "rules"
    interval: Literal["1m", "5m", "15m", "30m", "1h", "1d", "1wk"] = "1d"
    rules: Group
    wait_for_close: bool = False

    @model_validator(mode="after")
    def some(self):
        if not self.rules.conditions:
            raise ValueError("add at least one rule")
        return self


class NewsAlert(Strict):
    """Stories about a watchlist symbol, stories with certain words, or, with neither, anything several outlets report at once."""
    kind: Literal["news"] = "news"
    words: str = Field("", max_length=100)


class FilingAlert(Strict):
    """Important filings of one US company, or, without a symbol, of every one the user holds or watches."""
    kind: Literal["filing"] = "filing"
    topics: list[Literal["results", "leaders", "deals", "shares", "trouble"]] = Field(default_factory=lambda: list(announcements.TOPICS), min_length=1, max_length=5)


class Spec(BaseModel):
    spec: PriceAlert | MoveAlert | RulesAlert | NewsAlert | FilingAlert = Field(discriminator="kind")


def parse(raw: dict):
    try:
        return Spec.model_validate({"spec": raw}).spec
    except ValidationError as e:
        first = e.errors()[0]
        raise TraderError(f"This alert can't be saved: {first['msg'].removeprefix('Value error, ')} ({' '.join(str(x) for x in first['loc'][2:])}).".replace(" ()", "")) from e


# ---- Describing ----

def _n(v: float) -> str:
    return f"{v:,.2f}" if abs(v) >= 10 else f"{v:,.4g}"


def _operand(o) -> str:
    if o.kind == "number":
        return f"{o.value:,.6g}"
    if o.kind == "price":
        return "the price" if o.field == "close" else "volume" if o.field == "volume" else f"the {o.field}"
    if o.kind == "company":
        from . import company
        return company.RATIOS[o.name][0].lower()
    label, params, outputs = indicators.CATALOG[o.name][1], o.params, indicators.CATALOG[o.name][3]
    numbers = ", ".join(f"{v:g}" for v in params.values() if not isinstance(v, str))
    return " ".join(x for x in (label, numbers, o.output if len(outputs) > 1 else "") if x)


OPS = {"above": "is above", "below": "is below", "crosses_above": "crosses above", "crosses_below": "crosses below"}
BARS = {"1m": "1-minute", "5m": "5-minute", "15m": "15-minute", "30m": "30-minute", "1h": "hourly", "1d": "daily", "1wk": "weekly"}


def describe(spec, symbol: str | None) -> str:
    if spec.kind == "price":
        return f"{symbol} goes {spec.side} {_n(spec.value)}"
    if spec.kind == "move":
        return f"{symbol} moves {spec.percent:g}% or more in a day"
    if spec.kind == "rules":
        said = (" and " if spec.rules.match == "all" else " or ").join(f"{_operand(c.left)} {OPS[c.op]} {_operand(c.right)}" for c in spec.rules.conditions)
        return f"{symbol}: {said}, on the {BARS[spec.interval]} chart"
    if spec.kind == "filing":
        some = [said for k, said in announcements.TOPICS.items() if k in spec.topics]
        return f"Filings by {symbol or 'US companies you hold or watch'}" + ("" if len(some) == len(announcements.TOPICS) else f": {', '.join(some)}")
    if symbol:
        return f"News about {symbol}" + (f" with “{spec.words}”" if spec.words else "")
    return f"News with “{spec.words}”" if spec.words else "Major news"


# ---- Keeping ----

def _row(alert_id: int) -> dict:
    r = db.row("SELECT * FROM alerts WHERE id=?", (alert_id,))
    if not r:
        raise TraderError("That alert doesn't exist any more.")
    return r


HELD = {"move": "It has already moved that much today, so this starts on the next trading day", "rules": "This is already true, so it waits until it turns true again"}


def _show(r: dict) -> dict:
    spec, held = json.loads(r["spec"]), r["active"] and json.loads(r["state"]).get("held")
    return {"id": r["id"], "symbol": r["symbol"], "name": r["name"], "spec": spec, "text": describe(parse(spec), r["symbol"]), "active": bool(r["active"]), "created": r["created"], "fired": r["fired"], "problem": r["problem"],
            "waiting": HELD[spec["kind"]] if held else None}


def listing() -> list[dict]:
    return [_show(r) for r in db.rows("SELECT * FROM alerts ORDER BY active DESC, id DESC")]


def _start(spec, symbol: str | None) -> tuple[dict, str]:
    """What the alert must remember from the start, so that it only reports what happens from now on. Also the full name."""
    now = db.now()
    if spec.kind == "news":
        top = db.row("SELECT MAX(id) AS id FROM news")["id"] or 0
        return {"seen": top, "told": []}, next((w["name"] for w in news.watchlist() if w["symbol"] == symbol), "")
    if spec.kind == "filing":
        if not filings.contact():
            raise TraderError("The SEC asks for a contact email before it shares filings. Add one first.")
        name = ""
        if symbol:
            if symbol not in filings.ciks():
                raise TraderError(f"{symbol} doesn't file with the SEC. Only companies listed in the US do.")
            name = (db.row("SELECT name FROM watchlist WHERE symbol=?", (symbol,)) or {}).get("name") or ""
        return {"seen": db.row("SELECT MAX(id) AS id FROM announcements")["id"] or 0}, name
    interval = spec.interval if spec.kind == "rules" else "1d"
    frame, info = market.candles(symbol, interval)
    live.want([symbol])
    if spec.kind == "price":
        t = live.tick(symbol)
        price = t.price if t else float(frame["close"].iloc[-1])
        if (price >= spec.value) if spec.side == "above" else (price <= spec.value):
            raise TraderError(f"{symbol} is already {'at or above' if spec.side == 'above' else 'at or below'} {_n(spec.value)}. The price is {_n(price)}.")
        return {"checked": now}, info.name
    if spec.kind == "move":
        day, percent = _day_move(symbol)
        return {"day": day, "held": True} if abs(percent) >= spec.percent else {}, info.name
    frame, _ = _rule_frame(spec, symbol, frame)
    on = spec.rules.test(frame)  # also shows now, rather than overnight, if a rule can't work here
    return {"bar": frame.index[-1].timestamp(), "held": True} if len(on) and bool(on.iloc[-1]) else {}, info.name


def save(raw: dict, symbol: str | None = None, alert_id: int | None = None) -> dict:
    spec = parse(raw)
    symbol = market.clean_symbol(symbol) if symbol else None
    if spec.kind == "news":
        spec.words = " ".join(spec.words.split())
        if symbol and not any(w["symbol"] == symbol for w in news.watchlist()):
            raise TraderError(f"Add {symbol} to your watchlist first. Trader follows news about the companies there.")
    elif not symbol and spec.kind != "filing":
        raise TraderError("Choose a symbol for this alert.")
    if alert_id is None and db.row("SELECT COUNT(*) AS n FROM alerts")["n"] >= MOST:
        raise TraderError(f"You have {MOST} alerts. Delete some first.")
    state, name = _start(spec, symbol)
    values = (spec.kind, symbol, name, spec.model_dump_json(), json.dumps(state))
    if alert_id is None:
        alert_id = db.run("INSERT INTO alerts(kind,symbol,name,spec,state,created) VALUES(?,?,?,?,?,?)", (*values, db.now()))
    else:
        _row(alert_id)
        db.run("UPDATE alerts SET kind=?,symbol=?,name=?,spec=?,state=?,active=1,problem=NULL WHERE id=?", (*values, alert_id))
    return _show(_row(alert_id))


def switch(alert_id: int, on: bool) -> dict:
    r = _row(alert_id)
    if on:
        return save(json.loads(r["spec"]), r["symbol"], alert_id)  # starts afresh, not from when it was switched off
    db.run("UPDATE alerts SET active=0 WHERE id=?", (alert_id,))
    return _show(_row(alert_id))


def delete(alert_id: int) -> None:
    db.run("DELETE FROM alerts WHERE id=?", (alert_id,))


# ---- Telling ----

def tell(title: str, text: str, kind: str, symbol: str | None = None, url: str | None = None, alert_id: int | None = None,
         ticket_id: int | None = None) -> None:
    db.run("INSERT INTO alert_events(alert_id,kind,symbol,title,text,url,created,ticket_id) VALUES(?,?,?,?,?,?,?,?)", (alert_id, kind, symbol, title[:120], text[:400], url, db.now(), ticket_id))


def events(limit: int = 100) -> list[dict]:
    return db.rows("SELECT * FROM alert_events ORDER BY id DESC LIMIT ?", (limit,))


def since(event_id: int | None) -> dict:
    """What happened after an event, for the notifications. Without one, only where the list ends now."""
    latest = (db.row("SELECT seq FROM sqlite_sequence WHERE name='alert_events'") or {"seq": 0})["seq"]
    new = [] if event_id is None or event_id >= latest else db.rows("SELECT * FROM alert_events WHERE id>? ORDER BY id DESC LIMIT 20", (event_id,))[::-1]
    return {"latest": latest, "unseen": db.row("SELECT COUNT(*) AS n FROM alert_events WHERE seen=0")["n"], "events": new}


def mark_seen() -> None:
    db.run("UPDATE alert_events SET seen=1 WHERE seen=0")


def clear() -> None:
    """Forgets past ones. The numbering goes on, because the notifications remember where they were."""
    db.run("DELETE FROM alert_events")


# ---- Checking ----

def _day_move(symbol: str) -> tuple[str, float]:
    """The trading day of the newest price, and its change since the close before."""
    frame, info = market.candles(symbol, "1d")
    last, t = frame.index[-1], live.tick(symbol)
    if t and t.time:
        day = pd.Timestamp(t.time, unit="s", tz="UTC").tz_convert(info.timezone).date()
        if day > last.date():
            return day.isoformat(), 100 * (t.price / float(frame["close"].iloc[-1]) - 1)
    if len(frame) < 2:
        return last.date().isoformat(), 0.0
    price = t.price if t else float(frame["close"].iloc[-1])
    return last.date().isoformat(), 100 * (price / float(frame["close"].iloc[-2]) - 1)


def _rule_frame(spec: RulesAlert, symbol: str, frame: pd.DataFrame) -> tuple[pd.DataFrame, bool]:
    closed = market.closed_bars(frame, spec.interval, db.now())
    if spec.wait_for_close:
        frame = closed
    elif len(frame) > len(closed) and (t := live.tick(symbol)):  # the bar that is still forming gets the newest price
        frame = frame.copy()
        i = frame.index[-1]
        frame.loc[i, ["close", "high", "low"]] = [t.price, max(t.price, frame.at[i, "high"]), min(t.price, frame.at[i, "low"])]
    if frame.empty:
        raise TraderError(f"There isn't enough price history for {symbol}.")
    return with_group(spec.rules, frame, symbol, spec.interval), len(frame) > len(closed)


_looked: dict[int, float] = {}  # alert: when a live price was last compared with it
_spans: dict[str, tuple[float, float]] = {}  # symbol: lowest and highest live price since the last round


def _price(a: dict, spec: PriceAlert, state: dict) -> dict | None:
    now, symbol, above, hit, at = db.now(), a["symbol"], spec.side == "above", None, None
    t, watching = live.tick(symbol), now - _looked.get(a["id"], 0) < 60
    if t:
        # The first look leaves the span out, because that can reach back to before the alert was made.
        low, high = _spans.get(symbol, (t.price, t.price)) if watching else (t.price, t.price)
        if (high >= spec.value) if above else (low <= spec.value):
            hit = high if above else low
        _looked[a["id"]] = now
    if hit is None and not (t and watching):  # no live price, or it wasn't watched for a while: go through the minutes since
        if not t and now - state.get("tried", 0) < 60:
            return None
        state["tried"] = now
        frame, _ = market.candles(symbol, "1m")
        new = frame[frame.index >= pd.Timestamp(state["checked"], unit="s", tz="UTC")]
        over = new[new["high"] >= spec.value] if above else new[new["low"] <= spec.value]
        if len(over):
            hit, at = float(over["high" if above else "low"].iloc[0]), over.index[0]
        elif len(new):
            state["checked"] = new.index[-1].timestamp()  # that minute may still be going on, so it's looked at again
    if hit is None:
        return None
    late = at is not None and now - at.timestamp() > 900
    return {"title": f"{symbol} {'went' if late else 'is'} {spec.side} {_n(spec.value)}",
            "text": f"{a['name']} reached {_n(hit)}" + (f" on {at:%d %b at %H:%M}, exchange time." if late else "."), "done": True}


def _move(a: dict, spec: MoveAlert, state: dict) -> dict | None:
    day, percent = _day_move(a["symbol"])
    if day != state.get("day"):
        state.pop("held", None)
    if day == state.get("day") or abs(percent) < spec.percent:
        return None
    state["day"] = day
    when = "today" if day == pd.Timestamp(db.now(), unit="s", tz=market.candles(a["symbol"], "1d")[1].timezone).date().isoformat() else f"on {pd.Timestamp(day):%d %b}"
    return {"title": f"{a['symbol']} {'is' if when == 'today' else 'was'} {'up' if percent > 0 else 'down'} {abs(percent):.1f}% {when}", "text": f"{a['name']} passed the {spec.percent:g}% you asked about."}


def _rules(a: dict, spec: RulesAlert, state: dict) -> dict | None:
    frame, forming = _rule_frame(spec, a["symbol"], market.candles(a["symbol"], spec.interval)[0])
    on, last = spec.rules.test(frame), frame.index[-1].timestamp()
    if not bool(on.iloc[-1]):
        state.pop("held", None)
        return None
    before = state.get("bar")
    state["bar"] = last
    if before == last or (len(on) > 1 and bool(on.iloc[-2])):  # told already, or it has been true for a while
        return None
    said = describe(spec, a["symbol"]).split(": ", 1)[1]
    return {"title": f"{a['symbol']}: your chart alert", "text": f"{said[0].upper()}{said[1:]}. The price is {_n(float(frame['close'].iloc[-1]))}." + (" This bar hasn't closed yet, so it can still change." if forming else "")}


COMMON = set("about after again against amid among another back been before being could deal does down first from have here into just latest live making more most much news over plans report "
             "reports said says shares since still stock stocks than that their them then there these they this today update video week what when where which while will with would year years your".split())


def words(title: str) -> set[str]:
    return {w.removesuffix("s") for w in re.findall(r"[a-z][a-z'-]{3,}|\d{2,}", title.lower().replace("’", "'")) if w not in COMMON}


def alike(a: set[str], b: set[str]) -> bool:
    return len(a & b) >= 3 and len(a & b) >= 0.5 * min(len(a), len(b))


def _outlet(n: dict) -> str:
    return re.sub(r"\s(business|world|news|online|malaysia)$", "", n["publisher"].lower())


CENTRAL_BANK = re.compile(r"\bFOMC statement\b|\bemergency\b.*\b(rate|lending|facility)\b", re.I)


def major(stories: list[dict], seen: int) -> list[dict]:
    """New stories that at least three outlets report within half a day, and rate decisions from the US central bank."""
    now = db.now()
    pool = [(n, words(n["title"])) for n in stories if n["kind"] in ("markets", "world", "official", "company") and now - n["published"] < 12 * 3600]
    out = []
    for n, said in pool:
        if n["id"] <= seen:
            continue
        outlets = {_outlet(m) for m, other in pool if m is n or alike(said, other)}
        if len(outlets) >= 3 or (n["kind"] == "official" and CENTRAL_BANK.search(n["title"])):
            out.append({**n, "words": said, "outlets": len(outlets)})
    return sorted(out, key=lambda n: -n["outlets"])


def _news(a: dict, spec: NewsAlert, state: dict) -> list[dict]:
    now, top = db.now(), db.row("SELECT MAX(id) AS id FROM news")["id"] or 0
    if top <= state["seen"]:
        return _odds(state, now) if not (a["symbol"] or spec.words) else []
    state["told"] = [t for t in state["told"] if now - t["at"] < 2 * 86400]
    if a["symbol"] or spec.words:
        found = [n for n in news.search(spec.words, None, a["symbol"], hours=24, limit=100) if n["id"] > state["seen"] and n["published"] > a["created"]]
        out = []
        if found:
            title = f"News about {a['symbol']}" if a["symbol"] else f"News: {spec.words}"
            out.append({"title": title, "text": found[0]["title"] + (f" And {len(found) - 1} more." if len(found) > 1 else ""), "url": found[0]["url"]})
    else:
        out = []
        for n in major(news.search(hours=12, limit=1500), state["seen"]):
            if n["published"] < a["created"] or any(alike(n["words"], set(t["words"])) for t in state["told"]):
                continue
            state["told"].append({"at": now, "words": sorted(n["words"])})
            if len(out) < 3:
                out.append({"title": "Major news", "text": n["title"] + (f" Reported by {n['outlets']} outlets." if n["outlets"] > 1 else f" {n['publisher']}."), "url": n["url"]})
        out += _odds(state, now)
    state["seen"] = top
    return out


def _odds(state: dict, now: float) -> list[dict]:
    """Betting odds that jump say that something happened, sometimes before the headlines do."""
    try:
        moved = [m for m in odds.markets() if m["topic"] != "crypto" and abs(m["biggest_move"]) >= 20 and m["volume_day"] >= 250_000]
    except TraderError:
        return []
    first, told = "odds" not in state, state.setdefault("odds", {})
    for k in [k for k, at in told.items() if now - at > 5 * 86400]:
        del told[k]
    new = [m for m in moved if m["id"] not in told]
    told.update({m["id"]: now for m in new})
    if first:  # those had moved before the alert was made
        return []
    out = []
    for m in new[:2]:
        o = max(m["outcomes"], key=lambda o: abs(o["change"]))
        if abs(o["change"]) >= 20:
            out.append({"title": "Betting odds jumped", "text": f"{m['title']}: {o['name']} is now {o['chance']:.0f}%, {'up' if o['change'] > 0 else 'down'} {abs(o['change']):.0f} points in a day.", "url": m["url"]})
    return out


def _filing(a: dict, spec: FilingAlert, state: dict) -> list[dict]:
    if not filings.contact():
        raise TraderError("The SEC asks for a contact email before it shares filings. Edit this alert to add one.")
    now, out, told = db.now(), [], set()
    for f in db.rows("SELECT * FROM announcements WHERE id>? ORDER BY id", (state["seen"],)):
        state["seen"] = f["id"]
        topic = next((t for t in f["topics"].split(",") if t in spec.topics), None)
        if not topic or f["filed"] < a["created"] or now - f["filed"] > 7 * 86400 or a["symbol"] not in (None, f["symbol"]) or f["accession"] in told:
            continue
        told.add(f["accession"])  # a company with two kinds of shares files once for both
        text = json.loads(f["text"])
        text = text[topic] if isinstance(text, dict) else text
        when = f"Filed on {pd.Timestamp(f['filed'], unit='s', tz='America/New_York'):%d %b}, New York time. " if now - f["filed"] > 12 * 3600 else ""
        out.append({"title": f"{f['symbol']}: {json.loads(f['titles'])[topic]}", "text": when + text, "url": f["url"], "symbol": f["symbol"]})
    if not out and (problem := announcements.problem()):
        raise TraderError(problem)
    return out


CHECKS = {"price": (_price, 0), "move": (_move, 10), "rules": (_rules, 30), "news": (_news, 60), "filing": (_filing, 10)}
_next: dict[int, float] = {}


def check(a: dict) -> None:
    look, _ = CHECKS[a["kind"]]
    before = a["state"]
    state, problem, found = json.loads(before), None, None
    try:
        found = look(a, parse(json.loads(a["spec"])), state)
    except TraderError as e:
        problem = str(e)[:300]
    found = found if isinstance(found, list) else [found] if found else []
    after = json.dumps(state)
    if after == before and problem == a["problem"] and not found:
        return
    done = any(f.pop("done", False) for f in found)
    with db.LOCK:
        now = db.row("SELECT state,active FROM alerts WHERE id=?", (a["id"],))
        if not now or not now["active"] or now["state"] != before:
            return  # changed or deleted meanwhile
        db.run("UPDATE alerts SET state=?, problem=?, active=?, fired=COALESCE(?,fired) WHERE id=?", (after, problem, 0 if done else 1, db.now() if found else None, a["id"]))
        for f in found:
            tell(**{"symbol": a["symbol"], **f}, kind=a["kind"], alert_id=a["id"])


def tick() -> None:
    active = db.rows("SELECT * FROM alerts WHERE active=1")
    if not active:
        return
    live.want({a["symbol"] for a in active if a["symbol"] and a["kind"] not in ("news", "filing")})
    if any(a["kind"] == "news" for a in active):
        news.refresh_if_stale(wait=False)
    _spans.clear()
    _spans.update({s: span for s in {a["symbol"] for a in active if a["kind"] == "price"} if (span := live.span(s))})
    now = time.monotonic()
    for a in active:
        if now < _next.get(a["id"], 0):
            continue
        _next[a["id"]] = now + CHECKS[a["kind"]][1]
        try:
            check(a)
        except Exception:
            log.exception("Alert %s failed", a["id"])
            _next[a["id"]] = now + 60


def tidy() -> None:
    db.run("DELETE FROM alert_events WHERE created<?", (db.now() - KEEP,))
