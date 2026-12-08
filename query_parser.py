"""Natural-language question -> (start_day, end_day).

Layer 1: regex rules (0 tokens).  Layer 2: tiny LLM prompt (only if rules fail).
"""
import json
import os
import re
from dataclasses import dataclass

import dates
import llm_client

DATA_YEAR = int(os.getenv("DATA_YEAR", "2025"))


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
    method: str  # "rules" | "llm"
    input_tokens: int = 0
    output_tokens: int = 0
    estimated: bool = False

    @property
    def total_tokens(self):
        return self.input_tokens + self.output_tokens


# ---------------------------------------------------------------- Layer 1: rules
MONTH = (r"(jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?"
         r"|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)\b")
NUM = r"(\d{1,2})(?:st|nd|rd|th)?"
TO = r"\s*(?:-|to|till|until|through|thru|and)\s*"
YEAR = r"\b(?:19|20)\d{2}\b"

SHORT_A = re.compile(rf"\b{NUM}{TO}{NUM}\s*(?:of\s+)?\b{MONTH}")     # 1-7 Jan, 1st to 7th of January
SHORT_B = re.compile(rf"\b{MONTH}\s*{NUM}{TO}{NUM}\b")              # Jan 1-7
DATE = re.compile(rf"\b(?:{NUM}\s*(?:of\s+)?{MONTH}|{MONTH}\s*{NUM}\b)")  # 15 Aug, Aug 15
FIRST_LAST = re.compile(
    rf"\b(first|1st|last|final)\s+(?:(\d{{1,3}})\s+days?|(week|fortnight|month))"
    rf"(?:\s+of\s+(?:the\s+)?(?:year|{MONTH}))?")
NTH_WEEK = re.compile(
    rf"\b(first|1st|second|2nd|third|3rd|fourth|4th|fifth|5th)\s+week"
    rf"(?:\s+of\s+(?:the\s+)?(?:year|{MONTH}))?")
PERIOD_WORDS = re.compile(r"\b(?:weeks?|days?|fortnights?|weekends?|quarters?|halfs?|halves)\b")
QUARTER = re.compile(r"\bq([1-4])\b|\b(first|second|third|fourth|last|1st|2nd|3rd|4th)\s+quarter")
HALF = re.compile(r"\b(first|second|last|1st|2nd)\s+half")
MONTH_SPAN = re.compile(rf"\b{MONTH}{TO}\b{MONTH}")
WHOLE_YEAR = re.compile(
    r"\b(?:whole|full|entire|complete|total)\s+year\b|\bannual\b|\byearly\b|\ball\s+(?:365\s+)?days\b"
    r"|\b(?:for|in|of|over)\s+the\s+year\W*$|^\W*(?:what\s+is\s+)?(?:the\s+)?total\s+profit\W*$")

QUARTERS = {1: (1, 90), 2: (91, 181), 3: (182, 273), 4: (274, 365)}
ORDINAL = {"first": 1, "1st": 1, "second": 2, "2nd": 2, "third": 3, "3rd": 3,
           "fourth": 4, "4th": 4, "fifth": 5, "5th": 5, "last": 4}


def _span(start: int, end: int) -> tuple[int, int]:
    if start > end:
        raise ParseError(f"The start date ({dates.label(start)}) is after the end date "
                         f"({dates.label(end)}). Please swap them.")
    return start, end


def _day(num: str, month_tok: str) -> int:
    try:
        return dates.to_day(int(num), dates.month_index(month_tok))
    except ValueError as e:
        raise ParseError(str(e)) from None


