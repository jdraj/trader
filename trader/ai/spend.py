"""Keeps the reviews of news and of trades within the user's daily spending limit.

Before each request the most it could cost is set aside, and the reply is capped to what is left of the limit. Afterwards the
real cost replaces it. Costs are worked out here from the tokens used, so the provider's own bill is what counts.
"""
import json
from datetime import datetime

from .. import db
from ..errors import TraderError
from .providers import Turn, gemini_rank

# US dollars per million tokens: input, output, and what reading from the cache costs as a share of input.
# Anthropic's list from December 2026. Gemini's are on the high side on purpose, because Google changes them per version.
PRICES = [
    ("claude-fable-5-2", 8, 40, 0.025), ("claude-fable-5-1", 10, 50, 0.025), ("claude-fable", 10, 50, 0.1),
    ("claude-opus-5-6", 4, 20, 0.05), ("claude-opus-5-5", 4, 20, 0.05), ("claude-opus", 5, 25, 0.1),
    ("claude-sonnet-5-6", 2, 10, 0.05), ("claude-sonnet-5-5", 2, 10, 0.05), ("claude-sonnet-5", 2, 10, 0.1), ("claude-sonnet", 3, 15, 0.1),
    ("claude-haiku-5-5", 0.1, 0.5, 0.1), ("claude-haiku", 1, 5, 0.1),
    # OpenAI's standard prices, December 2026.
    ("gpt-6.3-astra", 8, 40, 0.05), ("gpt-6.2-sol", 2, 10, 0.05), ("gpt-6.1-terra", 1, 5, 0.05), ("gpt-6-luna", 0.1, 0.5, 0.1),
    # Qwen Cloud, Singapore, December 2026. Its free tokens and discounts are not taken off.
    ("qwen4-max", 1.5, 4.5, 0.05), ("qwen3.8-max", 2, 6, 0.125), ("qwen3.8-flash", 0.15, 0.47, 0.107)]
HIGHEST = (10, 50, 0.1)  # for a model this list doesn't know
LONG = 100_000  # above this, Haiku 5.5 costs five times as much
LONG_GPT = 272_000  # above this, OpenAI charges double for input and half as much again for output
DEFAULT_LIMIT = 0.50
ROOM = 4_000  # with less than this left for a reply, a request would only be cut off
MOST_OUTPUT = 12_000


class LimitReached(TraderError):
    pass


def price(model: str, tokens: int = 0) -> tuple[float, float, float]:
    if "gemini" in model:
        return {0: (0.5, 3, 1), 1: (1.5, 9, 1)}.get(gemini_rank(model), (4, 20, 1))
    found = next((p[1:] for p in PRICES if model.startswith(p[0])), HIGHEST)
    if model.startswith("gpt-") and tokens > LONG_GPT:
        return found[0] * 2, found[1] * 1.5, found[2]
    return (0.5, 2.5, 0.1) if model.startswith("claude-haiku-5-5") and tokens > LONG else found


def cost(use: dict) -> float:
    into, out, cached = price(use["model"], use["input"] + use["cached"] + use["written"])
    return (use["input"] * into + use["written"] * into * 1.25 + use["cached"] * into * cached + use["output"] * out) / 1e6


def limit() -> float:
    return db.get_setting("news_limit", DEFAULT_LIMIT)


def set_limit(dollars: float) -> None:
    db.set_setting("news_limit", dollars)


def today() -> float:
    midnight = datetime.fromtimestamp(db.now()).replace(hour=0, minute=0, second=0, microsecond=0).timestamp()
    return db.row("SELECT COALESCE(SUM(cost),0) AS n FROM ai_spend WHERE time>=?", (midnight,))["n"]


def ask(provider, model: str, system: str, definitions: list[dict], history: list[dict]) -> Turn:
    """One request that must be answered with a tool. Raises LimitReached instead of sending one the limit has no room for."""
    # Tokens are at least about three bytes long in ordinary text, so this guess is high rather than low.
    size = len(json.dumps([system, definitions, history], ensure_ascii=False).encode()) // 3 + 500
    into, out, _ = price(model, size)
    reading = size * into * 1.25 / 1e6
    fits = int((limit() - today() - reading) * 1e6 / out)
    if fits < ROOM:
        raise LimitReached(f"Your daily limit of ${limit():.2f} for AI reviews has no room for this. Raise it under Ideas and news, Highlights, or wait until tomorrow.")
    most = min(fits, MOST_OUTPUT)
    held = db.run("INSERT INTO ai_spend(time,model,input,output,cost) VALUES(?,?,?,?,?)", (db.now(), model, size, most, reading + most * out / 1e6))
    try:
        turn = next(x for x in provider.stream(model, system, definitions, history, must_call=True, max_tokens=most) if isinstance(x, Turn))
    except TraderError as e:
        if e.unbilled:
            db.run("DELETE FROM ai_spend WHERE id=?", (held,))
        raise  # otherwise the amount set aside stays, because nobody knows how far the request got
    db.run("UPDATE ai_spend SET input=?,output=?,cost=? WHERE id=?",
           (sum(u["input"] + u["cached"] + u["written"] for u in turn.usage), sum(u["output"] for u in turn.usage), sum(map(cost, turn.usage)), held))
    if turn.stop == "refused":
        raise TraderError("The AI provider declined to do this. Try again later or with another model.")
    return turn
