"""Адаптеры по видам таблиц; выбираются по содержимому документа, а не по названию вуза."""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import replace
from urllib.parse import urljoin, urlsplit

from olymp_domain.textutils import squash

from olymp_workers.ai.matrix import HEADER as SUBJECT_MATRIX_HEADER

from .build import Adapter, DataRow
from .cells import Program
from .columns import normalize_header
from .layout import Loaded

# «для использования особого права на прием без вступительных испытаний — по предмету,
# соответствующему профилю олимпиады … приведены в таблице 1»
RE_BVI_TABLE_ONE = re.compile(
    r"прием\s+без\s+вступительных\s+испытаний.{0,900}?приведены\s+в\s+таблице\s+1\b",
    re.IGNORECASE | re.DOTALL,
)


# «профилям республиканских олимпиад школьников Донецкой Народной Республики, Луганской Народной Республики»
RE_REPUBLIC = re.compile(
    r"республиканск\w+\s+олимпиад\w*\s+школьников\s+"
    r"((?:[А-ЯЁ]\w+\s+)+Республик\w+(?:\s*,\s*(?:[А-ЯЁ]\w+\s+)+Республик\w+)*)"
)


def republic_olympiad(text: str) -> str:
    """Название из заголовка: «Республиканские олимпиады школьников Донецкой … Республики, …»."""
    match = RE_REPUBLIC.search(" ".join(text.split()))
    return f"Республиканские олимпиады школьников {match.group(1)}" if match else ""


# МГУ называет направления без кодов; коды — в перечне КЦП того же года рядом с документом
MSU_HOST = "cpk.msu.ru"
MSU_KCP = "kcp_bak.pdf"
RE_KCP_PROGRAM = re.compile(
    r'^(\d{2}\.\d{2}\.\d{2}) \| (?:Специальность|Направление подготовки) "([^"]+)"', re.MULTILINE
)


def kcp_codes(pages: tuple[str, ...]) -> dict[str, str]:
    """Название направления (squash) -> код по перечню КЦП."""
    codes: dict[str, str] = {}
    for page in pages:
        for code, name in RE_KCP_PROGRAM.findall(page):
            codes.setdefault(squash(name), code)
    return codes


def programs_by_name(codes: dict[str, str], source: str) -> Callable[[str], list[Program]]:
    def lookup(text: str) -> list[Program]:
        name = " ".join(text.split())
        code = codes.get(squash(name))
        if code is None:
            return []
        return [
            Program(
                code, name, f"в документе указано название направления; код по перечню КЦП {source}"
            )
        ]

    return lookup


def head_text(loaded: Loaded, pages: int = 3) -> str:
    return "\n".join(page.plain for page in loaded.pages[:pages])


def msu_adapter(loaded: Loaded, kcp_pages: Callable[[str], tuple[str, ...]] | None) -> Adapter:
    kcp_url = urljoin(loaded.url, MSU_KCP)
    codes = kcp_codes(kcp_pages(kcp_url)) if kcp_pages else {}
    programs = programs_by_name(codes, urlsplit(kcp_url).netloc + urlsplit(kcp_url).path)
    first = " ".join(head_text(loaded, 1).split()).lower()
    if "соотнесение профилей" in first:
        # перечень олимпиад по направлениям: предмет — профиль, льгота не названа; ВсОШ и международные дают БВИ
        return Adapter(
            "МГУ: соответствие олимпиад направлениям",
            programs=programs,
            benefit="bvi",
            benefit_note="тип льготы в документе не указан",
            roles={"ege_subject": "profile"},
        )
    return Adapter("МГУ: особые права по факультетам", programs=programs, olympiad_lists=True)


UMBRELLA = "Все олимпиады из Перечня олимпиад школьников"
ALL_RUSSIAN = "Всероссийская олимпиада школьников"
NONE = ("", "-")


def header_texts(loaded: Loaded, pages: int = 3) -> list[str]:
    """Заголовки колонок таблиц первых страниц, как их видит разбор (без переносов и в нижнем регистре)."""
    return [
        normalize_header(cell)
        for page in loaded.pages[:pages]
        for line in page.lines
        if line.kind == "columns"
        for cell in line.cells
    ]


def column_roles(*pairs: tuple[str, str]) -> tuple[tuple[re.Pattern[str], str], ...]:
    return tuple((re.compile(pattern), role) for pattern, role in pairs)


