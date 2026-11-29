"""Справочный поиск для помощника: фрагменты документов, карточек и правил из таблицы passages.

Два источника кандидатов. Текст: полнотекстовый поиск PostgreSQL (russian, websearch_to_tsquery),
ранг — доля слов запроса с весом по редкости. Смысл: косинус эмбеддинга запроса с эмбеддингами
фрагментов, которые лежат в памяти процесса (матрица ≤10 тыс. строк, pgvector не нужен).
Выдачи сливает RRF с порогами «нет ответа» (olymp_domain.rag_fusion).

Эмбеддинги необязательны: нет индекса (флаг выключен, модель не скачана, векторов нет почти ни у
кого) — поиск идёт только по тексту, как до их появления. Фрагменты без вектора (новые после
пересборки, пока не посчитаны) находятся только по тексту.

Фрагменты — справка: что за олимпиада, как проходит этап, что говорит закон. Факты о льготах
берутся только из базы льгот и проверяются кодом.
"""

import asyncio
import logging
import time
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

import numpy as np
from olymp_domain.rag_fusion import Hit, Tuning, fuse
from olymp_domain.rag_query import parse
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from .embeddings import DEFAULT_MODEL, Embedder, EmbeddingsUnavailable, Vector, from_bytes

log = logging.getLogger(__name__)

MAX_LIMIT = 5
PER_SOURCE = 3  # фрагментов одного источника в выдаче: соседние куски перекрываются, но в длинных правилах вуза ответ бывает в нескольких
MAX_QUERY = 300
MIN_EMBEDDED = 0.95  # доля фрагментов с вектором, с которой гибридный поиск включается
CANDIDATES = 30  # кандидатов от каждой выдачи до слияния
SOURCE_LABELS = {
    "university_document": "документ вуза",
    "olympiad_card": "карточка олимпиады",
    "admission_rule": "правила приёма и закон",
    "olympiad_material": "материалы олимпиады",
}

# Пороги подобраны на половине вопросов набора (dev) и проверены на второй (test): docs/eval.md, раздел 4.
# Только текст: ниже 0,45 в справочнике по сути ничего нет, фрагменты случайные.
TEXT_TUNING = Tuning(fts_min=0.45, vec_min=2.0, fts_gate=0.45, vec_gate=2.0, vec_weight=0.0)
# Гибрид. Косинусы зависят от модели, поэтому пороги свои у каждой: подбираются на dev-половине
# вопросов (olymp-eval-rag --tune), на test только проверяются.
TUNINGS = {
    "e5-small": Tuning(fts_min=0.3, vec_min=0.7, fts_gate=0.45, vec_gate=0.86),
    "e5-small-q": Tuning(fts_min=0.45, vec_min=0.7, fts_gate=0.45, vec_gate=0.86, k=30),
    "e5-base": Tuning(fts_min=0.6, vec_min=0.7, fts_gate=2.0, vec_gate=0.82, vec_weight=2.0),
}
TUNING = TUNINGS[DEFAULT_MODEL]

# Кандидаты — фрагменты с любым из слов запроса. ts_rank_cd не знает, какие слова редкие: вопрос
# ученика полон слов вроде «олимпиада», «поступление», и они заглушали редкое («БВИ», «Курчатов»).
# Поэтому ранг — доля найденных слов запроса, взвешенных редкостью: ln(1 + всего / фрагментов со словом).
# 1 — в фрагменте есть все слова, 0.5 — слова на половину веса запроса. Сокращения и разговорные названия
# («БВИ», «ВсОШ», «вышка») — группы синонимов (olymp_domain.rag_query): группа считается одним словом,
# найденным, если в фрагменте есть любой её вариант.
_FTS_SQL = """
    WITH words AS MATERIALIZED (
        SELECT ('''' || m[1] || '''')::tsquery AS term
        FROM regexp_matches(
            replace(websearch_to_tsquery('russian', :q)::text, ' & ', ' | '), '''([^'']+)''', 'g'
        ) AS m
    ), terms AS MATERIALIZED (
        SELECT term FROM words
        UNION ALL
        SELECT to_tsquery('russian', g) FROM unnest(CAST(:groups AS text[])) AS g
    ), weights AS MATERIALIZED (
        SELECT term, ln(1 + (SELECT count(*) FROM passages)::float
                        / greatest(1, (SELECT count(*) FROM passages p WHERE p.document @@ terms.term))
                   ) AS weight
        FROM terms WHERE numnode(term) > 0
    ), q AS MATERIALIZED (
        SELECT coalesce(string_agg(term::text, ' | '), '')::tsquery AS query FROM weights
    ), found AS MATERIALIZED (
        SELECT p.id, p.document FROM passages p, q WHERE p.document @@ q.query
    )
    SELECT f.id,
           (SELECT coalesce(sum(weight), 0) FROM weights WHERE f.document @@ weights.term)
               / (SELECT sum(weight) FROM weights) AS rank
    FROM found f
    ORDER BY rank DESC, f.id
    LIMIT :limit
"""

