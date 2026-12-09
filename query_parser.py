"""Natural-language question -> (start_day, end_day).

Token budget, cheapest first:
  1. Rules (regex + a small calendar of fixed holidays)      -> 0 tokens
  2. Pre-filter: no date/period words at all -> polite error  -> 0 tokens
  3. LLM cache: the same question was already answered       -> 0 tokens
  4. LLM with a ~40-token prompt and a ~4-token reply ("3 Feb-9 Feb")
"""
import json
import os
import re
from dataclasses import dataclass
from pathlib import Path

import dates
import llm_client

DATA_YEAR = int(os.getenv("DATA_YEAR", "2025"))
CACHE_FILE = Path(__file__).resolve().parent / ".llm_cache.json"


class ParseError(ValueError):
    """Polite, user-facing error. Carries any tokens already spent."""

    def __init__(self, message, method="rules", input_tokens=0, output_tokens=0, estimated=False):
        super().__init__(message)
        self.method = method
        self.input_tokens = input_tokens
        self.output_tokens = output_tokens
        self.estimated = estimated

    @property
    def total_tokens(self):
        return self.input_tokens + self.output_tokens


@dataclass
class ParseResult:
    start: int
    end: int
    method: str  # "rules" | "cache" | "llm"
    input_tokens: int = 0
    output_tokens: int = 0
    estimated: bool = False
    group: str | None = None  # "month" | "week" | "quarter" for a breakdown ("month-wise profit")

    @property
    def total_tokens(self):
        return self.input_tokens + self.output_tokens


# "month-wise", "monthly", "by month", "per month", "each month", "month by month"
# (and the same for week / quarter). Not after "of": "first week of each month" is
# several separate periods, which stays a polite error.
GROUP = re.compile(r"(?<!of )\b(?:(month|week|quarter)[\s-]*(?:wise|by[\s-]*(?:month|week|quarter))"
                   r"|(month|week|quarter)ly|(?:by|per|each|every|for\s+each|for\s+every)\s+(month|week|quarter))\b"
                   r"(?:\s+(?:breakdown|split|basis|totals?))?")


# ================================================================ Layer 1: rules
MONTH = (r"(jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?"
         r"|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)\b")
NUM = r"(\d{1,2})(?:st|nd|rd|th)?"
TO = r"\s*(?:-|to|till|until|through|thru|and)\s*"
YEAR = r"\b(?:19|20)\d{2}\b"

# Fixed-date days (India + common international). Moving festivals (Diwali, Holi, Eid,
# Easter) change every year, so they are left to the LLM.
HOLIDAYS = [
    (r"new\s*year(?:'s|s)?\s*eve", "31 dec"),
    (r"(?:christmas|xmas)\s*eve", "24 dec"),
    (r"new\s*year(?:'s|s)?\s*day|new\s*year's", "1 jan"),
    (r"republic\s*day", "26 jan"),
    (r"valentine(?:'s|s)?(?:\s*day)?", "14 feb"),
    (r"(?:international\s+)?women(?:'s|s)?\s*day", "8 mar"),
    (r"april\s*fool(?:'s|s)?(?:\s*day)?", "1 apr"),
    (r"earth\s*day", "22 apr"),
    (r"(?:labou?r|may)\s*day", "1 may"),
    (r"(?:international\s+)?yoga\s*day", "21 jun"),
    (r"independence\s*day", "15 aug"),
    (r"teacher(?:'s|s)?\s*day", "5 sep"),
    (r"gandhi\s*jayanti", "2 oct"),
    (r"hallowe'?en", "31 oct"),
    (r"children(?:'s|s)?\s*day", "14 nov"),
    (r"christmas(?:\s*day)?|xmas", "25 dec"),
    (r"boxing\s*day", "26 dec"),
]
# Festivals whose date changes every year, for the data's year. The LLM does not know
# these reliably (gpt-4o-mini put Diwali 2025 in November), so the rules resolve them.
MOVING_HOLIDAYS = {
    2025: [
        (r"maha\s*shivaratri|shivaratri", "26 feb"),
        (r"holi", "14 mar"),
        (r"ugadi|gudi\s*padwa", "30 mar"),
        (r"eid(?:\s*al)?[-\s]*fitr|ramzan\s*eid|ramadan\s*eid", "31 mar"),
        (r"ram\s*navami", "6 apr"),
        (r"good\s*friday", "18 apr"),
        (r"easter(?:\s*sunday)?", "20 apr"),
        (r"bakrid|eid(?:\s*al)?[-\s]*adha", "7 jun"),
        (r"raksha\s*bandhan|rakhi", "9 aug"),
        (r"janmashtami|krishna\s*jayanti", "16 aug"),
        (r"ganesh\s*chaturthi|vinayaka\s*chaturthi", "27 aug"),
        (r"onam", "5 sep"),
        (r"navratri|navaratri", "22 sep to 1 oct"),
        (r"dussehra|dasara|vijayadashami", "2 oct"),
        (r"diwali|deepavali", "20 oct"),
        (r"guru\s*nanak\s*jayanti", "5 nov"),
        (r"makar\s*sankranti|sankranti|pongal", "14 jan"),
        (r"eid", "31 mar"),
    ],
}
WORD_NUMS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7,
             "eight": 8, "nine": 9, "ten": 10, "eleven": 11, "twelve": 12, "fifteen": 15,
             "twenty": 20, "thirty": 30, "forty": 40, "fifty": 50, "sixty": 60, "ninety": 90,
             "hundred": 100}
