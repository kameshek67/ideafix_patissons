import io
from types import SimpleNamespace

import openpyxl
from olymp_domain.extraction import ExtractionFile, quote_found
from olymp_workers.ai.tables import TableReader, page_tables
from olymp_workers.extract import adapters, cells, columns, context
from olymp_workers.extract.build import Adapter, extract
from olymp_workers.extract.layout import Loaded, Page, load, load_xlsx

URL = "https://example.edu/doc.pdf"
SHA = "0" * 64


def loaded_from(pages: list[tuple[str, list[list[list[str | None]]]]], url: str = URL) -> Loaded:
    """Документ из текста страниц и таблиц pdfplumber: так же, как его разбирает load_pdf."""
    reader = TableReader()
    out = []
    for number, (plain, tables) in enumerate(pages, 1):
        page = Page(number, plain)
        from olymp_workers.extract.layout import Line

        page.lines = [
            Line(i.kind, i.text, i.cells, i.code, filled=i.filled)
            for i in reader.page_items(tables)
        ]
        out.append(page)
    return Loaded(url, SHA, "pdf", out)


def run(loaded: Loaded, adapter: Adapter | None = None) -> ExtractionFile:
    result = extract(loaded, university="Вуз", campaign=2026, adapter=adapter)
    return result.file


# ---------------------------------------------------------------- ячейки


def test_programs_with_codes_names_and_exclusions() -> None:
    programs, everything = cells.parse_programs(
        "06.03.01 Биология 05.03.06 Экология и природопользование (профиль: Экология)"
    )
    assert not everything
    assert [(p.code, p.name) for p in programs] == [
        ("06.03.01", "Биология"),
        ("05.03.06", "Экология и природопользование"),
    ]
    assert programs[1].note == "(профиль: Экология)"
    codes, everything = cells.parse_programs("все, за исключением 42.03.01 45.03.02")
    assert everything and [p.code for p in codes] == ["42.03.01", "45.03.02"]


def test_profiles_split_by_semicolon_and_known_subject_commas() -> None:
    assert cells.split_profiles("астрономия; биология; робототехника, технология") == [
        "астрономия",
        "биология",
        "робототехника",
        "технология",
    ]
    # запятая внутри названия профиля не делит
    assert cells.split_profiles("виртуальные миры: разработка игр, технологии; физика") == [
        "виртуальные миры: разработка игр, технологии",
        "физика",
    ]


def test_role_levels_grades_ege() -> None:
    assert cells.parse_role("Победитель или призер") == "both"
    assert cells.parse_role("Победителям") == "winner"
    assert cells.parse_role("Призер") == "prizewinner"
    assert cells.parse_role("—") is None
    assert cells.parse_levels("1, 2 или 3") == [1, 2, 3]
    assert cells.parse_levels("I, II") == [1, 2]
    assert cells.parse_grades("10 или 11 класс") == [10, 11]
    assert cells.parse_grades("11 класс") == [11]
    assert cells.parse_subjects("Информатика и ИКТ; Английский язык, математика") == [
        "inf",
        "foreign",
        "math",
    ]
    assert cells.parse_min("75 и более") == 75
    assert cells.parse_min("ЕГЭ не ниже 80 баллов") == 80


# ---------------------------------------------------------------- колонки


def test_columns_by_header_including_reversed_text() -> None:
    assert columns.classify(
        [
            "№ п/п",
            "Название олимпиады",
            "Профиль олимпиады",
            "Профилирующий предмет",
            "Уровень олимпиады",
        ]
    ) == ["skip", "olympiad", "profile", "ege_subject", "level"]
    reversed_header = ["еинелварпаН иквотогдоп", "ыдаипмило еинавзаН", "молпиД"]
    assert columns.classify(reversed_header) == ["program", "olympiad", "role"]
    # длинная строка данных со словами из заголовка заголовком не считается
    assert not columns.looks_like_header(
        [
            "",
            "Всероссийская олимпиада школьников",
            "Промышленное программирование",
            "2",
            "Победитель",
        ]
    )


# ---------------------------------------------------------------- записи


