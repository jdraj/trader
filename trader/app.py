"""Local web server: the API plus the built interface. Only listens on, and only answers, this computer."""
import json
import logging
import math
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

from fastapi import FastAPI, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import alerts, announcements, automation, backtest, baskets, brain, broker, company, db, filings, guard, ideas, indicators, journal, keys, lessons, live, market, news, notes, odds, options, paper, plans, portfolio, research, runs, strategies, suggestions, wealth, world
from .ai import chat, coach, planner, review, spend, usage
from .errors import TraderError
from .strategy import COST_PRESETS, KIND_COSTS, Costs, default_costs

log = logging.getLogger("trader")
STATIC = Path(__file__).resolve().parent / "static"
LOCAL = {"127.0.0.1", "localhost"}
DEFAULT_WATCHLIST = [("SPY", "S&P 500 ETF"), ("AAPL", "Apple"), ("NVDA", "NVIDIA"), ("1155.KL", "Maybank"),
                     ("0700.HK", "Tencent"), ("BTC-USD", "Bitcoin"), ("MYR=X", "US dollar in ringgit"),
                     ("DEMO:TREND", "Demo, steady trend")]


def seed():
    if db.get_setting("seeded"):
        return
    with db.connect() as c:
        c.executemany("INSERT OR IGNORE INTO watchlist VALUES(?,?,?)",
                      [(s, n, i) for i, (s, n) in enumerate(DEFAULT_WATCHLIST)])
    if not paper.accounts():
        paper.create_account("Practice", "USD", 10_000)
    db.set_setting("seeded", True)


@asynccontextmanager
async def lifespan(_: FastAPI):
    seed()
    alerts.tidy()
    announcements.tidy()
    # Separate threads, so a slow broker or AI never delays simulated orders.
    workers = [automation.Worker(paper.tick, automation.tick, plans.tick_sim), automation.Worker(broker.tick, runs.tick, plans.tick_paper, options.tick, guard.tick), automation.Worker(review.tick), automation.Worker(brain.tick), automation.Worker(journal.tick, every=60),
               automation.Worker(alerts.tick, every=2), automation.Worker(announcements.tick, every=10), live.Feed()]
    for w in workers:
        w.start()
    yield
    for w in workers:
        w.stop()


app = FastAPI(title="Trader", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)


@app.middleware("http")
async def only_this_computer(request: Request, call_next):
    """Stops other websites open in the same browser from reaching this server, which can run code."""
    host = request.headers.get("host", "")
    origin = request.headers.get("origin")
    name = urlsplit(f"//{host}").hostname
    if name not in LOCAL or (origin and urlsplit(origin).netloc != host) \
            or request.headers.get("sec-fetch-site") in ("cross-site", "same-site"):
        return JSONResponse({"error": "This app only answers its own page on this computer."}, 403)
    return await call_next(request)


@app.exception_handler(TraderError)
async def known_problem(_, e: TraderError):
    return JSONResponse({"error": str(e)}, 400)


@app.exception_handler(RequestValidationError)
async def bad_request(_, e: RequestValidationError):
    first = e.errors()[0]
    where = " ".join(str(x) for x in first["loc"][1:])
    return JSONResponse({"error": f"{where}: {first['msg'].removeprefix('Value error, ')}".strip(": ")}, 422)


@app.get("/api/busy")
def busy():
    """What stops working if the app closes now, for the desktop app to mention before it quits."""
    running = sum(1 for a in automation.listing() if a["active"])
    return {"automations": running, "runs": db.row("SELECT COUNT(*) AS n FROM runs WHERE active=1")["n"], "plans": db.row("SELECT COUNT(*) AS n FROM plans WHERE active=1")["n"], "steps": plans.waiting(), "stops": broker.stops_to_place(), "waiting": len(broker.tickets("waiting")),
            "buying": db.row("SELECT COUNT(*) AS n FROM tickets WHERE side='buy' AND status IN ('sending','sent')")["n"],
            "real": broker.config()["real"] or bool(db.row("SELECT 1 FROM runs WHERE env='real' AND active=1 UNION SELECT 1 FROM tickets WHERE env='real' AND status IN ('waiting','sending','sent','unclear')"))}


@app.post("/api/stop-everything")
def stop_everything():
    return runs.stop_everything()


