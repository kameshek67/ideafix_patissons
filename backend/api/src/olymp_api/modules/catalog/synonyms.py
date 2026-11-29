"""Разговорные названия вузов: «Вышка», «Бауманка», «Физтех» находят свой вуз в поиске."""

from olymp_domain.university_names import NICKNAMES

MIN_LENGTH = 3


def fold(text: str) -> str:
    return " ".join(text.lower().replace("ё", "е").split())


def name_fragments(q: str) -> list[str]:
    """Куски названий, которые подходят под разговорный запрос: «выш» -> [«ВШЭ»]."""
    needle = fold(q)
    if len(needle) < MIN_LENGTH:
        return []
    return list(dict.fromkeys(part for nick, part in NICKNAMES.items() if needle in fold(nick)))


def nicknames_of(name: str) -> list[str]:
    """Разговорные названия вуза — фронт ищет и по ним."""
    low = name.lower()
    return [nick for nick, part in NICKNAMES.items() if part.lower() in low]
