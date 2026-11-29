"""Таблица «направление × предмет» с повёрнутым заголовком колонок (приложение ТГУ) в строки.

Заголовок предметов повёрнут на 90°, текст извлекается задом наперёд, а границы строк сетки
отдаёт только вторая колонка. Поэтому таблица читается по геометрии: колонки предметов — по
границам ячеек, названия — по символам повёрнутого заголовка, строки — по ячейкам колонки
направлений. Каждая отметка «БВИ» или «100» в клетке становится строкой «направление | предмет |
право»; отметка с пояснением в скобках («БВИ (англ)») дописывает его к предмету, клетки с другим
текстом пропускаются. Если геометрия не сошлась, возвращается None и
страница читается как обычная таблица.
"""

from __future__ import annotations

import re
from typing import Any

Cell = str | None

MIN_COLUMNS = 6
MIN_ROTATED_CHARS = 30
MIN_GAP = 30.0  # уже: границы внутри колонки, остальное — склейка ячеек сетки
LINE_TOLERANCE = 2.0
RE_CODE = re.compile(r"(?<![0-9.])\d{2}\.\d{2}\.\d{2}(?![0-9])")
RIGHTS = {"БВИ": "БВИ", "100": "100 баллов"}
RE_MARK = re.compile(r"^(БВИ|100)(?:\s*(\([^)]*\)))?$")
HEADER = [
    "Факультет, институт",
    "Направление подготовки",
    "Профиль олимпиады",
    "Предмет ЕГЭ",
    "Вид особого права",
]


def _boundaries(xs: list[float], start: float) -> list[float]:
    """Границы колонок предметов: следующая граница не ближе MIN_GAP к предыдущей."""
    found = [start]
    for x in sorted(set(xs)):
        if x - found[-1] >= MIN_GAP:
            found.append(x)
    return found


def _header_names(rotated: list[dict[str, Any]], edges: list[float]) -> list[str] | None:
    names = []
    for lo, hi in zip(edges, edges[1:], strict=False):
        chars = [c for c in rotated if lo <= (c["x0"] + c["x1"]) / 2 < hi]
        lines: dict[int, list[dict[str, Any]]] = {}
        for c in chars:
            lines.setdefault(round(c["x0"] / LINE_TOLERANCE), []).append(c)
        # повёрнутая строка читается снизу вверх, следующая строка — правее
        text = " ".join(
            "".join(c["text"] for c in sorted(line, key=lambda c: -c["top"]))
            for _, line in sorted(lines.items())
        )
        text = " ".join(text.split())
        if not text:
            return None
        names.append(text)
    return names


def _text(words: list[dict[str, Any]]) -> str:
    return " ".join(w["text"] for w in sorted(words, key=lambda w: (round(w["top"]), w["x0"])))


def subject_matrix(page: Any, table: Any) -> list[list[Cell]] | None:
    if not table.rows:
        return None
    first = table.rows[0]
    cells = [c for c in first.cells if c is not None]
    if len(cells) < MIN_COLUMNS + 2:
        return None
    head_top, head_bottom = first.bbox[1], first.bbox[3]
    rotated = [
        c
        for c in page.chars
        if head_top <= c["top"] < head_bottom and abs(c.get("matrix", (1, 0, 0, 1))[1]) > 0.5
    ]
    if len(rotated) < MIN_ROTATED_CHARS:
        return None
    ordered = sorted(cells, key=lambda c: c[0])
    program_x, start = ordered[1][0], ordered[1][2]  # колонка направлений; за ней — предметы
    edges = _boundaries([x for c in cells for x in (c[0], c[2]) if x > start], start)
    if len(edges) - 1 < MIN_COLUMNS:
        return None
    names = _header_names(rotated, edges)
    if names is None:
        return None
    bands = sorted(
        (c[1], c[3]) for c in table.cells if abs(c[0] - program_x) < 2 and c[1] >= head_bottom - 1
    )
    words = page.extract_words()
    rows: list[list[Cell]] = [list(HEADER)]
    for top, bottom in bands:
        inside = [w for w in words if top <= (w["top"] + w["bottom"]) / 2 < bottom]
        faculty = _text([w for w in inside if w["x1"] <= program_x + 1])
        program = _text([w for w in inside if program_x + 1 < w["x0"] and w["x1"] <= edges[0] + 1])
        if not RE_CODE.search(program):
            continue
        for (lo, hi), name in zip(zip(edges, edges[1:], strict=False), names, strict=True):
            mark = _text([w for w in inside if lo <= (w["x0"] + w["x1"]) / 2 < hi])
            if found := RE_MARK.match(mark):
                subject = f"{name} {found.group(2)}" if found.group(2) else name
                rows.append([faculty, program, subject, subject, RIGHTS[found.group(1)]])
    return rows if len(rows) > 1 else None