# ---- Journal ----

class ImportBody(BaseModel):
    text: str = Field(max_length=20_000_000)
    where: Literal["real", "paper"]


class JournalNote(BaseModel):
    key: str = Field(max_length=20)
    setup: str = Field("", max_length=60)
    note: str = Field("", max_length=2000)
    verdict: Literal["good", "mixed", "bad"] | None = None


class LessonBody(BaseModel):
    where: Literal["real", "paper", "sim"]
    kind: Literal["do", "avoid"]
    text: str = Field(min_length=3, max_length=180)


class CoachBody(BaseModel):
    provider: str
    where: Literal["real", "paper", "sim"]


@app.get("/api/journal")
def trading_journal(where: Literal["real", "paper", "sim"] | None = None, days: int | None = Query(None, ge=1, le=36500)):
    r = journal.report(where, days)
    return {**r, "lessons": lessons.listing(r["where"], r if not days else None), "reviewing": coach.running()}


@app.post("/api/journal/review")
def review_trades(b: CoachBody):
    return coach.run(b.provider, b.where)


@app.post("/api/journal/lessons")
def add_lesson(b: LessonBody):
    lessons.add(b.where, b.kind, b.text)
    return {"ok": True}


@app.delete("/api/journal/lessons/{lesson_id}")
def remove_lesson(lesson_id: int):
    lessons.remove(lesson_id)
    return {"ok": True}


@app.post("/api/journal/import")
def import_orders(b: ImportBody):
    return journal.import_file(b.text, b.where)


@app.delete("/api/journal/import")
def remove_imported_orders(where: Literal["real", "paper"]):
    return {"removed": journal.remove_imported(where)}


@app.post("/api/journal/sync")
def sync_orders():
    journal.start_sync()
    return {"ok": True}


@app.put("/api/journal/note")
def note_trade(b: JournalNote):
    return journal.annotate(b.key, b.setup, b.note, b.verdict)


# ---- Market ----

class IndicatorSpec(BaseModel):
    name: str
    params: dict = Field(default_factory=dict)


class ChartRequest(BaseModel):
    symbol: str
    interval: str
    indicators: list[IndicatorSpec] = Field(default_factory=list, max_length=12)


@app.post("/api/chart")
def chart(r: ChartRequest):
    frame, info = market.candles(r.symbol, r.interval)
    full, frame = frame, frame.iloc[-6000:]
    times = market.chart_times(frame.index).tolist()
    studies = []
    for item in r.indicators:
        lines = indicators.compute(full, item.name, item.params)
        studies.append({"name": item.name, "params": indicators.clean_params(item.name, item.params),
                        "overlay": indicators.CATALOG[item.name][4],
                        "lines": {k: [None if math.isnan(v) else v for v in s.iloc[-6000:].tolist()] for k, s in lines.items()}})
    return {"instrument": info.as_dict(), "times": times, "studies": studies,
            **{k: frame[k].tolist() for k in market.COLUMNS}}


@app.get("/api/search")
def search(q: str):
    return market.search(q)


@app.get("/api/indicators")
def indicator_catalog():
    return indicators.catalog()


@app.get("/api/watchlist")
def watchlist():
    return db.rows("SELECT symbol,name FROM watchlist ORDER BY position")


class WatchItem(BaseModel):
    symbol: str
    name: str = ""


@app.put("/api/watchlist")
def add_watch(w: WatchItem):
    symbol = market.clean_symbol(w.symbol)
    db.run("INSERT OR IGNORE INTO watchlist VALUES(?,?,(SELECT COALESCE(MAX(position),0)+1 FROM watchlist))",
           (symbol, w.name[:100] or symbol))
    return watchlist()


class WatchMany(BaseModel):
    items: list[WatchItem] = Field(max_length=50)


@app.post("/api/watchlist")
def add_many(w: WatchMany):
    for item in w.items:
        add_watch(item)
    return watchlist()


@app.get("/api/baskets")
def list_baskets():
    return baskets.listing()


@app.delete("/api/watchlist")
def remove_watch(symbol: str):
    db.run("DELETE FROM watchlist WHERE symbol=?", (symbol,))
    return watchlist()