def test_matrix_table_olympiad_and_role_from_caption() -> None:
    caption = (
        "Приложение 2.1. Соответствие профилей Всероссийской олимпиады школьников, дающих "
        "победителям и призерам право на прием без вступительных испытаний"
    )
    header = [
        "Направление",
        "Профили олимпиад",
        "Общеобразовательные предметы, подтверждающие олимпиаду",
    ]
    rows = [
        ["01.03.02 Прикладная математика", "астрономия; биология", "математика; физика"],
        ["38.03.01 Экономика", "экономика", "обществознание; математика"],
    ]
    done = run(loaded_from([(caption, [[header, *rows]])]))
    keys = [(r.program_code, r.profile) for r in done.records]
    assert keys == [
        ("01.03.02", "астрономия"),
        ("01.03.02", "биология"),
        ("38.03.01", "экономика"),
    ]
    first = done.records[0]
    assert first.benefit_type == "bvi" and first.winner_role == "both"
    assert first.olympiad == "Всероссийская олимпиада школьников"
    assert first.ege and first.ege.subjects == ["math", "phys"] and first.ege.min is None
    assert first.program_name == "Прикладная математика"


def test_row_continued_on_next_page_keeps_all_codes_on_their_pages() -> None:
    caption = "Перечень олимпиад, победители и призеры которых поступают без вступительных испытаний, ЕГЭ не ниже 75 баллов"
    header = [
        "№ п/п",
        "Название олимпиады",
        "Профиль олимпиады",
        "Профилирующий предмет",
        "Уровень",
        "Направления",
    ]
    first = [
        [
            header,
            ["1", "Олимпиада «Миссия", "экономика", "обществознание", "2", "38.03.01 38.03.02"],
        ]
    ]
    second = [
        [
            ["", "выполнима»", "", "", "", "38.03.03 45.03.02"],
            ["2", "Олимпиада Б", "право", "обществознание", "3", "40.03.01"],
        ]
    ]
    done = run(loaded_from([(caption, first), ("", second)]))
    mission = [r for r in done.records if r.profile == "экономика"]
    assert [r.program_code for r in mission] == ["38.03.01", "38.03.02", "38.03.03", "45.03.02"]
    # код продолжения стоит на второй странице: страница и цитата — там, где его видно
    assert [r.source.page for r in mission] == [1, 1, 2, 2]
    assert all(r.program_code in r.source.quote for r in mission)
    assert mission[0].olympiad == "Олимпиада «Миссия выполнима»"
    assert mission[0].ege and mission[0].ege.min == 75 and mission[0].levels == [2]
    assert [r.program_code for r in done.records if r.profile == "право"] == ["40.03.01"]


def test_empty_program_cell_inherits_previous_row_and_says_so() -> None:
    header = [
        "Направление",
        "Название олимпиады",
        "Профиль олимпиады",
        "Предмет, балл 75",
        "Уровень",
        "Диплом",
    ]
    rows = [
        ["01.03.02 Математика", "Олимпиада А", "Математика", "Математика", "1", "Победитель"],
        ["", "Олимпиада Б", "Математика", "Математика", "2", "Победитель или призер"],
    ]
    done = run(loaded_from([("Без вступительных испытаний", [[header, *rows]])]))
    second = done.records[1]
    assert second.program_code == "01.03.02" and "предыдущей" in second.note
    assert second.winner_role == "both" and second.ege and second.ege.min == 75


def test_merged_cell_without_geometry_is_not_filled_down() -> None:
    header = ["Название олимпиады", "Профиль олимпиады"]
    table = [header, ["Олимпиада А", "физика"], ["", "математика"]]
    done = run(loaded_from([("Без вступительных испытаний", [table])]))
    assert [r.profile for r in done.records] == [
        "физика"
    ]  # пустое название — не повод брать прежнее


def test_page_tables_fill_only_covered_cells() -> None:
    box = SimpleNamespace
    # колонка 0: ячейка первой строки доходит до второй, третья строка без ячейки (оборванная сетка)
    rows = [
        box(cells=[(0, 0, 10, 20), (10, 0, 20, 10)]),
        box(cells=[None, (10, 10, 20, 20)]),
        box(cells=[None, (10, 20, 20, 30)]),
    ]
    table = box(rows=rows, extract=lambda: [["А", "x"], [None, "y"], [None, "z"]])
    page = box(find_tables=lambda: [table])
    assert page_tables(page) == [[["А", "x"], [None, "y"], ["", "z"]]]


def test_msu_programs_by_name_from_kcp_pages() -> None:
    kcp = (
        "Раздел: Механико-математический факультет\n"
        '01.05.01 | Специальность "Фундаментальные математика и механика" (очная форма) | 250\n'
        "01.05.01 | в том числе по квоте | 25\n",
    )
    codes = adapters.kcp_codes(kcp)
    found = adapters.programs_by_name(codes, "cpk.msu.ru/files/kcp.pdf")(
        "Фундаментальные математика и механика"
    )
    assert [(p.code, p.name) for p in found] == [
        ("01.05.01", "Фундаментальные математика и механика")
    ]
    assert adapters.programs_by_name(codes, "x")("Неизвестное направление") == []


