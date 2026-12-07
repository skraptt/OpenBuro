"""Country-neutral date arithmetic for deadline rules.

Packs combine these helpers with their own counting rules (see packs/<id>/deadlines.py).
"""

import calendar
from collections.abc import Callable, Iterable
from datetime import date, timedelta

from core.packs.interface import DurationUnit, Holiday, HolidayKind


def add_months(start: date, months: int) -> date:
    """Same day number ``months`` later; the month's last day if that day does not exist."""
    index = start.month - 1 + months
    year, month = start.year + index // 12, index % 12 + 1
    return date(year, month, min(start.day, calendar.monthrange(year, month)[1]))


def add_period(start: date, length: int, unit: DurationUnit) -> date:
    """End of a period that starts on ``start`` (the start day itself is not counted).

    Days: ``start + length``. Weeks, months and years end on the day corresponding to
    the start day, which is the same arithmetic as most procedural codes prescribe.
    """
    if unit is DurationUnit.DAYS:
        return start + timedelta(days=length)
    if unit is DurationUnit.WEEKS:
        return start + timedelta(weeks=length)
    if unit is DurationUnit.MONTHS:
        return add_months(start, length)
    return add_months(start, 12 * length)


def subtract_period(end: date, length: int, unit: DurationUnit) -> date:
    """Latest day that lies ``length`` units before ``end`` (for "at the latest X before")."""
    if unit is DurationUnit.DAYS:
        return end - timedelta(days=length)
    if unit is DurationUnit.WEEKS:
        return end - timedelta(weeks=length)
    if unit is DurationUnit.MONTHS:
        return add_months(end, -length)
    return add_months(end, -12 * length)


def add_business_days(
    start: date, length: int, is_workday: Callable[[date], bool], *, backwards: bool = False
) -> date:
    """The ``length``-th working day after (or before) ``start``; ``start`` is not counted."""
    step = timedelta(days=-1 if backwards else 1)
    day, counted = start, 0
    while counted < length:
        day += step
        if is_workday(day):
            counted += 1
    return day


def roll(day: date, is_workday: Callable[[date], bool], *, backwards: bool = False) -> date:
    """``day`` if it is a working day, else the next one (or the previous one)."""
    step = timedelta(days=-1 if backwards else 1)
    while not is_workday(day):
        day += step
    return day


class HolidayCalendar:
    """Lookup over a pack's holidays for a range of years."""

    def __init__(self, holidays: Iterable[Holiday]) -> None:
        self._full: dict[date, str] = {}
        self._half: dict[date, str] = {}
        self._recess: list[Holiday] = []
        for h in holidays:
            if h.kind is HolidayKind.COURT_RECESS:
                self._recess.append(h)
                continue
            target = self._half if h.kind is HolidayKind.HALF_DAY else self._full
            day = h.start
            while day <= h.end:
                target.setdefault(day, h.name)
                day += timedelta(days=1)

    def holiday(self, day: date) -> str | None:
        """Name of the full-day public holiday on ``day``, if any."""
        return self._full.get(day)

    def half_day(self, day: date) -> str | None:
        return self._half.get(day)

    def is_workday(self, day: date, weekend: frozenset[int] = frozenset({5, 6})) -> bool:
        """Not a weekend day (Monday = 0) and not a full-day public holiday."""
        return day.weekday() not in weekend and self.holiday(day) is None

    def recess(self, day: date) -> Holiday | None:
        """The court recess period containing ``day``, if any."""
        return next((r for r in self._recess if r.start <= day <= r.end), None)

    def overlapping_recess(self, start: date, end: date) -> Holiday | None:
        return next((r for r in self._recess if r.start <= end and start <= r.end), None)