@app.get("/api/quote")
def quote(symbol: str):
    frame, info = market.candles(symbol, "1d")
    last, prev = float(frame["close"].iloc[-1]), float(frame["close"].iloc[-2]) if len(frame) > 1 else None
    return {"symbol": info.symbol, "price": last, "change_percent": 100 * (last / prev - 1) if prev else None,
            "currency": info.currency, "spark": frame["close"].iloc[-30:].tolist()}


class SwitchBody(BaseModel):
    on: bool


class LiveBody(BaseModel):
    symbols: list[str] = Field(max_length=200)


@app.post("/api/live")
def live_prices(b: LiveBody):
    return live.snapshot([market.clean_symbol(s) for s in b.symbols])


@app.get("/api/live")
def live_status():
    return live.status()


# ---- Alerts ----

class AlertBody(BaseModel):
    symbol: str | None = None
    spec: dict


@app.get("/api/alerts")
def list_alerts():
    return alerts.listing()


@app.post("/api/alerts")
def create_alert(b: AlertBody):
    return alerts.save(b.spec, b.symbol)


@app.get("/api/alerts/events")
def alert_events():
    return alerts.events()


@app.delete("/api/alerts/events")
def clear_events():
    alerts.clear()
    return {"ok": True}


@app.post("/api/alerts/seen")
def events_seen():
    alerts.mark_seen()
    return {"ok": True}


@app.get("/api/alerts/new")
def new_events(after: int | None = None):
    return alerts.since(after)


@app.put("/api/alerts/{alert_id}")
def change_alert(alert_id: int, b: AlertBody):
    return alerts.save(b.spec, b.symbol, alert_id)


@app.put("/api/alerts/{alert_id}/on")
def switch_alert(alert_id: int, b: SwitchBody):
    return alerts.switch(alert_id, b.on)


@app.delete("/api/alerts/{alert_id}")
def delete_alert(alert_id: int):
    alerts.delete(alert_id)
    return {"ok": True}


# ---- Strategies and backtests ----

class StrategyBody(BaseModel):
    name: str
    spec: dict


@app.get("/api/strategies")
def list_strategies():
    return strategies.all_strategies()


@app.post("/api/strategies")
def create_strategy(b: StrategyBody):
    return strategies.save(b.name, strategies.parse(b.spec), "you")


@app.put("/api/strategies/{strategy_id}")
def update_strategy(strategy_id: int, b: StrategyBody):
    return strategies.save(b.name, strategies.parse(b.spec), "you", strategy_id)


@app.delete("/api/strategies/{strategy_id}")
def delete_strategy(strategy_id: int):
    strategies.delete(strategy_id)
    return {"ok": True}


class BacktestBody(BaseModel):
    strategy_id: int
    symbol: str
    interval: str
    start: str | None = None
    end: str | None = None
    cash: float = 10_000
    costs: Costs | None = None
    holdout_percent: float = 30


@app.post("/api/backtest")
def run_backtest(b: BacktestBody):
    _, spec = strategies.runnable(b.strategy_id)
    return backtest.run(spec, b.symbol, b.interval, b.cash, b.costs, b.start or None, b.end or None, b.holdout_percent)


# ---- Simulation accounts ----

class AccountBody(BaseModel):
    name: str
    currency: str = "USD"
    cash: float = 10_000
    costs: Costs | None = None


class OrderBody(BaseModel):
    symbol: str
    side: Literal["buy", "sell"]
    type: Literal["market", "limit", "stop"] = "market"
    qty: float
    price: float | None = None
    stop_loss: float | None = None
    take_profit: float | None = None


class ProtectBody(BaseModel):
    symbol: str
    stop_loss: float | None = None
    take_profit: float | None = None


@app.get("/api/costs")
def cost_presets():
    return {**{k: v.model_dump() for k, v in (COST_PRESETS | KIND_COSTS).items()}, "other": default_costs("").model_dump()}


@app.get("/api/accounts")
def list_accounts():
    return paper.accounts()


@app.post("/api/accounts")
def create_account(b: AccountBody):
    return paper.create_account(b.name, b.currency, b.cash, b.costs)


@app.delete("/api/accounts/{account_id}")
def delete_account(account_id: int):
    paper.delete_account(account_id)
    return {"ok": True}


@app.post("/api/accounts/{account_id}/reset")
def reset_account(account_id: int):
    return paper.reset_account(account_id)