ORDINALS = {"first": 1, "1st": 1, "second": 2, "2nd": 2, "third": 3, "3rd": 3, "fourth": 4,
            "4th": 4, "fifth": 5, "5th": 5, "sixth": 6, "6th": 6, "seventh": 7, "7th": 7,
            "eighth": 8, "8th": 8, "ninth": 9, "9th": 9, "tenth": 10, "10th": 10,
            "eleventh": 11, "11th": 11, "twelfth": 12, "12th": 12, "last": 4}
QUARTERS = {1: (1, 90), 2: (91, 181), 3: (182, 273), 4: (274, 365)}

SHORT_A = re.compile(rf"\b{NUM}{TO}{NUM}\s*(?:of\s+)?\b{MONTH}")    # 1-7 Jan
SHORT_B = re.compile(rf"\b{MONTH}\s*{NUM}{TO}{NUM}\b")             # Jan 1-7
DATE = re.compile(rf"\b(?:{NUM}\s*(?:of\s+)?{MONTH}|{MONTH}\s*{NUM}\b)")  # 15 Aug, Aug 15
DAY_NUMS = re.compile(r"\bdays?\s*(\d{1,3})(?:\s*(?:-|to|till|until|through|thru|and)\s*(?:day\s*)?(\d{1,3}))?\b"
                      r"|\b(\d{1,3})(?:st|nd|rd|th)\s+day\b")
WEEK_NUMS = re.compile(r"\bweeks?\s*(\d{1,2})(?:\s*(?:-|to|till|until|through|thru|and)\s*(?:week\s*)?(\d{1,2}))?\b")
RELATIVE = re.compile(r"(?:(\d{1,3})\s+)?(days?|weeks?|fortnights?)\s+(before|preceding|leading\s+up\s+to|"
                      r"after|following|around)\s+(?:the\s+)?$")
SPAN_FROM = re.compile(r"(?:(\d{1,3})\s+)?(days?|weeks?|fortnights?)\s+(?:starting|beginning|commencing|from|of)"
                       r"(?:\s+(?:on|from|with))?\s+(?:the\s+)?$")      # "week of 20 oct", "10 days from 5 mar"
SPAN_TO = re.compile(r"(?:(\d{1,3})\s+)?(days?|weeks?|fortnights?)\s+(?:ending|up\s+to|till|until)(?:\s+on)?\s+(?:the\s+)?$")
SPAN_AFTER = re.compile(r"^\s*(?:'s\s+)?(week|fortnight)\b")                # "25 dec week"
WEEKEND_NTH = re.compile(rf"\b(first|1st|second|2nd|third|3rd|fourth|4th|fifth|5th|last)\s+weekend\b"
                         rf"(?:\s+of\s+(?:the\s+)?(?:year|{MONTH}))?")
WEEKEND_REL = re.compile(r"\bweekend\s+(before|after|of)\s+(?:the\s+)?$")
QUARTER_SPAN = re.compile(rf"\bq([1-4]){TO}q([1-4])\b")
SEASONS = re.compile(r"\b(winter|summer|pre-?monsoon|monsoon|rainy\s+season|post-?monsoon|autumn)\b")
# India Meteorological Department seasons: winter Jan-Feb, summer Mar-May, monsoon Jun-Sep,
# post-monsoon Oct-Dec.
SEASON_RANGE = {"winter": (1, 59), "summer": (60, 151), "premonsoon": (60, 151), "pre-monsoon": (60, 151),
                "monsoon": (152, 273), "rainy season": (152, 273), "postmonsoon": (274, 365),
                "post-monsoon": (274, 365), "autumn": (274, 365)}
