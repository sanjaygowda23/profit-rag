"""Day-of-year <-> date helpers for a non-leap year (365 days)."""

MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun",
          "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
MONTH_NAMES = ["January", "February", "March", "April", "May", "June", "July",
               "August", "September", "October", "November", "December"]
DAYS_IN_MONTH = [31, 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31]
YEAR_DAYS = 365

# MONTH_START[m] = day-of-year of the 1st of month m (0-based month index)
MONTH_START = [1]
for _d in DAYS_IN_MONTH[:-1]:
    MONTH_START.append(MONTH_START[-1] + _d)


def month_index(token: str) -> int:
    """'jan', 'January', 'sept' -> 0-based month index."""
    return [m.lower() for m in MONTHS].index(token.strip().lower()[:3])


def month_range(m: int) -> tuple[int, int]:
    start = MONTH_START[m]
    return start, start + DAYS_IN_MONTH[m] - 1


def to_day(day: int, m: int) -> int:
    """(15, 7) -> 227. Raises ValueError for impossible dates such as 31 Feb."""
    if not 1 <= day <= DAYS_IN_MONTH[m]:
        raise ValueError(f"{day} {MONTHS[m]} is not a valid date "
                         f"({MONTH_NAMES[m]} has {DAYS_IN_MONTH[m]} days).")
    return MONTH_START[m] + day - 1


def from_day(n: int) -> tuple[int, int]:
    """227 -> (15, 7)."""
    if not 1 <= n <= YEAR_DAYS:
        raise ValueError(f"Day {n} is outside 1-{YEAR_DAYS}.")
    for m in range(11, -1, -1):
        if n >= MONTH_START[m]:
            return n - MONTH_START[m] + 1, m
    raise AssertionError("unreachable")


def label(n: int) -> str:
    """227 -> '15 Aug'."""
    d, m = from_day(n)
    return f"{d} {MONTHS[m]}"


def file_stem(n: int) -> str:
    return f"day_{n:03}"


def file_name(n: int) -> str:
    return f"{file_stem(n)}.xlsx"