@app.get("/api/accounts/{account_id}/orders")
def list_orders(account_id: int):
    return paper.orders(account_id)


@app.get("/api/accounts/{account_id}/history")
def account_history(account_id: int):
    return paper.history(account_id)


@app.post("/api/accounts/{account_id}/orders")
def place_order(account_id: int, b: OrderBody):
    return paper.place(account_id, b.symbol, b.side, b.type, b.qty, b.price, b.stop_loss, b.take_profit)


@app.post("/api/accounts/{account_id}/close")
def close_position(account_id: int, b: WatchItem):
    return paper.close_position(account_id, b.symbol)


@app.post("/api/accounts/{account_id}/protect")
def protect(account_id: int, b: ProtectBody):
    return paper.protect(account_id, b.symbol, b.stop_loss, b.take_profit)


@app.delete("/api/orders/{order_id}")
def cancel_order(order_id: int):
    return paper.cancel(order_id)


class AutomationBody(BaseModel):
    strategy_id: int
    account_id: int
    symbol: str
    interval: str


@app.get("/api/automations")
def list_automations():
    return automation.listing()


@app.post("/api/automations")
def start_automation(b: AutomationBody):
    return automation.start(b.strategy_id, b.account_id, b.symbol, b.interval)


@app.delete("/api/automations")
def stop_automations(id: int | None = None):
    return {"stopped": automation.stop(id)}


# ---- Step plans ----

class PlanBody(BaseModel):
    plan: plans.Plan
    where: Literal["sim", "moomoo"]
    account_id: str = Field(pattern=r"^\d+$")
    symbol: str


class PlanTestBody(BaseModel):
    plan: plans.Plan
    symbol: str
    interval: str = "1d"
    start: str | None = None
    end: str | None = None


@app.get("/api/plans")
def list_plans():
    return plans.listing()


@app.post("/api/plans")
def start_plan(b: PlanBody):
    return plans.start(b.plan, b.where, b.account_id, b.symbol)


@app.post("/api/plans/preview")
def preview_plan(b: PlanBody):
    return plans.preview(b.plan, b.where, b.account_id, b.symbol)


@app.post("/api/plans/test")
def test_plan(b: PlanTestBody):
    return plans.test(b.plan, b.symbol, b.interval, b.start, b.end)


@app.delete("/api/plans/{plan_id}")
def stop_plan(plan_id: int):
    return plans.stop(plan_id)


@app.get("/api/plans/steps/{order_id}")
def plan_step(order_id: int):
    return plans.order(order_id)


@app.post("/api/plans/steps/{order_id}/approve")
def approve_step(order_id: int, request: Request):
    if not request.headers.get("origin"):  # as for orders at Moomoo
        raise TraderError("Steps can only be approved in the app.")
    return plans.approve(order_id)


@app.post("/api/plans/steps/{order_id}/skip")
def skip_step(order_id: int):
    return plans.skip(order_id)


# ---- News and ideas ----

@app.get("/api/news")
def list_news(q: str = "", kind: str | None = None, symbol: str | None = None):
    loading = news.refresh_if_stale(wait=False)
    return {"items": news.search(q, kind or None, symbol or None), "loading": loading, "updated": db.get_setting("news_at")}


@app.post("/api/news/refresh")
def refresh_news():
    news.refresh()
    return {"ok": True}


class SourceBody(BaseModel):
    name: str = Field("", max_length=100)
    url: str = Field(min_length=8, max_length=1000)
    kind: str


@app.get("/api/news/sources")
def news_sources():
    return news.sources()


@app.post("/api/news/sources")
def add_news_source(b: SourceBody):
    return news.add_source(b.name, b.url, b.kind)


@app.put("/api/news/sources/{source_id}")
def switch_news_source(source_id: str, b: SwitchBody):
    return news.set_source(source_id, b.on)


@app.delete("/api/news/sources/{source_id}")
def remove_news_source(source_id: str):
    return news.remove_source(source_id)


@app.get("/api/odds")
def list_odds():
    return odds.markets()


class ContactBody(BaseModel):
    email: str = Field(max_length=200)


@app.get("/api/filings")
def filings_setup():
    us = [w for w in news.watchlist() if w["symbol"].replace("-", "").isalpha() and not w["symbol"].endswith("-USD")
          and not {"etf", "fund", "index"} & set(w["name"].lower().split())]  # funds have no insiders
    return {"contact": filings.contact(), "funds": [{"id": k, "name": v} for k, v in filings.FUNDS.items()], "companies": us}


