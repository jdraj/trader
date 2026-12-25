"""US filings: what big funds hold (13F) and what company insiders buy and sell (Form 4).

The SEC asks every program that reads its archive to say who runs it, so this needs a contact email from the user.
It is sent only to sec.gov."""
import json
import re
import threading
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from statistics import median

from . import db, web
from .errors import TraderError

FUNDS = {
    "1067983": "Berkshire Hathaway", "1350694": "Bridgewater", "1037389": "Renaissance Technologies", "1423053": "Citadel",
    "1536411": "Duquesne (Druckenmiller)", "1029160": "Soros Fund Management", "1167483": "Tiger Global",
    "1697748": "ARK Invest", "1336528": "Pershing Square (Ackman)", "1649339": "Scion (Burry)",
}
_pace = threading.Lock()
MAX_BYTES = 60_000_000  # the largest funds list over ten thousand positions


def contact() -> str | None:
    return db.get_setting("sec_contact")


def set_contact(email: str) -> None:
    email = email.strip()
    if email and not re.fullmatch(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}", email):
        raise TraderError("Enter an email address, such as name@example.com.")
    db.set_setting("sec_contact", email or None)


def get(url: str) -> bytes:
    email = contact()
    if not email:
        raise TraderError("The SEC asks for a contact email before it shares filings. Add one under Ideas and news, Big money, or in a company filings alert.")
    with _pace:  # the SEC allows 10 requests a second
        time.sleep(0.12)
    return web.get(url, agent=f"trader-app personal use {email}", limit=MAX_BYTES)


def _json(url: str):
    return json.loads(get(url))


def recent(cik: str) -> list[dict]:
    r = _json(f"https://data.sec.gov/submissions/CIK{int(cik):010d}.json")["filings"]["recent"]
    return [dict(zip(r, values)) for values in zip(*r.values())]


def _child(node, *path):
    for name in path:
        node = next((c for c in node if c.tag.split("}")[-1] == name), None) if node is not None else None
    return (node.text or "").strip() if node is not None else ""


def _nodes(root, name):
    return (n for n in root.iter() if isinstance(n.tag, str) and n.tag.split("}")[-1] == name)


def parse_holdings(data: bytes) -> dict[str, dict]:
    held: dict[str, dict] = {}
    for n in _nodes(web.xml(data), "infoTable"):
        option = _child(n, "putCall")
        key = f"{_child(n, 'cusip').upper()}|{option.lower()}"
        h = held.setdefault(key, {"name": _child(n, "nameOfIssuer").title(), "class": _child(n, "titleOfClass"), "option": option.lower() or None, "value": 0.0, "shares": 0.0})
        h["value"] += float(_child(n, "value") or 0)
        h["shares"] += float(_child(n, "shrsOrPrnAmt", "sshPrnamt") or 0)
    prices = [h["value"] / h["shares"] for h in held.values() if h["shares"]]
    if prices and median(prices) < 1:  # some funds still report in thousands of dollars, the rule until 2023
        for h in held.values():
            h["value"] *= 1000
    return held


def _names(*tables: dict) -> dict[str, str]:
    """One issuer can have many entries, such as every iShares fund, so those also show which one it is."""
    each = {key.split("|")[0]: h for t in tables for key, h in t.items()}
    count = Counter(h["name"] for h in each.values())
    return {k: f"{h['name']} ({h['class']})" if count[h["name"]] > 1 and h["class"] else h["name"] for k, h in each.items()}


def compare(now: dict, before: dict) -> dict:
    names = _names(before, now)
    total, moves = sum(h["value"] for h in now.values()) or 1, []
    for key in now.keys() | before.keys():
        a, b = now.get(key), before.get(key)
        shares, old = (a or {}).get("shares", 0), (b or {}).get("shares", 0)
        if shares == old:
            continue
        # Value of the shares traded, at the latest price we can infer. Price moves alone don't count as a move.
        each = a["value"] / shares if shares else b["value"] / old if old else 0
        moves.append({"name": names[key.split("|")[0]], "option": (a or b)["option"], "traded": (shares - old) * each,
                      "action": "new" if not old else "sold out" if not shares else "added" if shares > old else "reduced",
                      "change": 100 * (shares / old - 1) if old else None, "weight": 100 * (a or {}).get("value", 0) / total})
    moves.sort(key=lambda m: -abs(m["traded"]))
    top = sorted(now.items(), key=lambda x: -x[1]["value"])[:10]
    return {"total": total, "positions": len(now), "moves": moves[:25],
            "top": [{"name": names[k.split("|")[0]], "option": h["option"], "weight": 100 * h["value"] / total} for k, h in top]}


