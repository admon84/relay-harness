"""What a run spent, and whether it can start more items.

Several items at the same time reach the limits of an account sooner. A script
cannot read the cost of the session, so the hooks module of Relay writes it to
`.git/relay/session.json` after each turn. This module reads that file and applies
two brakes, both tested code and not model judgment:

- a budget: no new item starts if the money that remains cannot pay for one more item,
- a rate-limit brake: the more of the usage window of the account is gone, the fewer
  items run at the same time.

An item that already runs always finishes. The numbers here are estimates, and a run
must tune them.
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

import relay_queue as rq

SESSION_FILE = "session.json"
# A file older than this means that the hooks module stopped writing it.
SESSION_STALE_SECONDS = 900
# From this share of a usage window, one item less runs. From the second value, one item runs.
RATE_LIMIT_SLOW = 80
RATE_LIMIT_ONE = 95
DEFAULT_ITEM_COST_USD = 2.0


class BudgetError(Exception):
    """A setting that the budget cannot use. The message is for the user."""


@dataclass(frozen=True)
class Session:
    cost_usd: float  # the cost of the whole session, which includes its agents
    five_hour: float  # the share of the five hour window that is gone, 0 to 100
    seven_day: float
    at: float  # when the hooks module wrote it, in seconds


@dataclass(frozen=True)
class Budget:
    limit_usd: float
    estimate_usd: float  # the cost of one item, until an item ended
    base_usd: float  # the cost of the session when the run started


def parse_session(text: str, now: float) -> Session | None:
    """The session figures, or None if the file is old or not usable."""
    try:
        data = json.loads(text)
        session = Session(
            cost_usd=float(data["cost_usd"]),
            five_hour=float(data.get("five_hour", 0)),
            seven_day=float(data.get("seven_day", 0)),
            at=float(data["at"]) / 1000,
        )
    except (ValueError, TypeError, KeyError):
        return None
    return session if now - session.at <= SESSION_STALE_SECONDS else None


def session_path(root: Path) -> Path:
    return rq.lock_path(root, SESSION_FILE)


def read_session(root: Path, now: float) -> Session | None:
    path = session_path(root)
    return parse_session(path.read_bytes().decode("utf-8-sig"), now) if path.exists() else None


def parse_money(value: object, source: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value <= 0:
        raise BudgetError(f"{source} must be a number of dollars above 0, not {value!r}")
    return float(value)


def budget_settings(config: dict, flag: float | None) -> tuple[float | None, float]:
    """The budget limit and the estimate of one item. The flag replaces the configuration."""
    limit = flag if flag is not None else config.get("max_cost_usd")
    estimate = config.get("item_cost_estimate_usd", DEFAULT_ITEM_COST_USD)
    return (
        None if limit is None else parse_money(limit, "--budget" if flag is not None else "max_cost_usd"),
        parse_money(estimate, "item_cost_estimate_usd"),
    )


def spent_usd(budget: Budget, session: Session) -> float:
    return max(session.cost_usd - budget.base_usd, 0.0)


def item_estimate(budget: Budget, spent: float, ended: int) -> float:
    """What one more item costs. Before an item ended, it is the setting. After that, the average.

    Items that still run are in the spending, so the average is high in a parallel run.
    That makes the budget safe, and it can stop new items a little early.
    """
    return budget.estimate_usd if ended == 0 else spent / ended


def begin_blocker(budget: Budget | None, session: Session | None, ended: int) -> str | None:
    """Why no new item can start, or None."""
    if budget is None:
        return None
    if session is None:
        return "the cost of the session is not readable, so the budget cannot hold"
    spent = spent_usd(budget, session)
    estimate = item_estimate(budget, spent, ended)
    remaining = budget.limit_usd - spent
    if remaining < estimate:
        return (
            f"${remaining:.2f} remain of the budget of ${budget.limit_usd:.2f},"
            f" and one more item costs about ${estimate:.2f}"
        )
    return None


def brake_limit(limit: int, session: Session | None) -> tuple[int, str | None]:
    """The number of items that can run at the same time, after the usage windows of the account."""
    if session is None:
        return limit, None
    used = max(session.five_hour, session.seven_day)
    if used >= RATE_LIMIT_ONE:
        return 1, f"{used:.0f}% of a usage window of the account is gone"
    if used >= RATE_LIMIT_SLOW and limit > 1:
        return limit - 1, f"{used:.0f}% of a usage window of the account is gone"
    return limit, None
