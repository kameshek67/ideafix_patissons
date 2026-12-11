from olymp_domain.directions import OKSO, direction_code, direction_name, split_directions
from olymp_domain.textutils import RE_CODE


def test_codes_only_become_named_directions() -> None:
    # Бауманка: в строке только коды
    assert split_directions("01.03.02, 09.03.04", "01.03.02, 09.03.04") == [
        ("01.03.02", "Прикладная математика и информатика"),
        ("09.03.04", "Программная инженерия"),
    ]
    assert split_directions("40.05.03/40.05.01", "40.05.01, 40.05.03") == [
        ("40.05.03", "Судебная экспертиза"),
        ("40.05.01", "Правовое обеспечение национальной безопасности"),
    ]


def test_single_code_gets_a_name() -> None:
    # МИФИ: направление записано одним кодом
    assert split_directions("09.03.01", "09.03.01") == [
        ("09.03.01", "Информатика и вычислительная техника")
    ]
    # код без названия в справочнике — оставляем как есть
    assert split_directions("99.03.01", "99.03.01") is None


def test_named_lists_use_official_names() -> None:
    # сокращения из таблицы вуза («Мед. биохимия») заменяются названием ОКСО
    assert split_directions(
        "Лечебное дело (31.05.01, все профили), Педиатрия (31.05.02), Мед. биохимия (30.05.01)",
        "30.05.01, 31.05.01, 31.05.02",
    ) == [
        ("31.05.01", "Лечебное дело"),
        ("31.05.02", "Педиатрия"),
        ("30.05.01", "Медицинская биохимия"),
    ]
    assert split_directions("ИТ, ИБ, электроника: 09.03.01, 10.03.01", "09.03.01, 10.03.01") == [
        ("09.03.01", "Информатика и вычислительная техника"),
        ("10.03.01", "Информационная безопасность"),
    ]


def test_unknown_code_takes_name_from_the_row() -> None:
    assert split_directions("99.03.01 Новое направление, 01.03.02 ПМИ", "") == [
        ("99.03.01", "Новое направление"),
        ("01.03.02", "Прикладная математика и информатика"),
    ]


def test_one_named_direction_is_kept() -> None:
    assert split_directions("Прикладная математика и информатика (01.03.02)", "01.03.02") is None
    assert split_directions("Программная инженерия", "") is None
    # одно направление с профилями через «;» внутри скобок — это не список
    assert (
        split_directions(
            "44.03.05 Педагогическое образование (профили: История; Обществознание)", "44.03.05"
        )
        is None
    )


def test_semicolon_list_of_names() -> None:
    # Горный университет: названия без кодов через «;»
    assert split_directions("Метрология; Системный анализ и управление") == [
        ("", "Метрология"),
        ("27.03.03", "Системный анализ и управление"),
    ]
    assert split_directions(
        "Технологии строительства; Технологии горного производства (горные работы; бурение)"
    ) == [
        ("", "Технологии строительства"),
        ("", "Технологии горного производства (горные работы; бурение)"),
    ]


def test_semicolon_lists_of_olympiads_are_not_directions() -> None:
    assert (
        split_directions(
            "Комплексные олимпиады (Приложение 1): Оборонно-техническая (3); «Гранит науки» (3)"
        )
        is None
    )
    assert split_directions("Нефтегазовое дело (гр. 1–8); Экономика, Менеджмент (гр. 9–12)") is None


def test_dictionary_is_consistent() -> None:
    assert all(RE_CODE.fullmatch(code) for code in OKSO)
    assert direction_name("01.03.02") == "Прикладная математика и информатика"
    assert direction_name("00.00.00") == ""
    assert direction_code("Системный анализ и управление") == "27.03.03"
    assert direction_code("системный анализ и управление") == "27.03.03"
