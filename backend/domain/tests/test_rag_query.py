"""Разбор вопроса для справочного поиска: сокращения и разговорные названия — группы синонимов."""

import pytest
from olymp_domain.rag_query import parse, tsquery_of


def test_abbreviation_becomes_group_and_leaves_rest() -> None:
    parsed = parse("Что такое БВИ при поступлении в вуз?")
    assert parsed.groups == ("(бви) | (без & вступительных & испытаний)",)
    assert "бви" not in parsed.rest
    assert "поступлении" in parsed.rest


def test_full_name_and_abbreviation_give_same_group() -> None:
    short = parse("Кому дают ВсОШ?")
    full = parse("Кому дают всероссийскую олимпиаду школьников?")
    assert short.groups == full.groups
    assert short.groups[0].startswith("(всош)")


def test_several_groups_and_hundred_points() -> None:
    parsed = parse("Что даёт диплом ВсОШ: БВИ или 100 баллов?")
    assert len(parsed.groups) == 3
    assert any("100 & баллов" in g for g in parsed.groups)
    assert parsed.rest.replace("?", "").replace(":", "").split() == ["что", "дает", "диплом", "или"]


def test_university_nickname_points_to_official_name() -> None:
    parsed = parse("Как поступить в Вышку?")
    assert parsed.groups == ("(вшэ) | (вышка)",)
    assert parse("Что такое вышка у строителей").groups == ("(вшэ) | (вышка)",)


def test_plain_question_has_no_groups() -> None:
    parsed = parse("Как приготовить борщ?")
    assert parsed.groups == ()
    assert parsed.rest == "как приготовить борщ?"


def test_word_inside_other_word_is_not_a_group() -> None:
    assert parse("Бывает ли идеальный вид").groups == ()  # «ид» внутри слов


@pytest.mark.parametrize("variants", [("a'b; DROP", "x"), ("", "   ")])
def test_tsquery_keeps_only_letters_and_digits(variants: tuple[str, ...]) -> None:
    built = tsquery_of(variants)
    assert "'" not in built and ";" not in built
