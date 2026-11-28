"""Слияние двух выдач справочного поиска: по тексту (FTS) и по смыслу (эмбеддинги).

Чистые функции без БД и моделей. Выдача — список (id, оценка) по убыванию оценки: у текстового
поиска оценка — доля слов запроса с весом по редкости (0..1), у векторного — косинус.

Порядок задаёт взвешенный RRF: сумма вес / (k + позиция) по обеим выдачам, поэтому шкалы оценок
сравнивать не нужно. Но RRF не знает, есть ли в справочнике ответ вообще, поэтому «нет ответа»
решают абсолютные пороги: кандидат берётся, только если его оценка выше минимума своей выдачи,
а вся выдача — только если лучший кандидат хотя бы одной из выдач выше «ворот».
"""

import random
from collections.abc import Sequence
from dataclasses import dataclass, replace

Hit = tuple[int, float]


@dataclass(frozen=True)
class Tuning:
    fts_min: float  # меньшая доля слов запроса — кандидат отбрасывается
    vec_min: float  # меньший косинус — кандидат отбрасывается
    fts_gate: float  # нужна доля слов не ниже этой, чтобы выдача была не пустой…
    vec_gate: float  # …или косинус лучшего фрагмента не ниже этого
    k: int = 60  # сглаживание RRF: чем меньше, тем сильнее вес первых мест
    fts_weight: float = 1.0
    vec_weight: float = 1.0

    def text_only(self) -> "Tuning":
        """Без вектора: ни один фрагмент по смыслу не проходит, ворота — только по тексту."""
        return replace(self, vec_min=2.0, vec_gate=2.0, vec_weight=0.0)

    def vector_only(self) -> "Tuning":
        return replace(self, fts_min=2.0, fts_gate=2.0, fts_weight=0.0)


def fuse(fts: Sequence[Hit], vec: Sequence[Hit], tuning: Tuning) -> list[Hit]:
    """Слитая выдача (id, оценка 0..1) по убыванию; пусто — в справочнике ответа нет.

    Оценка — RRF, делённый на максимум (первое место в обеих выдачах)."""
    text = [h for h in fts if h[1] >= tuning.fts_min]
    meaning = [h for h in vec if h[1] >= tuning.vec_min]
    best_text = max((h[1] for h in fts), default=0.0)
    best_meaning = max((h[1] for h in vec), default=0.0)
    if best_text < tuning.fts_gate and best_meaning < tuning.vec_gate:
        return []
    scores: dict[int, float] = {}
    for hits, weight in ((text, tuning.fts_weight), (meaning, tuning.vec_weight)):
        for position, (ident, _) in enumerate(hits, 1):
            scores[ident] = scores.get(ident, 0.0) + weight / (tuning.k + position)
    top = (tuning.fts_weight + tuning.vec_weight) / (tuning.k + 1)
    ordered = sorted(scores.items(), key=lambda item: (-item[1], item[0]))
    return [(ident, score / top) for ident, score in ordered]


def split_half[T](items: Sequence[T], seed: int) -> tuple[list[T], list[T]]:
    """Делит набор пополам с фиксированным seed: (dev, test). Нечётный остаток уходит в dev."""
    shuffled = sorted(items, key=repr)
    random.Random(seed).shuffle(shuffled)
    middle = (len(shuffled) + 1) // 2
    return shuffled[:middle], shuffled[middle:]
