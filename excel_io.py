"""Build and read the per-day Excel files.

Each day_NNN.xlsx has one sheet "Profit":
    | Date  | Profit |
    | 1 Jan | Rs. 1  |   (Profit is a number cell shown with an "Rs." format)
"""
import datetime
import io
import re

from openpyxl import Workbook, load_workbook

import dates

XLSX_MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
_NUM_RE = re.compile(r"(\d+(?:\.\d+)?)")
_LINE_RE = re.compile(r"Date:\s*([^,]+),\s*Profit:\s*(?:Rs\.?)?\s*([\d,]+(?:\.\d+)?)", re.I)


def build_xlsx(n: int) -> bytes:
    wb = Workbook()
    ws = wb.active
    ws.title = "Profit"
    ws.append(["Date", "Profit"])
    ws.append([dates.label(n), n])
    ws["B2"].number_format = '"Rs. "#,##0'
    ws.column_dimensions["A"].width = 12
    ws.column_dimensions["B"].width = 12
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _date_text(value) -> str:
    """'1 Jan' stays as is; a real Excel date (datetime) becomes '1 Jan'."""
    if isinstance(value, (datetime.date, datetime.datetime)):
        return f"{value.day} {dates.MONTHS[value.month - 1]}"
    return str(value).strip()


def read_xlsx(data: bytes, name: str = "") -> tuple[str, int]:
    """Return (date, profit). Supports two layouts:

    1. Columns with headers  | Date | Profit |  and the values in the next row.
    2. One cell with the full line  "Date: 1 Jan, Profit: Rs. 1"  anywhere in the sheet.
    """
    ws = load_workbook(io.BytesIO(data), read_only=True, data_only=True).active
    rows = list(ws.iter_rows(values_only=True))
    if not rows:
        raise ValueError(f"{name}: sheet is empty")

    header = [str(c).strip().lower() if c is not None else "" for c in rows[0]]
    if "date" in header and "profit" in header:                     # layout 1
        d_col, p_col = header.index("date"), header.index("profit")
        for row in rows[1:]:
            if row and len(row) > p_col and row[p_col] is not None:
                profit = row[p_col]
                if isinstance(profit, str):  # tolerate text like "Rs. 1"
                    m = _NUM_RE.search(profit.replace(",", ""))
                    if not m:
                        raise ValueError(f"{name}: profit cell {profit!r} has no number")
                    profit = m[1]
                return _date_text(row[d_col]), int(float(profit))
        raise ValueError(f"{name}: no profit row found")

    for row in rows:                                                # layout 2
        for cell in row:
            if isinstance(cell, str) and (m := _LINE_RE.search(cell)):
                return m[1].strip(), int(float(m[2].replace(",", "")))
    raise ValueError(f"{name}: expected 'Date' and 'Profit' columns, or a cell like "
                     f"'Date: 1 Jan, Profit: Rs. 1'")