@app.put("/api/filings/contact")
def set_filings_contact(b: ContactBody):
    filings.set_contact(b.email)
    return filings_setup()


@app.get("/api/filings/fund/{cik}")
def fund_moves(cik: str):
    return filings.fund(cik)


@app.get("/api/filings/insiders")
def insider_trades(symbol: str):
    return filings.insiders(market.clean_symbol(symbol))


@app.get("/api/ideas")
def list_ideas():
    return ideas.listing()


@app.delete("/api/ideas/{idea_id}")
def delete_idea(idea_id: int):
    ideas.delete(idea_id)
    return {"ok": True}


class ReviewBody(BaseModel):
    provider: str


class AutoBody(ReviewBody):
    hours: int


class LimitBody(BaseModel):
    dollars: float = Field(ge=0.05, le=100, allow_inf_nan=False)


@app.get("/api/notes")
def list_notes():
    return notes.listing()


@app.get("/api/review")
def news_review():
    return review.status()


@app.post("/api/review")
def review_news(b: ReviewBody):
    return review.run(b.provider)


@app.put("/api/review/auto")
def auto_review(b: AutoBody):
    review.set_auto(b.hours, b.provider)
    return review.status()


@app.put("/api/review/limit")
def review_limit(b: LimitBody):
    spend.set_limit(b.dollars)
    return review.status()


@app.delete("/api/notes/{note_id}")
def delete_note(note_id: int):
    notes.delete(note_id)
    return {"ok": True}


# ---- Moomoo ----

class MoomooBody(BaseModel):
    on: bool | None = None
    port: int | None = None
    real: bool | None = None
    real_options: bool | None = None
    largest: float | None = None
    day_loss: float | None = None
    risk_trade: float | None = None
    risk_share: float | None = None
    risk_open: float | None = None
    real_day_loss: float | None = None
    real_week_loss: float | None = None
    loss_streak: int | None = None


class ApproveBody(BaseModel):
    typed: str | None = Field(None, max_length=100)
    seen: bool = False


class TicketBody(BaseModel):
    account_id: str
    symbol: str
    side: Literal["buy", "sell"]
    type: Literal["market", "limit"]
    qty: float
    price: float | None = None
    stop_loss: float | None = None


@app.get("/api/moomoo")
def moomoo_status():
    return broker.status()


@app.put("/api/moomoo")
def moomoo_settings(b: MoomooBody):
    broker.configure(**b.model_dump(exclude_none=True))
    return broker.status()


@app.get("/api/moomoo/prices")
def moomoo_prices():
    return broker.live_prices()


@app.get("/api/moomoo/quote")
def moomoo_quote(symbol: str):
    return broker.quote(symbol)


@app.get("/api/moomoo/accounts/{account_id}")
def moomoo_account(account_id: str):
    return broker.account(account_id)


@app.delete("/api/moomoo/accounts/{account_id}/orders/{order_id}")
def moomoo_cancel(account_id: str, order_id: str):
    return broker.cancel(account_id, order_id)


@app.get("/api/moomoo/tickets")
def moomoo_tickets():
    return broker.tickets()


@app.post("/api/moomoo/tickets")
def moomoo_ticket(b: TicketBody):
    return broker.create(**b.model_dump())


@app.post("/api/moomoo/tickets/{ticket_id}/approve")
def moomoo_approve(ticket_id: int, request: Request, b: ApproveBody | None = None):
    if not request.headers.get("origin"):  # browsers always send it; a script on this computer usually doesn't
        raise TraderError("Orders can only be approved in the app.")
    return broker.approve(ticket_id, b.typed if b else None, bool(b and b.seen))


@app.get("/api/moomoo/tickets/{ticket_id}/checks")
def moomoo_checks(ticket_id: int):
    return guard.review(ticket_id)


@app.get("/api/moomoo/accounts/{account_id}/limits")
def moomoo_limits(account_id: str):
    return guard.overview(account_id)


@app.post("/api/moomoo/tickets/{ticket_id}/dismiss")
def moomoo_dismiss(ticket_id: int):
    return broker.dismiss(ticket_id)


