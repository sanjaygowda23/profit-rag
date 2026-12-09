"""Parse -> retrieve -> compute. Shared by the Streamlit app and the tests."""
from dataclasses import dataclass

import dates
from drive_helper import BaseStore, Record
from query_parser import QUARTERS, ParseResult, parse


@dataclass
class Answer:
    query: str
    parse: ParseResult
    records: list[Record]

    @property
    def total(self) -> int:
        return sum(r.profit for r in self.records)  # Python does the maths

    @property
    def days(self) -> int:
        return len(self.records)

    @property
    def breakdown(self) -> list[tuple[str, int, int, int]]:
        """[(period label, start day, end day, total)] when the question asked month-wise etc."""
        unit = self.parse.group
        if not unit:
            return []

        def key(day):
            if unit == "month":
                return dates.from_day(day)[1]
            if unit == "week":
                return (day - 1) // 7
            return next(q for q, (lo, hi) in QUARTERS.items() if lo <= day <= hi)

        rows, group = [], []
        for r in self.records:
            if group and key(r.day) != key(group[0].day):
                rows.append(self._row(unit, key(group[0].day), group))
                group = []
            group.append(r)
        if group:
            rows.append(self._row(unit, key(group[0].day), group))
        return rows

    @staticmethod
    def _row(unit, k, recs):
        s, e = recs[0].day, recs[-1].day
        span = dates.label(s) if s == e else f"{dates.label(s)} – {dates.label(e)}"
        if unit == "month":
            full = (s, e) == dates.month_range(k)
            name = dates.MONTH_NAMES[k] if full else f"{dates.MONTH_NAMES[k]} ({span})"
        elif unit == "week":
            name = f"Week {k + 1} · {span}"
        else:
            name = f"Q{k}" if (s, e) == QUARTERS[k] else f"Q{k} ({span})"
        return name, s, e, sum(r.profit for r in recs)

    @property
    def range_label(self) -> str:
        if self.parse.start == self.parse.end:
            return dates.label(self.parse.start)
        return f"{dates.label(self.parse.start)} → {dates.label(self.parse.end)}"


def rs(n: int) -> str:
    return f"Rs. {n:,}"


def answer(query: str, store: BaseStore) -> Answer:
    p = parse(query)
    return Answer(query, p, store.get_profits(p.start, p.end))
