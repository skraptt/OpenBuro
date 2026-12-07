from datetime import date

import pytest

from core.deadlines.calc import (
    HolidayCalendar,
    add_business_days,
    add_months,
    add_period,
    roll,
    subtract_period,
)
from core.packs.interface import DurationUnit, Holiday, HolidayKind


@pytest.mark.parametrize(
    ("start", "months", "expected"),
    [
        (date(2026, 1, 31), 1, date(2026, 2, 28)),  # no 31 February: last day of month
        (date(2028, 1, 31), 1, date(2028, 2, 29)),  # leap year
        (date(2026, 3, 31), 1, date(2026, 4, 30)),
        (date(2026, 11, 15), 3, date(2027, 2, 15)),  # across the year
        (date(2026, 5, 10), 12, date(2027, 5, 10)),
    ],
)
def test_add_months(start: date, months: int, expected: date) -> None:
    assert add_months(start, months) == expected


def test_add_period_units() -> None:
    start = date(2026, 12, 7)
    assert add_period(start, 7, DurationUnit.DAYS) == date(2026, 12, 14)
    assert add_period(start, 2, DurationUnit.WEEKS) == date(2026, 12, 21)
    assert add_period(start, 1, DurationUnit.MONTHS) == date(2027, 1, 7)
    assert add_period(date(2028, 2, 29), 1, DurationUnit.YEARS) == date(2029, 2, 28)


def test_holiday_calendar() -> None:
    cal = HolidayCalendar(
        [
            Holiday(
                name="A", start=date(2026, 5, 1), end=date(2026, 5, 1), kind=HolidayKind.PUBLIC
            ),
            Holiday(
                name="B", start=date(2026, 5, 26), end=date(2026, 5, 29), kind=HolidayKind.PUBLIC
            ),
            Holiday(
                name="B arife",
                start=date(2026, 5, 25),
                end=date(2026, 5, 25),
                kind=HolidayKind.HALF_DAY,
            ),
            Holiday(
                name="R",
                start=date(2026, 7, 20),
                end=date(2026, 8, 31),
                kind=HolidayKind.COURT_RECESS,
            ),
        ]
    )
    assert cal.holiday(date(2026, 5, 1)) == "A"
    assert cal.holiday(date(2026, 5, 28)) == "B"
    assert cal.holiday(date(2026, 5, 25)) is None
    assert cal.half_day(date(2026, 5, 25)) == "B arife"
    recess = cal.recess(date(2026, 8, 31))
    assert recess is not None and recess.end == date(2026, 8, 31)
    assert cal.recess(date(2026, 9, 1)) is None  # the recess itself is not a holiday
    assert cal.holiday(date(2026, 7, 21)) is None
    assert cal.overlapping_recess(date(2026, 7, 1), date(2026, 7, 20)) is not None
    assert cal.overlapping_recess(date(2026, 9, 1), date(2026, 9, 30)) is None


def _cal() -> HolidayCalendar:
    return HolidayCalendar(
        [
            Holiday(
                name="H", start=date(2026, 12, 25), end=date(2026, 12, 25), kind=HolidayKind.PUBLIC
            )
        ]
    )


def test_subtract_period() -> None:
    assert subtract_period(date(2026, 3, 31), 1, DurationUnit.MONTHS) == date(2026, 2, 28)
    assert subtract_period(date(2027, 1, 15), 2, DurationUnit.MONTHS) == date(2026, 11, 15)
    assert subtract_period(date(2026, 12, 21), 2, DurationUnit.WEEKS) == date(2026, 12, 7)
    assert subtract_period(date(2026, 12, 21), 3, DurationUnit.DAYS) == date(2026, 12, 18)


def test_business_days_skip_weekends_and_holidays() -> None:
    cal = _cal()
    # Wed 23.12 + 3 working days: Thu 24, (Fri 25 holiday, Sat, Sun), Mon 28, Tue 29.
    assert add_business_days(date(2026, 12, 23), 3, cal.is_workday) == date(2026, 12, 29)
    assert add_business_days(date(2026, 12, 29), 3, cal.is_workday, backwards=True) == date(
        2026, 12, 23
    )


def test_roll() -> None:
    cal = _cal()
    assert roll(date(2026, 12, 25), cal.is_workday) == date(2026, 12, 28)
    assert roll(date(2026, 12, 27), cal.is_workday, backwards=True) == date(2026, 12, 24)
    assert roll(date(2026, 12, 24), cal.is_workday) == date(2026, 12, 24)
    assert cal.is_workday(date(2026, 12, 26), weekend=frozenset({6}))  # 6-day week: Saturday works
