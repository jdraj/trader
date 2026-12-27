"""The token tracker: what every request to an AI service used, so models can be compared.

One question can take several requests, because the model calls tools in between. They share a task, and the averages are per task.
"""
import time
import uuid
from collections.abc import Iterator

from .. import db
from ..errors import TraderError
from .providers import Turn
from .spend import cost

# What the AI was used for, as the app shows it.
WORK = {"chat": "Assistant", "chart": "Chart analysis", "news_filter": "News filter", "news_study": "News study", "trades": "Trade review",
        "portfolio": "Portfolio planner", "filing": "Saving ideas from replies"}


class Tracked:
    """An AI service that notes the tokens of each request. Everything else goes to the service itself."""

    def __init__(self, provider, name: str, work: str):
        self._provider, self._name, self._work, self._task = provider, name, work, uuid.uuid4().hex

    def __getattr__(self, attribute):
        return getattr(self._provider, attribute)

    def on(self, work: str) -> "Tracked":
        """The same service for another task."""
        return Tracked(self._provider, self._name, work)

    def _note(self, model: str, seconds: float, used: dict | None = None) -> None:
        u = used or {"input": 0, "cached": 0, "written": 0, "output": 0}
        db.run("INSERT INTO ai_usage(time,provider,model,work,task,input,cached,written,output,cost,seconds,failed) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
               (db.now(), self._name, model, self._work, self._task, u["input"], u["cached"], u["written"], u["output"], cost(used) if used else 0, seconds, used is None))

    def stream(self, model: str, *args, **options) -> Iterator[str | Turn]:
        began = time.monotonic()
        try:
            for item in self._provider.stream(model, *args, **options):
                if isinstance(item, Turn):  # noted before it's handed on, because many callers stop listening after it
                    for i, used in enumerate(item.usage):  # more than one when another model took over; the time counts once
                        self._note(used["model"], 0 if i < len(item.usage) - 1 else time.monotonic() - began, used)
                yield item
        except TraderError:
            self._note(model, time.monotonic() - began)
            raise


def report(days: int = 30) -> dict:
    """Totals for each model and kind of work. days is 0 for everything since the tracker began."""
    rows = db.rows("""SELECT provider, model, work, COUNT(DISTINCT CASE WHEN failed=0 THEN task END) AS tasks, SUM(failed=0) AS requests, SUM(failed) AS failed,
                      SUM(input) AS input, SUM(cached) AS cached, SUM(written) AS written, SUM(output) AS output, SUM(cost) AS cost,
                      SUM(CASE WHEN failed=0 THEN seconds ELSE 0 END) AS seconds
                      FROM ai_usage WHERE time>=? GROUP BY provider, model, work ORDER BY MAX(id) DESC""", (db.now() - days * 86400 if days else 0,))
    first = db.row("SELECT MIN(time) AS t FROM ai_usage")["t"]
    return {"rows": rows, "work": WORK, "since": first}
