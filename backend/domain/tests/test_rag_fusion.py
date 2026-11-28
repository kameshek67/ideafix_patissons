"""Слияние текстовой и векторной выдач справочного поиска: RRF, пороги «нет ответа», деление набора."""

from olymp_domain.rag_fusion import Tuning, fuse, split_half

TUNING = Tuning(fts_min=0.4, vec_min=0.7, fts_gate=0.5, vec_gate=0.85)


def ids(hits: list[tuple[int, float]]) -> list[int]:
    return [i for i, _ in hits]


def test_both_lists_beat_one() -> None:
    fts = [(1, 0.9), (2, 0.8), (3, 0.6)]
    vec = [(3, 0.95), (2, 0.9), (4, 0.8)]
    merged = fuse(fts, vec, TUNING)
    assert set(ids(merged)[:2]) == {2, 3}  # есть в обеих выдачах
    assert set(ids(merged)) == {1, 2, 3, 4}
    assert all(0 < score <= 1 for _, score in merged)


def test_first_place_in_both_is_one() -> None:
    assert fuse([(7, 0.9)], [(7, 0.95)], TUNING) == [(7, 1.0)]


def test_meaning_finds_what_text_misses() -> None:
    # слов запроса в тексте нет совсем, но смысл совпал
    assert ids(fuse([], [(5, 0.9), (6, 0.8)], TUNING)) == [5, 6]


def test_gate_means_no_answer() -> None:
    # лучшие кандидаты обеих выдач ниже ворот: в справочнике ответа нет
    assert fuse([(1, 0.45)], [(2, 0.8)], TUNING) == []
    # хватает одной выдачи: по тексту
    assert ids(fuse([(1, 0.6)], [(2, 0.8)], TUNING)) == [1, 2]
    # или по смыслу
    assert ids(fuse([(1, 0.45)], [(2, 0.9)], TUNING)) == [1, 2]
    assert ids(fuse([], [(2, 0.9)], TUNING)) == [2]


def test_minimums_drop_weak_candidates() -> None:
    merged = fuse([(1, 0.9), (2, 0.3)], [(3, 0.9), (4, 0.6)], TUNING)
    assert ids(merged) == [1, 3]


def test_text_only_and_vector_only() -> None:
    fts, vec = [(1, 0.9), (2, 0.6)], [(3, 0.95), (1, 0.9)]
    assert ids(fuse(fts, vec, TUNING.text_only())) == [1, 2]
    assert ids(fuse(fts, vec, TUNING.vector_only())) == [3, 1]
    assert fuse(fts, vec, TUNING.text_only())[0][1] == 1.0  # оценка нормирована к одной выдаче


def test_weight_and_ties() -> None:
    fts, vec = [(1, 0.9)], [(2, 0.95)]
    assert ids(fuse(fts, vec, TUNING)) == [1, 2]  # поровну: меньший id первым
    heavy = Tuning(0.4, 0.7, 0.5, 0.85, vec_weight=3.0)
    assert ids(fuse(fts, vec, heavy)) == [2, 1]


def test_split_half_is_fixed_and_complete() -> None:
    items = [f"q{i}" for i in range(11)]
    dev, test = split_half(items, 7)
    assert (dev, test) == split_half(list(reversed(items)), 7)  # порядок входа не важен
    assert len(dev) == 6 and len(test) == 5
    assert sorted(dev + test) == sorted(items)
    assert split_half(items, 8) != (dev, test)
    assert split_half([], 1) == ([], [])