# СПбГУПТД: направление, образовательные программы, предмет вступительного испытания (ВИ) и право
SUTD_COLUMNS = column_roles(
    (r"^наименование направления", "program"),
    (r"^наименование образовательной программы", "note"),
    (r"^предметы вступительных испытаний", "ege_subject"),
    (r"^минимал", "ege_min"),
    (r"^уровень олимпиады", "level"),
    (r"^профиль и \(или\)", "olympiad"),
    (r"^общеобразовательн", "profile"),
    (r"^направления подготовки \(специальности\), соответствующие", "profile2"),
    (r"^категория участников", "role"),
    (r"^особые права", "benefit"),
)


def sutd_rows(rows: list[DataRow]) -> list[DataRow]:
    """Олимпиада — по названию в колонке; «-» значит любая олимпиада перечня с профилем строки.

    Профиль — общеобразовательный предмет, при «-» — профиль олимпиады из соседней колонки; строка без
    профиля и названия не описывает олимпиаду, записи из неё не делаются. «В 8–11 классах» из шапки —
    это про участие в олимпиаде, а не про диплом, поэтому классы не берём."""
    for row in rows:
        row.ctx = replace(row.ctx, grades=[])
        at = {role: i for i, role in enumerate(row.roles)}
        if "olympiad" not in at or "profile" not in at:
            continue
        subject, alt = row.cells[at["profile"]], row.cells[at.get("profile2", at["profile"])]
        profile = subject if subject not in NONE else alt if alt not in NONE else ""
        row.cells[at["profile"]] = profile
        if row.cells[at["olympiad"]] in NONE:
            row.cells[at["olympiad"]] = UMBRELLA if profile else ""
    return rows


def sutd_adapter(loaded: Loaded) -> Adapter | None:
    heads = header_texts(loaded)
    if not (
        any(h.startswith("предметы вступительных испытаний") for h in heads)
        and any(h.startswith("особые права, предоставляемые") for h in heads)
    ):
        return None
    if any(h.startswith("уровень олимпиады") for h in heads):
        return Adapter(
            "СПбГУПТД: особые права по уровням олимпиад", columns=SUTD_COLUMNS, rows=sutd_rows
        )
    return Adapter(
        "СПбГУПТД: особые права по ВсОШ и международным олимпиадам",
        columns=SUTD_COLUMNS,
        olympiad=lambda _: ALL_RUSSIAN,
        rows=sutd_rows,
    )


# предмет ЕГЭ в шапке таблицы называется иначе, чем профиль олимпиады в перечне
MATRIX_PROFILES = {squash("Информатика и ИКТ"): "Информатика"}


def matrix_rows(rows: list[DataRow]) -> list[DataRow]:
    """Профиль — название предмета, как в перечне олимпиад. Победителям (диплом I ст.) и призёрам
    (II–III ст.) — в шапке таблицы между ними нет слова «и», роль задаём явно."""
    for row in rows:
        row.ctx = replace(row.ctx, role="both")
        for i, role in enumerate(row.roles):
            if role == "profile":
                row.cells[i] = MATRIX_PROFILES.get(squash(row.cells[i]), row.cells[i])
    return rows


def subject_matrix_adapter(loaded: Loaded) -> Adapter | None:
    """Таблица «направление × предмет»: отметка в клетке — право по любой олимпиаде перечня с этим профилем."""
    if not any(
        line.kind == "columns" and line.cells == tuple(SUBJECT_MATRIX_HEADER)
        for page in loaded.pages
        for line in page.lines
    ):
        return None
    return Adapter("таблица «направление × предмет»", olympiad=lambda _: UMBRELLA, rows=matrix_rows)


def pick(loaded: Loaded, kcp_pages: Callable[[str], tuple[str, ...]] | None = None) -> Adapter:
    """kcp_pages(url) — текст страниц соседнего документа (перечень КЦП МГУ); без него МГУ не разбирается."""
    if urlsplit(loaded.url).netloc == MSU_HOST:
        return msu_adapter(loaded, kcp_pages)
    if adapter := sutd_adapter(loaded) or subject_matrix_adapter(loaded):
        return adapter
    head = " ".join(head_text(loaded).split())
    if RE_BVI_TABLE_ONE.search(head):
        return Adapter(
            "таблица профилей для БВИ по учебным годам", benefit="bvi", latest_period_only=True
        )
    if RE_REPUBLIC.search(head):
        return Adapter("республиканские олимпиады", olympiad=republic_olympiad)
    return Adapter()