# Words that make a single date vague ("the festive season around Diwali"): the LLM decides the size.
VAGUE = re.compile(r"\b(?:around|near|about|roughly|approximately|seasons?|festive|period|time)\b")
MULTI = re.compile(r"\b(?:each|every|all\s+the)\s+(?:weeks?|months?|quarters?|weekends?|mondays?|sundays?)\b")
NO_TODAY = re.compile(r"\b(?:today|yesterday|tomorrow|tonight|(?:this|current|next|previous)\s+(?:week|month|quarter))\b")
MONTH_NEXT = re.compile(rf"\bmonth\s+(before|after)\s+{MONTH}")
FIRST_LAST = re.compile(
    rf"\b(first|1st|opening|last|final|past|closing)\s+(?:(\d{{1,3}})\s+)?(days?|weeks?|fortnights?|months?|quarters?)\b"
    rf"(?:\s+of\s+(?:the\s+)?(?:year|{MONTH}))?")
NTH = re.compile(
    rf"\b(second|2nd|third|3rd|fourth|4th|fifth|5th|sixth|6th|seventh|7th|eighth|8th|ninth|9th|tenth|10th|"
    rf"eleventh|11th|twelfth|12th)\s+(week|month|fortnight)\b(?:\s+of\s+(?:the\s+)?(?:year|{MONTH}))?")
QUARTER = re.compile(r"\bq([1-4])\b|\b(first|second|third|fourth|last|1st|2nd|3rd|4th)\s+quarter\b")
HALF = re.compile(rf"\bh([12])\b|\b(first|second|last|1st|2nd)\s+half\b(?:\s+of\s+(?:the\s+)?(?:year|{MONTH}))?")
MONTH_SPAN = re.compile(rf"\b{MONTH}{TO}\b{MONTH}")
PERIOD_WORDS = re.compile(r"\b(?:weeks?|days?|fortnights?|weekends?|quarters?|halfs?|halves|months)\b")
WHOLE_YEAR = re.compile(
    r"\b(?:whole|full|entire|complete|total|this)\s+(?:of\s+the\s+)?year\b|\bannual\b|\byearly\b"
    r"|\ball\s+(?:365\s+)?days\b|\b(?:for|in|of|over)\s+the\s+year\W*$|\byear\s+to\s+date\b|\bytd\b"
    r"|^\W*(?:what\s+is\s+)?(?:the\s+)?total\s+profit\W*$")

# Words just before / after a period that turn it into an open range.
TILL = re.compile(r"\b(?:till|until|upto|up\s+to|through|thru|ending(?:\s+on)?|by)\s+(?:the\s+)?$")
BEFORE = re.compile(r"\b(?:before|prior\s+to)\s+(?:the\s+)?$")
SINCE = re.compile(r"\b(?:since|from|starting(?:\s+(?:from|on))?|beginning(?:\s+(?:from|on))?|as\s+of)\s+(?:the\s+)?$")
AFTER = re.compile(r"\b(?:after|following)\s+(?:the\s+)?$")
ONWARDS = re.compile(r"^\s*(?:onwards?|and\s+after)\b")


def _err(msg):
    raise ParseError(msg)


def _span(start: int, end: int) -> tuple[int, int]:
    if not (1 <= start <= 365 and 1 <= end <= 365):
        _err("That range goes outside the year (1 Jan - 31 Dec).")
    if start > end:
        _err(f"The start date ({dates.label(start)}) is after the end date ({dates.label(end)}). "
             f"Please swap them.")
    return start, end


def _day(num, month_tok) -> int:
    try:
        return dates.to_day(int(num), dates.month_index(month_tok))
    except ValueError as e:
        raise ParseError(str(e)) from None


def _directional(t: str, m: re.Match, lo: int, hi: int) -> tuple[int, int]:
    """'till X' -> 1..X, 'since X' -> X..365, 'before X' / 'after X' exclusive."""
    before, after = t[:m.start()], t[m.end():]
    if TILL.search(before):
        return _span(1, hi)
    if BEFORE.search(before):
        return _span(1, lo - 1)
    if SINCE.search(before) or ONWARDS.search(after):
        return _span(lo, 365)
    if AFTER.search(before):
        return _span(hi + 1, 365)
    return _span(lo, hi)


