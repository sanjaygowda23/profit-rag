"""Step E: accuracy tests.

    python tests.py           # retrieve from Google Drive
    python tests.py --local   # retrieve from ./data (no Google setup needed)
"""
import argparse
import sys

import dates
from drive_helper import DriveStore, LocalStore
from pipeline import answer, rs
from query_parser import ParseError

# (query, expected (start, end), expected total)
CASES = [
    ("Give me the total profit for the first week of the year", (1, 7), 28),
    ("Total profit for January", (1, 31), 496),
    ("Profit in February", (32, 59), 1274),
    ("From 10 March to 20 March", (69, 79), 814),
    ("First quarter", (1, 90), 4095),
    ("Q1", (1, 90), 4095),
    ("Profit in December", (335, 365), 10850),
    ("Last 7 days of the year", (359, 365), 2534),
    ("Whole year", (1, 365), 66795),
    ("Profit on 15 Aug", (227, 227), 227),
    # extra rule coverage
    ("1 Jan to 7 Jan", (1, 7), 28),
    ("from 5 March till 10 March", (64, 69), 399),
    ("Jan 1-7", (1, 7), 28),
    ("profit on August 15th", (227, 227), 227),
    ("January to March", (1, 90), 4095),
    ("first week of March", (60, 66), 441),
    ("second half of the year", (182, 365), 50324),
    ("total profit", (1, 365), 66795),
    ("second week of February", (39, 45), 294),
    ("3rd week of the year", (15, 21), 126),
    ("fifth week of March", (88, 90), 267),
    ("profit for 2025", (1, 365), 66795),
]

# Wider phrasing coverage: (query, expected (start, end)). The expected total is the sum of
# the day numbers in the range, because the profit for day n is Rs. n.
# Every one of these must be answered by the rules, i.e. with 0 tokens.
RANGE_CASES = [
    ("What is the total profit for the second week?", (8, 14)),
    ("Profit in the last week of December", (359, 365)),
    ("Total profit for the month of March", (60, 90)),
    ("Profit between 1st Feb and 15th Feb", (32, 46)),
    ("Total profit from Jan 15 to Feb 15", (15, 46)),
    ("Profit for the first 100 days", (1, 100)),
    ("Profit for the first 3 months", (1, 90)),
    ("Profit in the last 2 weeks of the year", (352, 365)),
    ("Profit of the first two weeks", (1, 14)),
    ("How much profit in H1?", (1, 181)),
    ("Total profit till 15th March", (1, 74)),
    ("Profit since 1st October", (274, 365)),
    ("Profit up to the end of June", (1, 181)),
    ("profit after 20 Dec", (355, 365)),
    ("profit before April", (1, 90)),
    ("profit from August onwards", (213, 365)),
    ("profit on 01/01", (1, 1)),
    ("profit from 01-01-2025 to 07-01-2025", (1, 7)),
    ("profit from 2025-01-01 to 2025-01-07", (1, 7)),
    ("profit from day 1 to day 7", (1, 7)),
    ("days 10-20", (10, 20)),
    ("the 100th day", (100, 100)),
    ("profit for weeks 1 to 4", (1, 28)),
    ("Q1 and Q2", (1, 181)),
    ("first two quarters", (1, 181)),
    ("Profit in the last quarter", (274, 365)),
    ("everything after the first quarter", (91, 365)),
    ("first day of the year", (1, 1)),
    ("last day of February", (59, 59)),
    ("1st day of March", (60, 60)),
    ("Total profit in Jan, Feb and Mar", (1, 90)),
    ("first half of March", (60, 74)),
    ("second half of December", (350, 365)),
    ("the month after February", (60, 90)),
    ("3rd month", (60, 90)),
    ("may I know the profit for June", (152, 181)),
    ("profit from mid-March to mid-April", (74, 105)),
    ("first 15 days of January", (1, 15)),
    ("last 3 months of the year", (274, 365)),
    ("profit during the last 10 days", (356, 365)),
    ("from the start of the year to the end of March", (1, 90)),
    ("1st January to 7th January", (1, 7)),
    ("Jan 1 through Jan 31", (1, 31)),
    ("total profit for this year", (1, 365)),
    ("annual profit", (1, 365)),
    ("profit for the whole of 2025", (1, 365)),
    ("profit on Christmas", (359, 359)),
    ("New Year's Day to Republic Day", (1, 26)),
    ("Christmas to New Year's Eve", (359, 365)),
    ("Valentine's Day to Women's Day", (45, 67)),
    ("the two weeks before Christmas", (345, 358)),
    ("the ten days after Independence Day", (228, 237)),
    ("the 3 days around Christmas", (358, 360)),
    ("the week before Valentine's Day", (38, 44)),
    ("Diwali", (293, 293)),
    ("profit from Holi to Diwali", (73, 293)),
    ("profit in the week of Diwali", (293, 299)),
    ("Christmas week", (359, 365)),
    ("the week starting 10 March", (69, 75)),
    ("the week ending 15 Aug", (221, 227)),
    ("10 days from 5 March", (64, 73)),
    ("second fortnight of March", (74, 87)),
    ("Q1 to Q3", (1, 273)),
    ("first weekend of March", (60, 61)),          # 1 Mar 2025 is a Saturday
    ("the weekend after Holi", (74, 75)),          # Holi 14 Mar 2025 is a Friday
    ("the weekend before Christmas", (354, 355)),
    ("last weekend of the year", (361, 362)),
    ("summer", (60, 151)),                          # IMD seasons
    ("monsoon season", (152, 273)),
    ("year to date", (1, 365)),
    ("25 Jan to 5 Feb", (25, 36)),
    ("Feb 10 to Feb 20", (41, 51)),
    ("second quarter", (91, 181)),
]

