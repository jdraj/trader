"""python -m brain update [table ...] | brief | tables | ask "SELECT ..." """
import sys
import time

from . import brief, snapshot, sources, store

# Order matters: instruments names the symbols, and snapshot and brief are worked out from the rest.
STEPS = {"instruments": sources.instruments, "sp500_members": sources.index_members, "signals": sources.signals, "strategies": sources.strategies, "rates": sources.rates,
         "economy": sources.economy, "futures_positions": sources.futures_positions,
         "prices": sources.prices, "fundamentals": sources.fundamentals, "crypto_hours": sources.crypto_hours, "snapshot": snapshot.build, "brief": brief.build}


def update(only: list[str]) -> int:
    problems = {}
    if only:
        unknown = set(only) - STEPS.keys()
        if unknown:
            raise store.BrainError(f"Unknown: {', '.join(unknown)}. Choose from {', '.join(STEPS)}.")
    for name, step in STEPS.items():
        if only and name not in only:
            continue
        if name == "brief":
            store.note_run(problems)  # so the brief can say what failed
        start = time.time()
        try:
            step()
            print(f"{name}: done in {time.time() - start:.0f}s", flush=True)
        except Exception as e:  # one source failing must not stop the others
            problems[name] = str(e) or type(e).__name__
            print(f"{name}: FAILED. {problems[name]}", flush=True)
    store.note_run(problems)
    return 1 if problems else 0


def main() -> int:
    command, *rest = sys.argv[1:] or ["help"]
    if command == "update":
        return update(rest)
    if command == "brief":
        print(brief.text())
    elif command == "tables":
        print(store.catalog())
    elif command == "ask" and rest:
        answer = store.ask(rest[0])
        print("\t".join(answer["columns"]))
        for row in answer["rows"]:
            print("\t".join("" if v is None else str(v) for v in row))
        if answer["more_rows"]:
            print("There are more rows. Narrow the question or add LIMIT.")
    else:
        print(__doc__)
        return 2
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except store.BrainError as e:
        sys.exit(str(e))
