"""Таблица «направление × предмет» с повёрнутым заголовком: чтение по геометрии."""

from types import SimpleNamespace
from typing import Any

from olymp_workers.ai.documents import detect_kind, docx_pages, xlsx_pages
from olymp_workers.ai.matrix import HEADER, subject_matrix

SUBJECTS = ["Русский язык", "Математика", "Физика", "Информатика и ИКТ", "Химия", "География"]
LEFT, STEP, PROGRAM_X, TOP, BOTTOM = 300.0, 36.0, 90.0, 100.0, 260.0


def rotated(name: str, column: int) -> list[dict[str, Any]]:
    """Символы повёрнутого заголовка: читаются снизу вверх, у строки одинаковый x."""
    x0 = LEFT + column * STEP + 10
    return [
        {"text": ch, "x0": x0, "x1": x0 + 10, "top": BOTTOM - 5 - 6 * i, "matrix": (0, 1, -1, 0)}
        for i, ch in enumerate(name)
    ]


def word(text: str, x0: float, top: float) -> dict[str, Any]:
    return {"text": text, "x0": x0, "x1": x0 + 20, "top": top, "bottom": top + 10}


def fake(rows: list[tuple[str, str, dict[int, str]]]) -> tuple[Any, Any]:
    """Страница и таблица pdfplumber: заголовок на 100–260, затем по строке в 30 пунктов."""
    head_cells = [(10, TOP, PROGRAM_X, BOTTOM), (PROGRAM_X, TOP, LEFT, BOTTOM)]
    for i in range(len(SUBJECTS)):
        lo = LEFT + i * STEP
        head_cells += [
            (lo, TOP, lo + 11, BOTTOM),
            (lo + 11, TOP, lo + STEP, BOTTOM),
        ]  # лишняя граница
    chars = [c for i, name in enumerate(SUBJECTS) for c in rotated(name, i)]
    words, bands = [], []
    for n, (faculty, program, marks) in enumerate(rows):
        top = BOTTOM + 30 * n
        bands.append((PROGRAM_X, top, LEFT, top + 30))
        words += [word(faculty, 20, top + 8)]
        words += [word(w, PROGRAM_X + 10 + 30 * k, top + 8) for k, w in enumerate(program.split())]
        for column, mark in marks.items():
            words += [
                word(w, LEFT + column * STEP + 4 + 12 * k, top + 8)
                for k, w in enumerate(mark.split())
            ]
    table = SimpleNamespace(
        rows=[SimpleNamespace(cells=head_cells, bbox=(10, TOP, 600, BOTTOM))],
        cells=[*head_cells, *bands],
    )
    page = SimpleNamespace(chars=chars, extract_words=lambda: words)
    return page, table


def test_marks_become_rows_with_subject_from_rotated_header() -> None:
    page, table = fake(
        [
            ("ММФ", "01.03.01 Математика", {0: "БВИ", 1: "БВИ", 3: "БВИ"}),
            ("ФФК", "49.03.01 Физическая культура", {0: "100", 4: "БВИ (англ)"}),
            ("ИИК", "Список сокращений", {2: "БВИ"}),  # без кода направления — не данные
            ("ФФ", "03.03.02 Физика", {5: "см. примечание"}),  # не отметка права
        ]
    )
    rows = subject_matrix(page, table)
    assert rows is not None and rows[0] == HEADER
    assert [(r[1], r[2], r[4]) for r in rows[1:]] == [
        ("01.03.01 Математика", "Русский язык", "БВИ"),
        ("01.03.01 Математика", "Математика", "БВИ"),
        ("01.03.01 Математика", "Информатика и ИКТ", "БВИ"),
        ("49.03.01 Физическая культура", "Русский язык", "100 баллов"),
        ("49.03.01 Физическая культура", "Химия (англ)", "БВИ"),
    ]
    assert rows[1][0] == "ММФ"


def test_not_a_matrix_when_header_is_not_rotated_or_has_no_marks() -> None:
    page, table = fake([("ММФ", "01.03.01 Математика", {})])
    assert subject_matrix(page, table) is None  # ни одной отметки
    page, table = fake([("ММФ", "01.03.01 Математика", {0: "БВИ"})])
    page.chars = [{**c, "matrix": (1, 0, 0, 1)} for c in page.chars]
    assert subject_matrix(page, table) is None  # заголовок не повёрнут


def test_docx_and_xlsx_are_read_as_text() -> None:
    import io
    import zipfile

    import openpyxl

    body = (
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body>'
        "<w:p><w:r><w:t>Особые права</w:t></w:r></w:p>"
        "<w:tbl><w:tr><w:tc><w:p><w:r><w:t>БВИ</w:t></w:r></w:p></w:tc>"
        "<w:tc><w:p><w:r><w:t>Физика</w:t></w:r></w:p></w:tc></w:tr></w:tbl>"
        "</w:body></w:document>"
    )
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("word/document.xml", body)
    docx = buffer.getvalue()
    assert detect_kind(docx, "application/octet-stream") == "docx"
    assert docx_pages(docx) == ("Особые права\nБВИ | Физика",)

    book = openpyxl.Workbook()
    book.active.title = "Список"
    book.active.append(["ВсОШ", None, "БВИ"])
    book.active.append([None, None, None])
    out = io.BytesIO()
    book.save(out)
    assert detect_kind(out.getvalue(), "") == "xlsx"
    assert xlsx_pages(out.getvalue()) == ("Лист: Список\nВсОШ |  | БВИ",)
