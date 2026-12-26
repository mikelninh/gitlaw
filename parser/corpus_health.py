"""Answer two questions about the corpus: is a check due, and is it too old?

Age counts from the date of the official text we hold, not from the last run.
A job that runs every day without fetching anything must still raise an alarm.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

STATE = Path(__file__).with_name("corpus_state.json")
LIVE = "gesetze-im-internet.de"


def is_due(state: dict, now: datetime, hours: int = 20) -> bool:
    if state.get("source") != LIVE or not state.get("checked_at"):
        return True
    return now - datetime.fromisoformat(state["checked_at"]) > timedelta(hours=hours)


def age_days(state: dict, today: date) -> int | None:
    as_of = state.get("source_as_of")
    return (today - date.fromisoformat(as_of)).days if as_of else None


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--due", action="store_true")
    ap.add_argument("--max-age-days", type=int)
    args = ap.parse_args()
    state = json.loads(STATE.read_text("utf-8")) if STATE.exists() else {}

    if args.due:
        due = os.getenv("FORCE") == "true" or is_due(state, datetime.now(timezone.utc))
        print(f"due={str(due).lower()}")
        return 0
    age = age_days(state, date.today())
    print(
        f"The law texts are as of {state.get('source_as_of', 'unknown')} "
        f"({age if age is not None else '?'} days old), read from {state.get('source', 'nowhere')}."
    )
    return int(age is None or (args.max_age_days is not None and age > args.max_age_days))


if __name__ == "__main__":
    sys.exit(main())