# Vague questions must NOT be answered by a rule with a made-up size (they go to the LLM).
VAGUE_CASES = ["the days leading up to Diwali", "the festive season around Diwali", "profit around 15 Aug"]

# Breakdowns: (query, unit, expected per-period totals). Python must split the range and the
# rows must add up to the total. All 0 tokens.
BREAKDOWN_CASES = [
    ("month wise profit", "month",
     [sum(range(dates.month_range(m)[0], dates.month_range(m)[1] + 1)) for m in range(12)]),
    ("monthly profit", "month", None),
    ("profit by month", "month", None),
    ("profit for each month", "month", None),
    ("month-wise profit for Q1", "month", [496, 1274, 2325]),
    ("month-wise profit from 15 Jan to 15 Mar", "month", [391, 1274, 1005]),
    ("weekly profit for January", "week", [28, 77, 126, 175, 90]),
    ("quarterly profit", "quarter", [4095, 12376, 20930, 29394]),
]

# Must give a polite error, and must not spend any tokens doing it.
INVALID = ["31 Feb", "29 Feb", "31/02", "hello", "what's the weather like", "profit for 2027",
           "from 10 Mar to 5 Mar", "first 40 days of March", "first week of each quarter", "this month",
           "Nov to Jan"]


def _xlsx(*rows) -> bytes:
    import io
    from openpyxl import Workbook
    wb = Workbook()
    for r in rows:
        wb.active.append(list(r))
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def excel_layout_cases():
    """Every Excel layout the reader must accept -> expected (date, profit)."""
    import datetime
    from excel_io import build_xlsx
    return [
        ("generated file (Date | Profit, number)", build_xlsx(227), ("15 Aug", 227)),
        ("profit as text 'Rs. 1,234'", _xlsx(["Date", "Profit"], ["1 Jan", "Rs. 1,234"]), ("1 Jan", 1234)),
        ("real Excel date cell", _xlsx(["Date", "Profit"], [datetime.datetime(2025, 1, 1), 1]), ("1 Jan", 1)),
        ("single cell 'Date: 1 Jan, Profit: Rs. 1'", _xlsx(["Date: 1 Jan, Profit: Rs. 1"]), ("1 Jan", 1)),
    ]


def main():
    # Windows consoles/pipes may default to cp1252, which can't print "→".
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser()
    ap.add_argument("--local", action="store_true", help="read ./data instead of Google Drive")
    args = ap.parse_args()

    if args.local:
        from upload_files import write_local_files
        write_local_files()
        store = LocalStore()
    else:
        store = DriveStore()
    print(f"Data source: {store.source}\n")

    passed = failed = tokens = 0

    def report(ok, msg):
        nonlocal passed, failed
        passed += ok
        failed += not ok
        print(f"{'PASS' if ok else 'FAIL'}  {msg}")

    # 1. day <-> date mapping for all 365 days
    ok = all(dates.to_day(*dates.from_day(n)) == n for n in range(1, 366)) \
        and dates.label(59) == "28 Feb" and dates.label(60) == "1 Mar" and dates.label(365) == "31 Dec"
    report(ok, "day <-> date mapping (365 days)")

    # 1b. Excel layouts the reader supports
    from excel_io import read_xlsx
    for label, data, expected in excel_layout_cases():
        try:
            got = read_xlsx(data, label)
            report(got == expected, f"Excel layout: {label:42} -> {got}")
        except Exception as e:
            report(False, f"Excel layout: {label:42} -> raised {e}")

    # 2. valid queries: right range, right total, and 0 tokens (rules only)
    cases = CASES + [(q, r, sum(range(r[0], r[1] + 1))) for q, r in RANGE_CASES]
    for q, rng, expected in cases:
        try:
            a = answer(q, store)
            tokens += a.parse.total_tokens
            got = (a.parse.start, a.parse.end)
            report(got == rng and a.total == expected and a.parse.total_tokens == 0,
                   f"{q!r:58} -> {a.range_label:16} {rs(a.total):>11} "
                   f"[{a.parse.method}, {a.parse.total_tokens} tok]"
                   + ("" if got == rng and a.total == expected else f"  (expected {rng}, {rs(expected)})"))
        except Exception as e:
            report(False, f"{q!r:58} -> raised {type(e).__name__}: {e}")

    # 2b. month-wise / weekly / quarterly breakdowns
    for q, unit, expected in BREAKDOWN_CASES:
        try:
            a = answer(q, store)
            tokens += a.parse.total_tokens
            totals = [r[3] for r in a.breakdown]
            ok = (a.parse.group == unit and a.parse.total_tokens == 0 and sum(totals) == a.total
                  and (expected is None or totals == expected))
            report(ok, f"{q!r:58} -> {len(totals)} {unit} rows, total {rs(a.total)} [{a.parse.total_tokens} tok]"
                       + ("" if ok else f"  (got {totals}, expected {expected})"))
        except Exception as e:
            report(False, f"{q!r:58} -> raised {type(e).__name__}: {e}")

    # 2c. vague questions are left to the LLM, not guessed by a rule
    from query_parser import parse_rules
    for q in VAGUE_CASES:
        got = parse_rules(q)
        report(got is None, f"{q!r:58} -> {'left to the LLM' if got is None else f'rule guessed {got}'}")

    # 3. invalid queries must give a polite error, not an answer
    for q in INVALID:
        try:
            a = answer(q, store)
            tokens += a.parse.total_tokens
            report(False, f"{q!r:58} -> should be an error, got {rs(a.total)}")
        except ParseError as e:
            tokens += e.total_tokens
            report(e.total_tokens == 0, f"{q!r:58} -> error ({e.total_tokens} tok): {e}")

    print(f"\n{passed} passed, {failed} failed. Tokens used by tests: {tokens}")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