def _check_year(y: int):
    if y != DATA_YEAR:
        _err(f"Data is only available for {DATA_YEAR} (365 days, 1 Jan - 31 Dec). There is no data for {y}.")


def _numeric_date(a: int, b: int) -> str:
    """dd/mm (Indian order); falls back to mm/dd when dd/mm is impossible."""
    day, mon = (a, b) if b <= 12 else (b, a)
    if not 1 <= mon <= 12:
        _err(f"{a}/{b} is not a valid date.")
    try:
        dates.to_day(day, mon - 1)
    except ValueError as e:
        raise ParseError(str(e)) from None
    return f" {day} {dates.MONTHS[mon - 1].lower()} "


def _normalise(query: str) -> tuple[str, bool]:
    t = " " + query.lower().replace("–", "-").replace("—", "-").replace("’", "'") + " "
    t = re.sub(r"\bmay\s+(i|we|you|be|have|know)\b", r"could \1", t)        # "may I know"
    for pat, repl in HOLIDAYS + MOVING_HOLIDAYS.get(DATA_YEAR, []):
        t = re.sub(rf"\b(?:the\s+)?{pat}\b", f" {repl} ", t)
    t = re.sub(r"\b(?:the\s+)?(?:start|beginning)\s+of\s+(?:the\s+)?year\b", " 1 jan ", t)
    t = re.sub(r"\b(?:the\s+)?(?:end|close)\s+of\s+(?:the\s+)?year\b", " 31 dec ", t)
    t = re.sub(rf"\b(?:the\s+)?(?:start|beginning)\s+of\s+(?:the\s+month\s+of\s+)?{MONTH}",
               lambda m: f" 1 {m[1]} ", t)
    t = re.sub(rf"\b(?:the\s+)?end\s+of\s+(?:the\s+month\s+of\s+)?{MONTH}",
               lambda m: f" {dates.DAYS_IN_MONTH[dates.month_index(m[1])]} {m[1]} ", t)
    t = re.sub(rf"\b(?:mid-?|middle\s+of\s+){MONTH}", lambda m: f" 15 {m[1]} ", t)
    t = re.sub(rf"\b(\d{{1,2}})(?:st|nd|rd|th)?\s+day\s+of\s+(?:the\s+month\s+of\s+)?{MONTH}",
               lambda m: f" {m[1]} {m[2]} ", t)                               # "1st day of March"
    t = re.sub(r"\b(?:the\s+)?month\s+of\s+", " ", t)                          # "the month of March"

    year_seen = False

    def iso(m):
        nonlocal year_seen
        year_seen = True
        _check_year(int(m[1]))
        return _numeric_date(int(m[3]), int(m[2]))

    def dmy(m):
        nonlocal year_seen
        year_seen = True
        y = int(m[3])
        _check_year(y + 2000 if y < 100 else y)
        return _numeric_date(int(m[1]), int(m[2]))

    t = re.sub(r"\b(\d{4})-(\d{1,2})-(\d{1,2})\b", iso, t)                     # 2025-01-07
    t = re.sub(r"\b(\d{1,2})[/.-](\d{1,2})[/.-](\d{2}|\d{4})\b", dmy, t)        # 07-01-2025, 7/1/25
    t = re.sub(r"\b(\d{1,2})/(\d{1,2})\b", lambda m: _numeric_date(int(m[1]), int(m[2])), t)  # 7/1

    t = re.sub(r"\ba\s+couple\s+of\b", "2", t)
    t = re.sub(rf"\b({'|'.join(WORD_NUMS)})\b", lambda m: str(WORD_NUMS[m[1]]), t)

    for y in re.findall(YEAR, t):
        year_seen = True
        _check_year(int(y))
    t = re.sub(YEAR, " ", t)
    return re.sub(r"\s+", " ", t).strip(), year_seen


def _weekends(lo: int, hi: int) -> list[tuple[int, int]]:
    """(Saturday, Sunday) day numbers for Saturdays from day lo to day hi, in DATA_YEAR."""
    import datetime
    first = datetime.date(DATA_YEAR, 1, 1)
    out = []
    for d in range(lo, hi + 1):
        if (first + datetime.timedelta(days=d - 1)).weekday() == 5:
            out.append((d, min(d + 1, 365)))
    return out


