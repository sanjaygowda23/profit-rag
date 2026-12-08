"""Build and read the per-day Excel files.

Each day_NNN.xlsx has one sheet "Profit":
    | Date  | Profit |
    | 1 Jan | Rs. 1  |   (Profit is a number cell shown with an "Rs." format)
"""
import io
import re

from openpyxl import Workbook, load_workbook

import dates

XLSX_MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
_NUM_RE = re.compile(r"(\d+(?:\.\d+)?)")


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


def read_xlsx(data: bytes, name: str = "") -> tuple[str, int]:
    """Return (date, profit) from the first data row under the Date/Profit headers."""
    ws = load_workbook(io.BytesIO(data), read_only=True, data_only=True).active
    rows = list(ws.iter_rows(values_only=True))
    if not rows:
        raise ValueError(f"{name}: sheet is empty")

    header = [str(c).strip().lower() if c is not None else "" for c in rows[0]]
    try:
        d_col, p_col = header.index("date"), header.index("profit")
    except ValueError:
        raise ValueError(f"{name}: expected 'Date' and 'Profit' column headers, got {rows[0]}") from None

    for row in rows[1:]:
        if row and len(row) > p_col and row[p_col] is not None:
            profit = row[p_col]
            if isinstance(profit, str):  # tolerate text like "Rs. 1"
                m = _NUM_RE.search(profit.replace(",", ""))
                if not m:
                    raise ValueError(f"{name}: profit cell {profit!r} has no number")
                profit = m[1]
            return str(row[d_col]).strip(), int(float(profit))
    raise ValueError(f"{name}: no profit row found")
