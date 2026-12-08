"""Parse -> retrieve -> compute. Shared by the Streamlit app and the tests."""
from dataclasses import dataclass

import dates
from drive_helper import BaseStore, Record
from query_parser import ParseResult, parse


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
    def range_label(self) -> str:
        if self.parse.start == self.parse.end:
            return dates.label(self.parse.start)
        return f"{dates.label(self.parse.start)} → {dates.label(self.parse.end)}"


def rs(n: int) -> str:
    return f"Rs. {n:,}"


def answer(query: str, store: BaseStore) -> Answer:
    p = parse(query)
    return Answer(query, p, store.get_profits(p.start, p.end))