@app.post("/api/moomoo/tickets/{ticket_id}/stop")
def moomoo_retry_stop(ticket_id: int):
    return broker.retry_stop(ticket_id)


# ---- Portfolio ----

class PortfolioBody(BaseModel):
    provider: str | None = None
    ask: portfolio.Ask


class LevelBody(BaseModel):
    level: Literal["low", "medium", "high"]


@app.get("/api/portfolio")
def suggested_portfolio(id: int | None = None):
    return {**planner.status(), "saved": portfolio.listing(), "current": portfolio.get(id)}


@app.post("/api/portfolio")
def suggest_portfolio(b: PortfolioBody):
    planner.start(b.provider, b.ask)
    return {"ok": True}


@app.get("/api/wealth")
def what_is_owned():
    return wealth.page()


@app.put("/api/wealth")
def save_what_is_owned(w: wealth.Wealth):
    wealth.save(w)
    return wealth.page()


@app.get("/api/portfolio/{portfolio_id}/since")
def portfolio_since(portfolio_id: int):
    return portfolio.since(portfolio_id)


@app.post("/api/portfolio/{portfolio_id}/simulate")
def simulate_portfolio(portfolio_id: int, b: LevelBody):
    return portfolio.simulate(portfolio_id, b.level)


@app.delete("/api/portfolio/{portfolio_id}")
def delete_portfolio(portfolio_id: int):
    portfolio.delete(portfolio_id)
    return {"ok": True}


# ---- Options ----

@app.get("/api/options")
def option_chain(symbol: str, expiry: str | None = None):
    return options.chain(symbol, expiry)


@app.get("/api/options/contract")
def option_contract(symbol: str):
    return options.contract(market.clean_symbol(symbol))


class RunBody(BaseModel):
    strategy_id: int
    account_id: str
    symbol: str
    interval: str
    budget: float


@app.get("/api/moomoo/strategies")
def list_runs():
    return {"runs": runs.listing(), "today": runs.day()}


@app.post("/api/moomoo/strategies")
def start_run(b: RunBody):
    return runs.start(b.strategy_id, b.account_id, b.symbol, b.interval, b.budget)


@app.delete("/api/moomoo/strategies/{run_id}")
def stop_run(run_id: int):
    return {"stopped": runs.stop(run_id)}


# ---- AI ----

class KeyBody(BaseModel):
    key: str = Field(min_length=10, max_length=500)


class ModelBody(BaseModel):
    model: str = Field(min_length=1, max_length=200)


class ChatBody(BaseModel):
    text: str = Field(max_length=50_000)
    provider: str
    chat_id: int | None = None
    screen: dict = Field(default_factory=dict)
    want_ideas: bool = False
    analyze_bars: int | None = Field(None, ge=1)


@app.get("/api/ai")
def ai_status():
    return [{"id": p, "label": c.label, "stored_in": keys.where(p),
             "model": db.get_setting(f"model_{p}") or c.default_model,
             "filter": db.get_setting(f"filter_{p}") or c.filter_model} for p, c in chat.PROVIDERS.items()]


def _known(provider: str):
    if provider not in chat.PROVIDERS:
        raise TraderError("Choose one of the AI services in Settings.")


@app.put("/api/ai/{provider}/key")
def save_key(provider: str, b: KeyBody):
    _known(provider)
    key = b.key.strip()
    service = chat.PROVIDERS[provider](key)
    service.check()  # before saving it
    models = service.models()
    keys.save(provider, key)
    current = db.get_setting(f"model_{provider}") or chat.PROVIDERS[provider].default_model
    ids = [m["id"] for m in models]
    if ids and current not in ids:
        latest = [i for i in ids if "pro" in i and "latest" in i] or [i for i in ids if "latest" in i] or ids
        db.set_setting(f"model_{provider}", latest[0])
    return ai_status()


@app.delete("/api/ai/{provider}/key")
def remove_key(provider: str):
    _known(provider)
    keys.remove(provider)
    return ai_status()


@app.get("/api/ai/{provider}/models")
def list_models(provider: str):
    return chat.provider_for(provider).models()


@app.put("/api/ai/{provider}/model")
def set_model(provider: str, b: ModelBody):
    _known(provider)
    db.set_setting(f"model_{provider}", b.model)
    return ai_status()