def test_msu_lists_of_olympiads_and_benefit_from_column() -> None:
    caption = "Особые права победителям и призерам олимпиад школьников\n* Все олимпиады школьников соответствующего уровня"
    header = [
        "Направление подготовки",
        "Перечень олимпиад",
        "Уровень олимпиад",
        "Класс, за который получен результат",
        "Победитель/ призер олимпиады",
        "Общеобразовательный предмет, по которому необходимо наличие результатов ЕГЭ не менее 75 баллов",
        "Предоставляемая льгота",
    ]
    rows = [
        [
            "Математика",
            "Олимпиада А, Олимпиада «Б, В»",
            "I",
            "11",
            "Победитель, призер",
            "Математика",
            "Зачисление без вступительных испытаний",
        ],
        [
            "Математика",
            "*",
            "II",
            "11",
            "Призер",
            "Математика",
            "Максимальное количество баллов ЕГЭ по математике",
        ],
    ]
    adapter = Adapter(
        olympiad_lists=True,
        programs=adapters.programs_by_name({"математика": "01.01.01"}, "kcp"),
    )
    done = run(loaded_from([(caption, [[header, *rows]])]), adapter)
    assert [(r.olympiad, r.benefit_type, r.winner_role) for r in done.records] == [
        ("Олимпиада А", "bvi", "both"),
        ("Олимпиада «Б, В»", "bvi", "both"),
        ("Все олимпиады школьников соответствующего уровня", "100", "prizewinner"),
    ]
    assert done.records[0].ege and done.records[0].ege.min == 75


def test_header_cell_spanning_several_columns_collapses_data_cells() -> None:
    # «Название олимпиады» объединяет три колонки сетки: текст данных лежит в третьей из них
    header = [
        "№",
        "Название олимпиады",
        "",
        "",
        "Профиль олимпиады",
        "Предоставляемое особое право",
    ]
    row = ["1.", "", "Олимпиада А", "", "физика", "право на 100 баллов"]
    done = run(loaded_from([("Приём", [[header, row]])]))
    assert [(r.olympiad, r.profile, r.benefit_type) for r in done.records] == [
        ("Олимпиада А", "физика", "100")
    ]


def test_header_starting_with_blank_cell_is_not_guessed() -> None:
    header = ["", "", "Название олимпиады", "", "", "Профиль олимпиады", "", ""]
    row = ["1.", "", "Олимпиада А", "", "", "физика", "", ""]
    assert run(loaded_from([("Без вступительных испытаний", [[header, row]])])).records == []


def test_wrapped_olympiad_name_rows_with_repeated_number_are_one_row() -> None:
    header = ["№", "Название олимпиады", "Профиль олимпиады", "Предоставляемое особое право"]
    table = [
        header,
        ["1.", "Олимпиада по финансовой", "финансовая грамотность", "право на 100 баллов"],
        [None, "грамотности", None, None],
        ["2.", "Олимпиада Б", "физика", "право на 100 баллов"],
    ]
    done = run(loaded_from([("Приём", [table])]))
    assert [r.olympiad for r in done.records] == [
        "Олимпиада по финансовой грамотности",
        "Олимпиада Б",
    ]


def test_page_break_rows_take_olympiad_and_codes_from_previous_page() -> None:
    header = ["№ п/п", "Название олимпиады", "Направления", "Профиль олимпиады", "Уровень"]
    first = [header, ["1", "Олимпиада А", "01.03.02 Математика", "алгебра", "II"]]
    second = [
        ["", "", "02.03.01 Информатика", "", ""],  # только продолжение списка направлений
        ["", "", "09.03.01 Информатика", "геометрия", "III"],  # своя строка без названия
    ]
    done = run(
        loaded_from(
            [("Без вступительных испытаний", [first]), ("", [second[0:1]]), ("", [second[1:]])]
        )
    )
    got = [(r.program_code, r.olympiad, r.profile, r.source.page) for r in done.records]
    assert got == [
        ("01.03.02", "Олимпиада А", "алгебра", 1),
        ("02.03.01", "Олимпиада А", "алгебра", 2),
        ("09.03.01", "Олимпиада А", "геометрия", 3),
    ]
    assert "олимпиаду предыдущей" in done.records[2].note