_ROWS_SQL = """
    SELECT id, source_type, title, url, page, chunk, body FROM passages WHERE id = ANY(:ids)
"""

# отпечаток векторов: меняется при любой пересборке справочника или смене модели
_STATE_SQL = """
    SELECT count(*) AS total,
           count(*) FILTER (WHERE embedding_model = :model) AS embedded,
           md5(coalesce(string_agg(embedding_hash, ',' ORDER BY id), '')) AS stamp
    FROM passages
"""
_VECTORS_SQL = "SELECT id, embedding FROM passages WHERE embedding_model = :model ORDER BY id"


@dataclass(frozen=True)
class Reference:
    source_type: str
    title: str
    url: str
    page: int | None
    text: str
    rank: float

    @property
    def label(self) -> str:
        return SOURCE_LABELS.get(self.source_type, self.source_type)


class VectorIndex:
    """Матрица эмбеддингов фрагментов в памяти процесса и модель для запросов.

    Матрица перечитывается, когда справочник пересобран (проверка не чаще раза в refresh секунд);
    нет модели или вектора есть меньше чем у 95% фрагментов — индекс недоступен, поиск текстовый."""

    def __init__(self, embedder: Embedder, refresh: float = 30.0, retry: float = 300.0) -> None:
        self.embedder = embedder
        self.refresh = refresh
        self.retry = retry
        self._ids: np.ndarray[Any, np.dtype[np.int64]] = np.empty(0, dtype=np.int64)
        self._matrix: np.ndarray[Any, np.dtype[np.float32]] = np.empty((0, 0), dtype=np.float32)
        self._stamp: str | None = None
        self._checked = float("-inf")
        self._failed_at = float("-inf")
        self._lock = asyncio.Lock()

    async def _sync(self, session: AsyncSession) -> None:
        async with self._lock:
            now = time.monotonic()
            if now - self._checked < self.refresh:
                return
            self._checked = now
            model = self.embedder.model
            state = (await session.execute(text(_STATE_SQL), {"model": model})).mappings().one()
            ready = state["embedded"] > 0 and state["embedded"] >= MIN_EMBEDDED * state["total"]
            if not ready:
                if state["embedded"]:
                    log.warning(
                        "эмбеддинги %s есть у %d из %d фрагментов: поиск по тексту; "
                        "недостающие считает olymp-passages --embeddings",
                        model,
                        state["embedded"],
                        state["total"],
                    )
                self._ids, self._stamp = self._ids[:0], None
                return
            if state["stamp"] == self._stamp:
                return
            rows = (await session.execute(text(_VECTORS_SQL), {"model": model})).all()
            self._ids = np.array([r[0] for r in rows], dtype=np.int64)
            self._matrix = np.vstack([from_bytes(r[1]) for r in rows])
            self._stamp = state["stamp"]
            log.info("эмбеддинги справочника загружены: %d фрагментов, модель %s", len(rows), model)

    async def top(self, session: AsyncSession, query: str, n: int) -> list[Hit] | None:
        """n ближайших фрагментов (id, косинус) или None, если вектора недоступны."""
        if time.monotonic() - self._failed_at < self.retry:
            return None
        await self._sync(session)
        if self._stamp is None:
            return None
        try:
            vector: Vector = await asyncio.to_thread(self.embedder.embed_query, query)
        except EmbeddingsUnavailable as exc:
            log.warning("%s: поиск по тексту", exc)
            self._failed_at = time.monotonic()
            return None
        return nearest(self._ids, self._matrix, vector, n)


