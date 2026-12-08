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

INVALID = ["31 Feb", "29 Feb", "hello", "profit for 2027", "from 10 Mar to 5 Mar"]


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

    # 2. valid queries
    for q, rng, expected in CASES:
        try:
            a = answer(q, store)
            tokens += a.parse.total_tokens
            got = (a.parse.start, a.parse.end)
            report(got == rng and a.total == expected,
                   f"{q!r:58} -> {a.range_label:16} {rs(a.total):>11} "
                   f"[{a.parse.method}, {a.parse.total_tokens} tok]"
                   + ("" if got == rng and a.total == expected else f"  (expected {rng}, {rs(expected)})"))
        except Exception as e:
            report(False, f"{q!r:58} -> raised {type(e).__name__}: {e}")

    # 3. invalid queries must give a polite error, not an answer
    for q in INVALID:
        try:
            a = answer(q, store)
            tokens += a.parse.total_tokens
            report(False, f"{q!r:58} -> should be an error, got {rs(a.total)}")
        except ParseError as e:
            tokens += e.total_tokens
            report(True, f"{q!r:58} -> error: {e}")

    print(f"\n{passed} passed, {failed} failed. Tokens used by tests: {tokens}")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