def test_profile_cell_with_several_known_profiles_and_remarks() -> None:
    assert cells.split_profiles("Математика, Физика, Труд (технология) Астрономия Экология") == [
        "Математика",
        "Физика",
        "Труд (технология)",
        "Астрономия",
        "Экология",
    ]
    assert cells.split_profiles("Английский язык Французский язык") == [
        "Английский язык",
        "Французский язык",
    ]
    # не из перечня предметов — не делим
    assert cells.split_profiles("Математика и механика") == ["Математика и механика"]
    assert cells.split_profiles_noted(
        "Спутниковые системы (учитывается только на программе А)"
    ) == [("Спутниковые системы", "учитывается только на программе А")]
    assert cells.split_profiles_noted("Труд (технология)") == [("Труд (технология)", "")]


def test_latin_lookalikes_inside_russian_word_and_all_programs() -> None:
    assert cells.unbreak("Искусcтвенный интеллект") == "Искусственный интеллект"
    assert cells.unbreak("Olympiad") == "Olympiad"
    header = ["№ п/п", "Название олимпиады", "Профиль олимпиады", "Направления"]
    row = ["1", "Олимпиада А", "физика", "На все направления, где есть физика"]
    done = run(loaded_from([("Без вступительных испытаний", [[header, row]])]))
    assert [r.program_code for r in done.records] == ["*"]


def test_remark_with_code_limits_profile_to_that_program() -> None:
    header = ["Направления", "Название олимпиады", "Профиль олимпиады"]
    rows = [
        ["10.03.01 Безопасность 11.03.02 Связь", "Олимпиада А", "Игры (только на 11.03.02)"],
    ]
    done = run(loaded_from([("Без вступительных испытаний", [[header, *rows]])]))
    assert [(r.program_code, r.profile) for r in done.records] == [("11.03.02", "Игры")]
    assert done.records[0].note == "только на 11.03.02"


def test_degrees_list_means_winners_and_prizewinners() -> None:
    assert context.infer("Степень диплома: 1 (победитель), 2 (призёр), 3 (призёр)").role == "both"


def test_exclusion_list_becomes_any_program_with_note() -> None:
    header = ["Название олимпиады", "Профиль олимпиады", "Направления"]
    row = ["Олимпиада А", "физика", "все, за исключением 45.03.02"]
    done = run(loaded_from([("Без вступительных испытаний", [[header, row]])]))
    assert done.records[0].program_code == "*" and "45.03.02" in done.records[0].note


def test_quotes_are_found_on_page_text() -> None:
    header = ["Направление", "Профили олимпиад", "Предметы, подтверждающие олимпиаду"]
    row = ["01.03.02 Математика", "физика", "математика"]
    pages = [
        (
            "Профилей Всероссийской олимпиады школьников; победителям и призерам; без вступительных испытаний",
            [[header, row]],
        )
    ]
    loaded = loaded_from(pages)
    done = run(loaded)
    assert done.records and all(
        quote_found(r.source.quote, loaded.pages[r.source.page - 1].text) for r in done.records
    )


# ---------------------------------------------------------------- xlsx


def xlsx_bytes() -> bytes:
    book = openpyxl.Workbook()
    wide = book.active
    wide.title = "База"
    wide.append(
        [
            "Образовательная программа",
            "Код и наименование специальности",
            "Предмет для подтверждения",
            "Олимпиада",
            "Профиль олимпиады",
            "Уровень образования",
        ]
    )
    wide.append(
        [
            "ОП 1",
            "37.03.01 Психология",
            "Обществознание",
            "Олимпиада А",
            "право; экономика",
            "Бакалавриат",
        ]
    )
    wide.append(
        ["ОП 2", "37.03.01 Психология", "Математика", "Олимпиада А", "экономика", "Бакалавриат"]
    )
    narrow = book.create_sheet("Поиск")
    narrow.append(["Код и наименование специальности", "Олимпиада", "Профиль олимпиады"])
    narrow.append(["37.03.01 Психология", "Олимпиада А", "право"])
    buffer = io.BytesIO()
    book.save(buffer)
    return buffer.getvalue()


def test_xlsx_widest_sheet_rows_and_subjects_merge_inside_one_program() -> None:
    data = xlsx_bytes()
    pages = load_xlsx(data)
    assert pages[0].lines[1].row == 2
    loaded = load("https://example.edu/Олимпиады_БВИ.xlsx", data)
    assert loaded.kind == "xlsx"
    done = run(loaded)
    assert {r.source.page for r in done.records} == {1}
    assert [(r.profile, r.source.row) for r in done.records] == [
        ("право", 2),
        ("экономика", 2),
        ("экономика", 3),
    ]
    assert all(r.benefit_type == "bvi" and r.winner_role is None for r in done.records)
    assert done.records[0].ege and done.records[0].ege.subjects == ["soc"]


# ---------------------------------------------------------------- СПбГУПТД и таблица «направление × предмет»

