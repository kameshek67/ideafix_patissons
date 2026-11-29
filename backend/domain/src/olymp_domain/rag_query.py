"""Разбор вопроса для справочного поиска: сокращения и разговорные названия как группы синонимов.

Школьник пишет «БВИ», «ВсОШ», «100 баллов», «вышка», а в документах те же вещи названы
«без вступительных испытаний», «всероссийская олимпиада школьников», «ВШЭ». Поиск по словам этого не
знает. Здесь вопрос делится на группы: найденное сокращение (или полное название) становится одной
группой синонимов — совпадение с любым вариантом считается совпадением группы, — остальной текст
остаётся обычным запросом. Чистые функции без БД: русские основы слов считает PostgreSQL.
"""

import re
from dataclasses import dataclass

from .university_names import NICKNAMES

# (признак в вопросе, варианты в документах): вариант — слова, которые должны встретиться вместе
CONCEPTS: tuple[tuple[str, tuple[str, ...]], ...] = (
    (r"бви|без\s+вступительн\w*\s+испытани\w*", ("бви", "без вступительных испытаний")),
    (
        r"100\s*-?\s*балл\w*|стобалльн\w*|высш\w*\s+балл\w*",
        ("100 баллов", "высший балл"),
    ),
    (
        r"всош|всероссийск\w*\s+олимпиад\w*\s+школьник\w*",
        ("всош", "всероссийская олимпиада школьников"),
    ),
    (
        r"рсош|российск\w*\s+совет\w*\s+олимпиад\w*",
        ("рсош", "российский совет олимпиад школьников", "перечень олимпиад"),
    ),
    (r"егэ|единый\s+государственный\s+экзамен", ("егэ", "единый государственный экзамен")),
    (
        r"индивидуальн\w*\s+достижени\w*|ид",
        ("индивидуальные достижения", "индивидуальное достижение"),
    ),
    (
        r"нто|национальн\w*\s+технологическ\w*\s+олимпиад\w*",
        ("нто", "национальная технологическая олимпиада"),
    ),
    (
        r"кцп|контрольн\w*\s+цифр\w*(?:\s+прием\w*|\s+приём\w*)?",
        ("кцп", "контрольные цифры приема"),
    ),
    (r"общаг\w*|общежити\w*", ("общежитие", "общага")),
)

MAX_VARIANT_WORDS = 6
RE_WORD = re.compile(r"\w+")


def fold(text: str) -> str:
    return " ".join(text.lower().replace("ё", "е").split())


def _nickname_pattern(nickname: str) -> str:
    """«вышка» -> вышк\\w*: окончание не важно («в вышке», «вышку»)."""
    words = [re.escape(w[:-1] if len(w) > 4 else w) + r"\w*" for w in nickname.split()]
    return r"\s+".join(words)


def _all_concepts() -> tuple[tuple[re.Pattern[str], tuple[str, ...]], ...]:
    found: list[tuple[str, tuple[str, ...]]] = list(CONCEPTS)
    for nickname, official in NICKNAMES.items():
        found.append((_nickname_pattern(nickname), (fold(official), nickname)))
    return tuple(
        (re.compile(rf"(?<!\w)(?:{pattern})(?!\w)"), variants) for pattern, variants in found
    )


COMPILED = _all_concepts()


@dataclass(frozen=True)
class Parsed:
    rest: str  # вопрос без найденных групп: обычный запрос по словам
    groups: tuple[str, ...]  # группа синонимов как запрос tsquery: «бви | вступительн & испытан»


def tsquery_of(variants: tuple[str, ...]) -> str:
    """Группа синонимов в синтаксисе to_tsquery: варианты через |, слова варианта через &.
    Остаются только буквы и цифры: строку можно отдавать в to_tsquery без экранирования."""
    parts: list[str] = []
    for variant in variants:
        words = RE_WORD.findall(variant)[:MAX_VARIANT_WORDS]
        if words:
            parts.append("(" + " & ".join(words) + ")")
    return " | ".join(parts)


def parse(query: str) -> Parsed:
    rest = fold(query)
    groups: list[str] = []
    for pattern, variants in COMPILED:
        if pattern.search(rest):
            rest = pattern.sub(" ", rest)
            groups.append(tsquery_of(variants))
    return Parsed(" ".join(rest.split()), tuple(dict.fromkeys(g for g in groups if g)))