def tuning_for(index: VectorIndex) -> Tuning:
    """Пороги модели: косинусы у разных моделей лежат в разных диапазонах."""
    return TUNINGS.get(index.embedder.model, TUNING)


def nearest(
    ids: "np.ndarray[Any, np.dtype[np.int64]]",
    matrix: "np.ndarray[Any, np.dtype[np.float32]]",
    vector: Vector,
    n: int,
) -> list[Hit]:
    """n строк матрицы с наибольшим скалярным произведением (векторы нормированы — косинус)."""
    if not len(ids) or vector.shape[0] != matrix.shape[1]:
        return []
    scores = matrix @ vector
    n = min(n, len(scores))
    top = np.argpartition(-scores, n - 1)[:n]
    top = top[np.lexsort((ids[top], -scores[top]))]
    return [(int(ids[i]), float(scores[i])) for i in top]


@dataclass
class Candidates:
    """Кандидаты по обеим выдачам и тексты их фрагментов: слияние идёт без обращений к базе."""

    fts: list[Hit] = field(default_factory=list)
    vec: list[Hit] = field(default_factory=list)
    rows: dict[int, Mapping[str, Any]] = field(default_factory=dict)


def clean_query(query: str) -> str:
    return " ".join(query.split())[:MAX_QUERY]


async def gather(
    session: AsyncSession, query: str, index: VectorIndex | None = None, n: int = CANDIDATES
) -> Candidates:
    """Кандидаты по тексту и (если есть индекс) по смыслу."""
    query = clean_query(query)
    found = Candidates()
    if not query:
        return found
    parsed = parse(query)
    result = await session.execute(
        text(_FTS_SQL), {"q": parsed.rest, "groups": list(parsed.groups), "limit": n}
    )
    found.fts = [(int(r[0]), float(r[1])) for r in result.all()]
    if index is not None:
        found.vec = await index.top(session, query, n) or []
    ids = sorted({i for i, _ in found.fts} | {i for i, _ in found.vec})
    if ids:
        rows = (await session.execute(text(_ROWS_SQL), {"ids": ids})).mappings().all()
        found.rows = {int(r["id"]): dict(r) for r in rows}
    return found


def assemble(found: Candidates, limit: int = MAX_LIMIT, tuning: Tuning = TUNING) -> list[Reference]:
    """Слияние кандидатов и отбор: не больше PER_SOURCE фрагментов одного источника."""
    limit = max(1, min(limit, MAX_LIMIT))
    taken: dict[tuple[str, str], int] = {}
    references: list[Reference] = []
    for ident, score in fuse(found.fts, found.vec, tuning):
        row = found.rows.get(ident)
        if row is None:  # справочник пересобрали между поиском и чтением строк
            continue
        key = (row["title"], row["url"])
        if taken.get(key, 0) >= PER_SOURCE:
            continue
        taken[key] = taken.get(key, 0) + 1
        references.append(
            Reference(row["source_type"], row["title"], row["url"], row["page"], row["body"], score)
        )
        if len(references) == limit:
            break
    return references


async def search_passages(
    session: AsyncSession,
    query: str,
    limit: int = MAX_LIMIT,
    index: VectorIndex | None = None,
    tuning: Tuning | None = None,
) -> list[Reference]:
    """Лучшие фрагменты по запросу; пусто — в справочнике этого нет.

    index — эмбеддинги: без него (или если они недоступны) поиск только по тексту."""
    found = await gather(session, query, index)
    if tuning is None:
        tuning = tuning_for(index) if found.vec and index else TEXT_TUNING
    return assemble(found, limit, tuning)