SUTD_HEAD = [
    "Наименование направления подготовки (специальности)",
    "Наименование образовательной программы",
    "№ ВИ",
    "Предметы вступительных испытаний (ВИ)",
    "Минимал ьный балл для использов…",
    "Уровень олимпиады",
    "Профиль и (или) полное наименование…",
    "Общеобразовательн ые предметы, соответствующие профилю…",
    "Направления подготовки (специальности), соответствующие профилю…",
    "Категория участников олимпиады",
    "Особые права, предоставляемые победителям и…",
]


def sutd_row(
    level: str, name: str, subject: str, profile: str, right: str, exam: str = "Информатика"
) -> list[str | None]:
    return [
        "01.03.02 Прикладная математика и информатика",
        "Прикладная математика и информатика",
        "1",
        exam,
        "75",
        level,
        name,
        subject,
        profile,
        "Победитель, призер",
        right,
    ]


def test_roman_level_ranges() -> None:
    assert cells.parse_levels("I - III") == [1, 2, 3]
    assert cells.parse_levels("I - II") == [1, 2]
    assert cells.parse_levels("III") == [3]


def test_sutd_levels_split_rights_and_any_olympiad_of_profile() -> None:
    table = [
        SUTD_HEAD,
        sutd_row("I - II", "-", "Информатика", "-", "Без вступительных испытаний"),
        sutd_row("III", "-", "Информатика", "-", "100 баллов по ЕГЭ по информатике"),
        sutd_row(
            "I",
            "Строгановская олимпиада",
            "-",
            "рисунок, живопись",
            "Без вступительных испытаний",
            "Рисунок",
        ),
        sutd_row("I", "-", "-", "-", "Без вступительных испытаний"),
        sutd_row("I", "-", "Физика", "-", ""),
    ]
    plain = "Соответствие ... в 8 - 11 классах"
    loaded = loaded_from([(plain, [table])])
    adapter = adapters.pick(loaded)
    assert adapter.name == "СПбГУПТД: особые права по уровням олимпиад"
    records = run(loaded, adapter).records
    got = [(r.benefit_type, r.olympiad, r.profile, r.levels) for r in records]
    assert got == [
        ("bvi", adapters.UMBRELLA, "Информатика", [1, 2]),
        ("100", adapters.UMBRELLA, "Информатика", [3]),
        ("bvi", "Строгановская олимпиада", "рисунок, живопись", [1]),
    ]  # без профиля и без права записей нет
    assert all(r.winner_role == "both" and r.grades == [] for r in records)
    assert records[0].ege is not None and records[0].ege.subjects == ["inf"]
    assert records[0].ege.min == 75


def test_sutd_all_russian_table_has_no_olympiad_column() -> None:
    head = [SUTD_HEAD[i] for i in (0, 1, 2, 3, 7, 9, 10)]
    row = [
        "09.03.01 Информатика и вычислительная техника",
        "Разработка IT-систем",
        "2",
        "Математика",
    ]
    table = [
        head,
        [*row, "Математика", "Победитель, призер", "100 баллов по ЕГЭ по математике"],
        [*row, "Особые права не предоставляются", "", ""],
    ]
    loaded = loaded_from([("", [table])])
    adapter = adapters.pick(loaded)
    assert adapter.name.endswith("ВсОШ и международным олимпиадам")
    records = run(loaded, adapter).records
    assert [(r.olympiad, r.profile, r.benefit_type) for r in records] == [
        (adapters.ALL_RUSSIAN, "Математика", "100")
    ]


def test_subject_matrix_rows_become_umbrella_records_for_both_roles() -> None:
    from olymp_workers.ai.matrix import HEADER

    table = [
        list(HEADER),
        ["ММФ", "01.03.01 Математика", "Информатика и ИКТ", "Информатика и ИКТ", "БВИ"],
        ["ФФК", "49.03.01 Физическая культура", "Русский язык", "Русский язык", "100 баллов"],
        ["ФсФ", "47.03.01 Философия", "Иностранный язык (англ)", "Иностранный язык (англ)", "БВИ"],
    ]
    loaded = loaded_from([("", [table])])
    adapter = adapters.pick(loaded)
    records = run(loaded, adapter).records
    assert [(r.program_code, r.benefit_type, r.profile) for r in records] == [
        ("01.03.01", "bvi", "Информатика"),
        ("49.03.01", "100", "Русский язык"),
        ("47.03.01", "bvi", "Иностранный язык (англ)"),
    ]
    assert {r.olympiad for r in records} == {adapters.UMBRELLA}
    assert {r.winner_role for r in records} == {"both"}
    assert records[2].ege is not None and records[2].ege.subjects == ["foreign"]