def _holdings(cik: str, filing: dict) -> dict:
    folder = f"https://www.sec.gov/Archives/edgar/data/{int(cik)}/{filing['accessionNumber'].replace('-', '')}"
    files = [f["name"] for f in _json(f"{folder}/index.json")["directory"]["item"]]
    table = next((f for f in files if f.lower().endswith(".xml") and f != "primary_doc.xml"), None)
    if not table:
        raise TraderError("That filing has no list of holdings.")
    return parse_holdings(get(f"{folder}/{table}"))


def fund(cik: str) -> dict:
    if cik not in FUNDS:
        raise TraderError("That fund isn't in the list.")

    def load():
        seen: dict[str, dict] = {}
        for f in recent(cik):  # newest first; amendments can be partial, so only full reports count
            if f["form"] == "13F-HR":
                seen.setdefault(f["reportDate"], f)
        periods = sorted(seen, reverse=True)[:2]
        if len(periods) < 2:
            raise TraderError("This fund hasn't filed two reports to compare.")
        now, before = (seen[p] for p in periods)
        return {"cik": cik, "name": FUNDS[cik], "period": periods[0], "previous": periods[1], "filed": now["filingDate"],
                "url": f"https://www.sec.gov/Archives/edgar/data/{cik}/{now['accessionNumber'].replace('-', '')}/",
                **compare(_holdings(cik, now), _holdings(cik, before))}
    return web.cached(f"fund:{cik}", 12 * 3600, load)


def parse_insider(data: bytes, cik: str) -> list[dict] | None:
    """Trades in this company's shares. None if the report is about another company, which it may own shares in."""
    root = web.xml(data)
    if (_child(root, "issuer", "issuerCik").lstrip("0") or "?") != cik.lstrip("0"):
        return None
    owner = next(_nodes(root, "reportingOwner"), None)
    if owner is None:
        return []
    role = _child(owner, "reportingOwnerRelationship", "officerTitle") \
        or ("Director" if _child(owner, "reportingOwnerRelationship", "isDirector") in ("1", "true") else "Large shareholder")
    if role.lower().startswith("see "):  # "See Remarks"
        role = "Executive"
    out = []
    for t in _nodes(root, "nonDerivativeTransaction"):
        code = _child(t, "transactionCoding", "transactionCode")
        if code not in ("P", "S"):  # leaves out grants, gifts and tax withholding, which say little
            continue
        shares = float(_child(t, "transactionAmounts", "transactionShares", "value") or 0)
        price = float(_child(t, "transactionAmounts", "transactionPricePerShare", "value") or 0)
        out.append({"name": _child(owner, "reportingOwnerId", "rptOwnerName").title(), "role": role, "side": "buy" if code == "P" else "sell",
                    "date": _child(t, "transactionDate", "value")[:10], "shares": shares, "price": price, "value": shares * price,
                    "planned": _child(root, "aff10b5One") in ("1", "true")})
    return out


def ciks() -> dict[str, str]:
    """The SEC's number for every company listed in the US."""
    def load():
        found = _json("https://www.sec.gov/files/company_tickers.json")
        return {x["ticker"]: str(x["cik_str"]) for x in found.values()}
    return web.cached("tickers", 7 * 86400, load)


def _cik(symbol: str) -> str:
    cik = ciks().get(symbol.upper())
    if not cik:
        raise TraderError(f"{symbol} has no insider reports. They only exist for companies listed in the US.")
    return cik


def insiders(symbol: str) -> dict:
    """Open-market trades by insiders in the latest reports, up to 90 days back."""
    def load():
        cik, trades = _cik(symbol), []
        since = time.strftime("%Y-%m-%d", time.gmtime(db.now() - 90 * 86400))
        reports = [f for f in recent(cik) if f["form"] == "4" and f["filingDate"] >= since]

        def read(f):
            name = f["primaryDocument"].split("/")[-1]
            return parse_insider(get(f"https://www.sec.gov/Archives/edgar/data/{int(cik)}/{f['accessionNumber'].replace('-', '')}/{name}"), cik)
        with ThreadPoolExecutor(5) as pool:
            own = [r for r in pool.map(read, reports[:20]) if r is not None]
        for report in own:
            merged: dict[tuple, dict] = {}
            for t in report:  # one sale is often split over many prices
                key = (t["name"], t["side"], t["date"])
                m = merged.setdefault(key, {**t, "shares": 0.0, "value": 0.0})
                m["shares"] += t["shares"]
                m["value"] += t["value"]
            trades += [{**m, "price": m["value"] / m["shares"] if m["shares"] else 0} for m in merged.values()]
        return {"symbol": symbol.upper(), "since": since, "reports": len(own), "more": len(reports) > 20,
                "trades": sorted(trades, key=lambda t: t["date"], reverse=True)}
    return web.cached(f"insiders:{symbol.upper()}", 6 * 3600, load)