def parse_rules(query: str):
    """Return (start, end), None if no rule matched, or raise ParseError."""
    t = query.lower().replace("–", "-").replace("—", "-")

    # A year is allowed only if it is the data's year; the data covers one year.
    years = re.findall(YEAR, t)
    for y in years:
        if int(y) != DATA_YEAR:
            raise ParseError(f"Data is only available for {DATA_YEAR} (365 days, 1 Jan - 31 Dec). "
                             f"There is no data for {y}.")
    t = re.sub(YEAR, " ", t)
    if years and not re.search(r"[a-z]{2,}", re.sub(r"\b(?:what|is|was|the|total|profit|for|in|of|"
                                                    r"give|me|show|tell|year)\b", " ", t)):
        return 1, 365  # "profit for 2025"

    if m := SHORT_A.search(t):            # 1-7 Jan
        return _span(_day(m[1], m[3]), _day(m[2], m[3]))
    if m := SHORT_B.search(t):            # Jan 1-7
        return _span(_day(m[2], m[1]), _day(m[3], m[1]))

    found = list(DATE.finditer(t))        # explicit dates
    if len(found) in (1, 2):
        days = [_day(f[1], f[2]) if f[1] else _day(f[4], f[3]) for f in found]
        return _span(days[0], days[-1])
    if len(found) > 2:
        return None

    if m := FIRST_LAST.search(t):         # first week, last 7 days, first 10 days of March
        which, n_days, unit, month_tok = m[1], m[2], m[3], m[4]
        n = int(n_days) if n_days else {"week": 7, "fortnight": 14}.get(unit)
        if unit == "month":
            return dates.month_range(0 if which in ("first", "1st") else 11)
        lo, hi = dates.month_range(dates.month_index(month_tok)) if month_tok else (1, 365)
        if n < 1 or n > hi - lo + 1:
            raise ParseError(f"Cannot take {n} days from a period of {hi - lo + 1} days.")
        return (lo, lo + n - 1) if which in ("first", "1st") else (hi - n + 1, hi)

    if m := NTH_WEEK.search(t):           # second week of February, 3rd week of the year
        k, month_tok = ORDINAL[m[1]], m[2]
        lo, hi = dates.month_range(dates.month_index(month_tok)) if month_tok else (1, 365)
        start = lo + 7 * (k - 1)
        if start > hi:
            raise ParseError(f"{dates.MONTH_NAMES[dates.month_index(month_tok)]} has no {m[1]} week.")
        return start, min(start + 6, hi)

    if m := QUARTER.search(t):
        return QUARTERS[int(m[1]) if m[1] else ORDINAL[m[2]]]

    if m := HALF.search(t):
        return (1, 181) if m[1] in ("first", "1st") else (182, 365)

    # A period word the rules above didn't understand (e.g. "last 2 weeks of March"):
    # let the LLM decide instead of guessing a whole month.
    if PERIOD_WORDS.search(t):
        return None

    months = re.findall(rf"\b{MONTH}", t)
    if len(months) == 1:
        return dates.month_range(dates.month_index(months[0]))
    if len(months) == 2 and (m := MONTH_SPAN.search(t)):
        return _span(dates.month_range(dates.month_index(m[1]))[0],
                     dates.month_range(dates.month_index(m[2]))[1])
    if months:
        return None

    if WHOLE_YEAR.search(t):
        return 1, 365
    return None


# ---------------------------------------------------------------- Layer 2: LLM
PROMPT = ('Convert the query to day-of-year numbers (1-365, non-leap year).\n'
          'Reply ONLY JSON: {"start":N,"end":N}. If invalid: {"error":"reason"}\n'
          'Query: ')


def parse_llm(query: str) -> ParseResult:
    try:
        r = llm_client.ask(PROMPT + query)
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
    m = re.search(r"\{.*?\}", r.text, re.S)
    try:
        data = json.loads(m.group()) if m else None
    except json.JSONDecodeError:
        data = None
    if not isinstance(data, dict):
        raise ParseError("Sorry, I couldn't understand the date range in that question.", **tok)
    if "error" in data:
        raise ParseError(f"Sorry, I can't answer that: {data['error']}", **tok)

    start, end = data.get("start"), data.get("end")
    if not (isinstance(start, int) and isinstance(end, int) and 1 <= start <= end <= 365):
        raise ParseError("Sorry, that question doesn't map to a valid date range "
                         "between 1 Jan and 31 Dec.", **tok)
    return ParseResult(start, end, **tok)


# ---------------------------------------------------------------- entry point
def parse(query: str) -> ParseResult:
    query = (query or "").strip()
    if not query:
        raise ParseError("Please type a question.")
    rng = parse_rules(query)
    if rng is not None:
        return ParseResult(rng[0], rng[1], "rules")
    return parse_llm(query)
