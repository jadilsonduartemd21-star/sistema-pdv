from __future__ import annotations

from datetime import date, datetime, timedelta
import random
import string


def now_iso() -> str:
    return datetime.now().isoformat(timespec="seconds")


def today_value() -> str:
    return date.today().isoformat()


def money_to_cents(value: str | int | float | None) -> int:
    text = str(value or "").strip()
    if not text:
        return 0

    text = text.replace("R$", "").replace(" ", "")
    if "," in text and "." in text:
        text = text.replace(".", "").replace(",", ".")
    else:
        text = text.replace(",", ".")

    try:
        return int(round(float(text) * 100))
    except ValueError:
        return 0


def make_code(prefix: str) -> str:
    stamp = datetime.now().strftime("%Y%m%d%H%M%S")
    suffix = "".join(random.choices(string.ascii_uppercase + string.digits, k=4))
    return f"{prefix}-{stamp}-{suffix}"


def positive_int(value: str | int | None, default: int = 0) -> int:
    try:
        return max(int(value or default), 0)
    except (TypeError, ValueError):
        return default


def resolve_date_range(period: str, start_value: str | None, end_value: str | None) -> tuple[date | None, date | None]:
    today = date.today()

    start_date: date | None = None
    end_date: date | None = None

    if start_value:
        start_date = date.fromisoformat(start_value)
    elif period == "today":
        start_date = today
    elif period == "week":
        start_date = today - timedelta(days=today.weekday())
    elif period == "month":
        start_date = today.replace(day=1)

    if end_value:
        end_date = date.fromisoformat(end_value)
    elif period in {"today", "week", "month"}:
        end_date = today

    return start_date, end_date


def build_date_filter(column: str, period: str, start_value: str | None, end_value: str | None) -> tuple[str, list[str], date | None, date | None]:
    start_date, end_date = resolve_date_range(period, start_value, end_value)
    clauses: list[str] = []
    params: list[str] = []

    if start_date:
        clauses.append(f"date({column}) >= date(?)")
        params.append(start_date.isoformat())

    if end_date:
        clauses.append(f"date({column}) <= date(?)")
        params.append(end_date.isoformat())

    return (" AND ".join(clauses) if clauses else "1=1"), params, start_date, end_date
