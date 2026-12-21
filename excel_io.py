"""Reading the batch Excel file (3.4: one pass, kept in memory). No Qt."""
from __future__ import annotations

import os
import re

from utils import safe_filename

VOICE_HEADERS = ("voice", "giọng", "giong", "giọng đọc", "giong doc", "nhân vật", "nhan vat", "speaker", "character")
SPEED_HEADERS = ("speed", "tốc độ", "toc do", "tốc độ đọc")
BLANK_LIMIT = 5000             # stop after this many empty rows in a row (formatting dragged to row 1,048,576)


class Workbook:
    """Sheets of one file, read once each; changing a column then costs nothing."""

    def __init__(self, path: str) -> None:
        from openpyxl import load_workbook

        self.path = path
        self.stamp = self.stamp_of(path)
        wb = load_workbook(path, read_only=True, data_only=True)
        self.names = list(wb.sheetnames)
        wb.close()                              # never keep the file open: Excel must be able to save it
        self._rows: dict[str, list[tuple]] = {}

    @staticmethod
    def stamp_of(path: str):
        try:
            st = os.stat(path)
            return st.st_mtime_ns, st.st_size
        except OSError:
            return None

    def changed(self) -> bool:
        return self.stamp_of(self.path) != self.stamp

    def rows(self, sheet: str) -> list[tuple]:
        from openpyxl import load_workbook

        if sheet not in self._rows:
            out: list[tuple] = []
            blank = 0
            wb = load_workbook(self.path, read_only=True, data_only=True)
            try:
                for row in wb[sheet].iter_rows(values_only=True):
                    blank = 0 if any(v not in (None, "") for v in row) else blank + 1
                    out.append(row)
                    if blank >= BLANK_LIMIT:
                        break
            finally:
                wb.close()
            while out and not any(v not in (None, "") for v in out[-1]):
                out.pop()
            self._rows[sheet] = out
        return self._rows[sheet]

    def headers(self, sheet: str) -> list[str]:
        rows = self.rows(sheet)
        return [str(v).strip() if v is not None else "" for v in rows[0]] if rows else []


def cell(row: tuple, col: int):
    return row[col - 1] if col and col - 1 < len(row) else None


def column_values(rows: list[tuple], col: int) -> list[str]:
    """Distinct non-empty texts of a column, without the header."""
    return list(dict.fromkeys(str(v).strip() for v in (cell(r, col) for r in rows[1:]) if v not in (None, "")
                              and str(v).strip()))


def parse_speed(value) -> float | None:
    """1.1 / "1,1" / "1.1x" / "110%" -> 1.1; '' -> None. ValueError when it is not a speed (0.3 – 3)."""
    if value is None or str(value).strip() == "":
        return None
    raw = str(value).strip().lower().replace(",", ".")
    m = re.fullmatch(r"(\d+(?:\.\d+)?)\s*(x|×|%)?", raw)
    if not m:
        raise ValueError(f"không hiểu tốc độ “{value}”")
    speed = float(m.group(1)) / (100 if m.group(2) == "%" else 1)
    if not 0.3 <= speed <= 3:
        raise ValueError(f"tốc độ “{value}” ngoài khoảng 0,3–3")
    return round(speed, 2)


def tasks(rows: list[tuple], text_col: int, name_col: int = 0, voice_col: int = 0, speed_col: int = 0) -> list[dict]:
    """One task per row with text: row_no, text, filename (unique) + voice_name / speed_raw when chosen."""
    out: list[dict] = []
    used: set[str] = set()
    suffix: dict[str, int] = {}
    for row_no, row in enumerate(rows[1:], 2):
        tv = cell(row, text_col)
        text = str(tv).strip() if tv is not None else ""
        if not text:
            continue
        number = f"{len(out) + 1:04d}"
        nv = cell(row, name_col) if name_col else None
        base = safe_filename(nv, number) if nv not in (None, "") else number
        name = base
        i = suffix.get(base.lower(), 2)              # remembered: many equal names must not cost n² steps
        while name.lower() in used:
            name = f"{base}_{i}"
            i += 1
        suffix[base.lower()] = i
        used.add(name.lower())
        task = {"row_no": row_no, "text": text, "filename": name}
        if voice_col:
            v = cell(row, voice_col)
            task["voice_name"] = str(v).strip() if v is not None else ""
        if speed_col:
            v = cell(row, speed_col)
            task["speed_raw"] = "" if v is None else str(v).strip()
        out.append(task)
    return out


def find_voice(name: str, voices: list[dict]) -> dict | None:
    """By the name shown in the library (any case, extra spaces ignored) or by Voice ID."""
    want = " ".join(name.split()).casefold()
    return next((v for v in voices if " ".join(str(v.get("local_name", "")).split()).casefold() == want), None) or \
        next((v for v in voices if str(v.get("provider_voice_id", "")).casefold() == want), None)