def parse_rules(query: str):
    """Return (start, end), None if no rule matched, or raise ParseError."""
    t, year_seen = _normalise(query)

    if MULTI.search(t):
        _err("I can only add up one continuous date range. Please ask for one period at a time, "
             "e.g. 'first week of January'.")
    if NO_TODAY.search(t):
        _err(f"The data has no 'today': it covers 1 Jan - 31 Dec {DATA_YEAR}. "
             "Please name the dates, e.g. 'December' or '1 Dec to 7 Dec'.")

    # --- weekends (Saturday + Sunday, from the DATA_YEAR calendar)
    if m := WEEKEND_NTH.search(t):
        lo, hi = dates.month_range(dates.month_index(m[2])) if m[2] else (1, 365)
        ws = _weekends(lo, hi)
        k = ORDINALS[m[1]] if m[1] != "last" else len(ws)
        if not 1 <= k <= len(ws):
            _err(f"There is no {m[1]} weekend in that period.")
        return ws[k - 1]

    # --- explicit day / week numbers: "day 1 to day 7", "the 100th day", "weeks 1-4"
    if m := DAY_NUMS.search(t):
        a = int(m[1] or m[3])
        return _span(a, int(m[2]) if m[2] else a)
    if m := WEEK_NUMS.search(t):
        a, b = int(m[1]), int(m[2] or m[1])
        if not (1 <= a <= b <= 53):
            _err("Weeks run from 1 to 53.")
        return _span(7 * (a - 1) + 1, min(7 * b, 365))

    # --- explicit dates: "1-7 Jan", "Jan 1-7", "10 Mar to 20 Mar", "till 15 Mar"
    if m := SHORT_A.search(t):
        return _span(_day(m[1], m[3]), _day(m[2], m[3]))
    if m := SHORT_B.search(t):
        return _span(_day(m[2], m[1]), _day(m[3], m[1]))
    found = list(DATE.finditer(t))
    if len(found) > 2:
        return None
    if len(found) == 2:
        d = [_day(f[1], f[2]) if f[1] else _day(f[4], f[3]) for f in found]
        return _span(d[0], d[1])
    if len(found) == 1:
        f = found[0]
        d = _day(f[1], f[2]) if f[1] else _day(f[4], f[3])
        before, after = t[:f.start()], t[f.end():]
        unit_days = {"d": 1, "w": 7, "f": 14}
        if r := WEEKEND_REL.search(before):                 # "the weekend after 14 mar"
            if r[1] == "before":
                ws = [w for w in _weekends(1, d) if w[1] < d]
                pick = ws[-1] if ws else None
            else:                                           # "after": next one; "of": the one containing d
                ws = _weekends(d + 1 if r[1] == "after" else max(1, d - 1), 365)
                pick = ws[0] if ws else None
            if not pick:
                _err("There is no such weekend inside the year.")
            return pick
        if r := SPAN_FROM.search(before):                   # "week of 20 oct", "10 days from 5 mar"
            n = int(r[1] or 1) * unit_days[r[2][0]]
            return _span(d, d + n - 1)
        if r := SPAN_TO.search(before):                     # "week ending 15 aug"
            n = int(r[1] or 1) * unit_days[r[2][0]]
            return _span(d - n + 1, d)
        if r := SPAN_AFTER.search(after):                   # "25 dec week" (Christmas week)
            return _span(d, d + unit_days[r[1][0]] - 1)
        if r := RELATIVE.search(before):                    # "2 weeks before 25 dec"
            if not r[1] and r[2].endswith("s"):             # "the days leading up to X": size unknown
                return None
            n = int(r[1] or 1) * {"d": 1, "w": 7, "f": 14}[r[2][0]]
            kind = r[3]
            if kind == "around":
                return _span(d - (n - 1) // 2, d + n // 2)
            if kind in ("after", "following"):
                return _span(d + 1, d + n)
            return _span(d - n, d - 1)
        if PERIOD_WORDS.search(t) or VAGUE.search(t):     # "the week of 15 Aug", "season around 20 oct"
            return None
        return _directional(t, f, d, d)

    # --- "the month after February"
    if m := MONTH_NEXT.search(t):
        k = dates.month_index(m[2]) + (1 if m[1] == "after" else -1)
        if not 0 <= k <= 11:
            _err("That month is outside the year.")
        return dates.month_range(k)

    # --- seasons (IMD)
    if m := SEASONS.search(t):
        return SEASON_RANGE[re.sub(r"\s+", " ", m[1])]

    # --- quarter ranges: "Q1 to Q3"
    if m := QUARTER_SPAN.search(t):
        return _span(QUARTERS[int(m[1])][0], QUARTERS[int(m[2])][1])

    # --- several quarters: "Q1 and Q2"
    qs = sorted({int(q[1]) if q[1] else ORDINALS[q[2]] for q in QUARTER.finditer(t)})
    if len(qs) >= 2:
        if qs != list(range(qs[0], qs[-1] + 1)):
            return None
        return QUARTERS[qs[0]][0], QUARTERS[qs[-1]][1]

    # --- first / last N days|weeks|fortnights|months|quarters (of the year | of a month)
    if m := FIRST_LAST.search(t):
        first = m[1] in ("first", "1st", "opening")
        n = int(m[2] or 1)
        unit = m[3].rstrip("s")
        if m[4]:
            if unit in ("month", "quarter"):
                return None
            lo, hi = dates.month_range(dates.month_index(m[4]))
        else:
            lo, hi = 1, 365
        if unit == "month":
            if not 1 <= n <= 12:
                _err("A year has 12 months.")
            lo2, hi2 = (1, dates.month_range(n - 1)[1]) if first else (dates.month_range(12 - n)[0], 365)
        elif unit == "quarter":
            if not 1 <= n <= 4:
                _err("A year has 4 quarters.")
            lo2, hi2 = (1, QUARTERS[n][1]) if first else (QUARTERS[5 - n][0], 365)
        else:
            k = n * {"day": 1, "week": 7, "fortnight": 14}[unit]
            if not 1 <= k <= hi - lo + 1:
                _err(f"Cannot take {k} days from a period of {hi - lo + 1} days.")
            lo2, hi2 = (lo, lo + k - 1) if first else (hi - k + 1, hi)
        return _directional(t, m, lo2, hi2)

    # --- second..twelfth week / month
    if m := NTH.search(t):
        k = ORDINALS[m[1]]
        if m[2] == "month":
            if m[3]:
                return None
            return _directional(t, m, *dates.month_range(k - 1))
        lo, hi = dates.month_range(dates.month_index(m[3])) if m[3] else (1, 365)
        size = 14 if m[2] == "fortnight" else 7
        start = lo + size * (k - 1)
        if start > hi:
            _err(f"There is no {m[1]} {m[2]} in that period.")
        return _directional(t, m, start, min(start + size - 1, hi))

    # --- one quarter / one half
    if m := QUARTER.search(t):
        return _directional(t, m, *QUARTERS[int(m[1]) if m[1] else ORDINALS[m[2]]])
    if m := HALF.search(t):
        first = m[1] == "1" or m[2] in ("first", "1st")
        if m[3]:
            lo, hi = dates.month_range(dates.month_index(m[3]))
            mid = lo + (hi - lo + 1) // 2 - 1
            return (lo, mid) if first else (mid + 1, hi)
        return _directional(t, m, *((1, 181) if first else (182, 365)))

    # A period word the rules above didn't understand: let the LLM decide.
    if PERIOD_WORDS.search(t):
        return None

    # --- months: "March", "January to March", "Jan, Feb and Mar", "till June"
    months = list(re.finditer(rf"\b{MONTH}", t))
    if len(months) == 2 and (m := MONTH_SPAN.search(t)):
        return _span(dates.month_range(dates.month_index(m[1]))[0],
                     dates.month_range(dates.month_index(m[2]))[1])
    if len(months) == 1:
        return _directional(t, months[0], *dates.month_range(dates.month_index(months[0][1])))
    if months:
        idx = sorted({dates.month_index(x[1]) for x in months})
        if idx == list(range(idx[0], idx[-1] + 1)):
            return dates.month_range(idx[0])[0], dates.month_range(idx[-1])[1]
        return None

    if WHOLE_YEAR.search(t) or year_seen:                  # "whole year", "profit for 2025"
        return 1, 365
    return None


# ================================================================ pre-filter
SIGNAL = re.compile(
    rf"\d|\b{MONTH}|\b(?:days?|weeks?|weekends?|months?|quarters?|half|halves|years?|annual|yearly|"
    r"fortnights?|seasons?|summer|winter|monsoon|spring|autumn|festivals?|holidays?|eve|vacation|"
    r"diwali|deepavali|holi|eid|easter|pongal|onam|navratri|dussehra|ugadi|sankranti|ramzan|"
    r"till|until|since|between|during|around|through|q[1-4]|h[12])\b")


# ================================================================ Layer 2: LLM
# Measured on gpt-4o-mini: ~37 prompt tokens + ~4 reply tokens. The model replies with
# dates ("3 Feb-9 Feb"), which it gets right far more often than day-of-year numbers;
# the code converts the dates to day numbers.
PROMPT = "{q}\nAnswer only the date range, like 3 Feb-9 Feb (India, non-leap year), or none."
REPLY_DATE = re.compile(rf"(\d{{1,2}})\s*(?:st|nd|rd|th)?\s*(?:of\s+)?{MONTH}")


def _cache_key(q: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9' ]", " ", q.lower())).strip()


def _load_cache() -> dict:
    try:
        return json.loads(CACHE_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


_cache = _load_cache()


def _remember(key: str, value: dict):
    _cache[key] = value
    try:
        CACHE_FILE.write_text(json.dumps(_cache, indent=0), encoding="utf-8")
    except OSError:
        pass


def clear_llm_cache():
    _cache.clear()
    CACHE_FILE.unlink(missing_ok=True)


def parse_llm(query: str) -> ParseResult:
    """`query` should be the normalised text: holidays are already dates, so the prompt
    is shorter and the model doesn't have to know festival dates."""
    key = _cache_key(query)
    if key in _cache:                                      # repeat question: 0 tokens
        hit = _cache[key]
        if "error" in hit:
            raise ParseError(hit["error"], method="cache")
        return ParseResult(hit["start"], hit["end"], "cache")

    try:
        r = llm_client.ask(PROMPT.replace("{q}", query))
    except llm_client.LLMNotConfigured:
        raise ParseError("Sorry, I couldn't find a date range in that question, and no LLM "
                         "is configured for harder questions. Try e.g. '1 Jan to 7 Jan'.") from None
    except Exception as e:  # network / auth / quota errors from the provider
        if "429" in str(e):
            raise ParseError("The LLM is busy right now (free-tier rate limit). Please try again "
                             "in a minute, or rephrase as a date range like '1 Jan to 7 Jan'.",
                             method="llm") from None
        raise ParseError(f"The LLM request failed: {e}", method="llm") from None

    tok = dict(method="llm", input_tokens=r.input_tokens,
               output_tokens=r.output_tokens, estimated=r.estimated)
    found = REPLY_DATE.findall(r.text.lower())
    try:
        if not found:
            raise ValueError("Sorry, I couldn't find a date range between 1 Jan and 31 Dec in that question.")
        days = [dates.to_day(int(d), dates.month_index(mo)) for d, mo in found[:2]]
        start, end = days[0], days[-1]
        if start > end:
            raise ValueError("That range crosses the end of the year; the data covers 1 Jan - 31 Dec only.")
    except ValueError as e:
        _remember(key, {"error": str(e)})
        raise ParseError(str(e), **tok) from None
    _remember(key, {"start": start, "end": end})
    return ParseResult(start, end, **tok)


# ================================================================ entry point
def parse(query: str) -> ParseResult:
    query = (query or "").strip()
    if not query:
        raise ParseError("Please type a question.")

    # Breakdown request: take the grouping out, parse the rest as a normal range.
    if m := GROUP.search(query.lower()):
        unit = m[1] or m[2] or m[3]
        rest = (query.lower()[:m.start()] + " " + query.lower()[m.end():]).strip()
        rng = parse_rules(rest)
        if rng is None and not SIGNAL.search(_normalise(rest)[0]):
            rng = (1, 365)                                 # "monthly profit" -> the whole year
        if rng is not None:
            return ParseResult(rng[0], rng[1], "rules", group=unit)
        r = parse_llm(_normalise(rest)[0])
        r.group = unit
        return r

    rng = parse_rules(query)
    if rng is not None:
        return ParseResult(rng[0], rng[1], "rules")
    normalised = _normalise(query)[0]
    if not SIGNAL.search(normalised):
        raise ParseError("I couldn't find a date or period in that question. "
                         "Try e.g. 'first week of the year' or '1 Jan to 7 Jan'.")
    return parse_llm(normalised)