@app.put("/api/ai/{provider}/filter")
def set_filter_model(provider: str, b: ModelBody):
    _known(provider)
    db.set_setting(f"filter_{provider}", b.model)
    return ai_status()


@app.get("/api/ai/usage")
def ai_usage(days: int = Query(30, ge=0, le=3650)):
    return usage.report(days)


# ---- Brain ----

@app.get("/api/brain")
def brain_status():
    return brain.status()


@app.put("/api/brain/key")
def brain_connect(b: KeyBody):
    brain.connect(b.key.strip())
    return brain.status()


@app.delete("/api/brain/key")
def brain_disconnect():
    brain.disconnect()
    return brain.status()


@app.post("/api/brain/refresh")
def brain_refresh():
    return brain.refresh()


# ---- Research ----

@app.get("/api/company")
def company_page(symbol: str):
    return company.overview(symbol)


@app.get("/api/company/figures")
def company_figures():
    return [{"name": k, "label": label, "unit": unit, "about": about} for k, (label, unit, about) in company.RATIOS.items()]


@app.get("/api/screen")
def screen_options():
    return research.options()


class ScreenRule(BaseModel):
    field: str
    side: Literal["min", "max"]
    value: float = Field(allow_inf_nan=False)


class ScreenBody(BaseModel):
    market: str
    sector: str | None = None
    shariah: bool = False
    all_shares: bool = False
    rules: list[ScreenRule] = Field(default_factory=list, max_length=15)
    sort: str = "market_value"
    descending: bool = True


@app.post("/api/screen")
def run_screen(b: ScreenBody):
    return research.screen(b.market, [(r.field, r.side, r.value) for r in b.rules], b.sector, b.shariah, b.all_shares, b.sort, b.descending)


@app.get("/api/world")
def world_markets():
    return world.overview()


@app.get("/api/market")
def market_map(market: str = "US"):
    return research.market_map(market)


@app.get("/api/swings")
def swings(group: str = "Industries"):
    return research.swings(group)


@app.get("/api/economy")
def economy():
    return research.economy()


@app.get("/api/chats")
def list_chats():
    return chat.chats()


@app.get("/api/chats/{chat_id}")
def get_chat(chat_id: int):
    c = chat.get(chat_id)
    return {k: c[k] for k in ("id", "title", "provider", "view")}


@app.delete("/api/chats/{chat_id}")
def delete_chat(chat_id: int):
    db.run("DELETE FROM chats WHERE id=?", (chat_id,))
    return {"ok": True}


class PlaceBody(BaseModel):
    account: str
    qty: float
    seen: float = Field(gt=0)


@app.get("/api/suggestions/{suggestion_id}")
def suggestion(suggestion_id: int, account: str | None = None, prefer: str | None = None):
    return suggestions.get(suggestion_id, account, prefer)


@app.post("/api/suggestions/{suggestion_id}/place")
def place_suggestion(suggestion_id: int, b: PlaceBody):
    return suggestions.place(suggestion_id, b.account, b.qty, b.seen)


class SaveBody(BaseModel):
    text: str = Field(max_length=100_000)


@app.post("/api/chats/{chat_id}/save")
def save_from_chat(chat_id: int, b: SaveBody):
    saved = chat.file_reply(chat_id, b.text)
    return {"ideas": saved.count("save_idea"), "notes": saved.count("save_note")}


@app.post("/api/chat")
def send_chat(b: ChatBody):
    def lines():
        try:
            for event in chat.send(b.text, b.provider, b.chat_id, b.screen, b.want_ideas, b.analyze_bars):
                yield json.dumps(event, default=str) + "\n"
        except TraderError as e:
            yield json.dumps({"type": "error", "error": str(e)}) + "\n"
        except Exception as e:
            log.exception("Chat failed")
            yield json.dumps({"type": "error", "error": f"The assistant hit an unexpected problem ({type(e).__name__}). "
                                                        "Details are in the app's window."}) + "\n"
    return StreamingResponse(lines(), media_type="application/x-ndjson")


if STATIC.exists():
    app.mount("/assets", StaticFiles(directory=STATIC / "assets"), name="assets")

    @app.get("/")
    def home():
        return FileResponse(STATIC / "index.html", headers={"Cache-Control": "no-cache"})
