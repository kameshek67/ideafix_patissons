"""Справочный поиск: текст, вектор и слияние. Эмбеддер подставной: слова-синонимы дают одну ось."""

import hashlib
from collections.abc import AsyncIterator, Sequence
from typing import Any

import numpy as np
import psycopg
import pytest
from olymp_db.embeddings import (
    EmbeddingsUnavailable,
    FastEmbedder,
    Vector,
    passage_text,
    text_hash,
    to_bytes,
)
from olymp_db.passage_search import (
    MAX_LIMIT,
    TEXT_TUNING,
    VectorIndex,
    nearest,
    search_passages,
)
from olymp_db.session import psycopg_dsn
from olymp_domain.rag_fusion import Tuning
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

MODEL = "fake"
DIM = 32
# слова, которые фальшивая модель считает одним смыслом
SAME = {"грамота": "диплом", "сколько": "действует"}
TUNING = Tuning(fts_min=0.3, vec_min=0.3, fts_gate=0.45, vec_gate=0.4)


class FakeEmbedder:
    """Мешок слов: каждое слово (после замены синонимов) — своя ось, вектор нормирован."""

    model = MODEL

    def __init__(self) -> None:
        self.queries = 0

    def _vector(self, text: str) -> Vector:
        vector = np.zeros(DIM, dtype=np.float32)
        for word in text.lower().replace(".", " ").replace("?", " ").split():
            word = SAME.get(word, word)
            if len(word) > 3:
                vector[int(hashlib.md5(word[:5].encode()).hexdigest(), 16) % DIM] += 1.0
        norm = float(np.linalg.norm(vector))
        return vector / norm if norm else vector

    def embed_query(self, text: str) -> Vector:
        self.queries += 1
        return self._vector(text)

    def embed_passages(self, texts: Sequence[str]) -> list[Vector]:
        return [self._vector(t) for t in texts]


class Broken:
    model = MODEL

    def embed_query(self, text: str) -> Vector:
        raise EmbeddingsUnavailable("модели нет")

    def embed_passages(self, texts: Sequence[str]) -> list[Vector]:
        raise EmbeddingsUnavailable("модели нет")


ROWS = [
    (
        "admission_rule",
        "Закон о приёме",
        "https://law.example",
        "Диплом олимпиады действует четыре года после окончания.",
    ),
    (
        "admission_rule",
        "Закон о приёме",
        "https://law.example",
        "Победители принимаются без вступительных испытаний.",
    ),
    (
        "olympiad_card",
        "Олимпиада Альфа",
        "https://alpha.example",
        "Олимпиада Альфа проходит в три этапа, финал очный.",
    ),
    (
        "university_document",
        "МАИ: Правила",
        "https://mai.example",
        "Документы подаются в приёмную комиссию до июля.",
    ),
]


def load(url: str, embedder: Any, skip: int | None = None) -> None:
    with psycopg.connect(psycopg_dsn(url)) as conn:
        conn.execute("DELETE FROM passages")
        for number, (kind, title, link, body) in enumerate(ROWS):
            text = passage_text(title, body)
            vector = embedder.embed_passages([text])[0] if embedder and number != skip else None
            conn.execute(
                """INSERT INTO passages (source_type, title, url, chunk, body, document,
                                         embedding, embedding_model, embedding_hash)
                   VALUES (%s,%s,%s,0,%s, to_tsvector('russian', %s), %s,%s,%s)""",
                (
                    kind,
                    title,
                    link,
                    body,
                    text,
                    to_bytes(vector) if vector is not None else None,
                    MODEL if vector is not None else None,
                    text_hash(text),
                ),
            )
        conn.commit()


@pytest.fixture
async def session(empty_database_url: str) -> AsyncIterator[AsyncSession]:
    engine = create_async_engine(empty_database_url.replace("+psycopg", "+asyncpg"))
    async with AsyncSession(engine) as db:
        yield db
    await engine.dispose()
    with psycopg.connect(psycopg_dsn(empty_database_url)) as conn:
        conn.execute("DELETE FROM passages")
        conn.commit()


def test_nearest_orders_by_cosine_and_ties_by_id() -> None:
    ids = np.array([10, 20, 30, 40], dtype=np.int64)
    matrix = np.array([[1, 0], [0, 1], [0.6, 0.8], [0.6, 0.8]], dtype=np.float32)
    top = nearest(ids, matrix, np.array([0.6, 0.8], dtype=np.float32), 3)
    assert [i for i, _ in top] == [30, 40, 20]
    assert top[0][1] == pytest.approx(1.0)
    assert nearest(ids, matrix, np.zeros(3, dtype=np.float32), 3) == []  # размерность не та
    assert nearest(ids[:0], matrix[:0], np.zeros(2, dtype=np.float32), 3) == []


async def test_vector_finds_paraphrase_that_text_misses(
    empty_database_url: str, session: AsyncSession
) -> None:
    load(empty_database_url, FakeEmbedder())
    question = "Сколько действует грамота?"
    # слова «грамота» в справочнике нет, из слов запроса в тексте есть только «действует»: мало
    text_only = await search_passages(session, question)
    assert not text_only or text_only[0].title != "Закон о приёме"
    index = VectorIndex(FakeEmbedder(), refresh=0)
    found = await search_passages(session, question, index=index, tuning=TUNING)
    assert found[0].title == "Закон о приёме"
    assert "четыре года" in found[0].text
    assert 0 < found[0].rank <= 1


async def test_no_answer_stays_empty_in_hybrid(
    empty_database_url: str, session: AsyncSession
) -> None:
    load(empty_database_url, FakeEmbedder())
    index = VectorIndex(FakeEmbedder(), refresh=0)
    assert (
        await search_passages(session, "квантовая хромодинамика бозон", index=index, tuning=TUNING)
        == []
    )
    assert await search_passages(session, "   ", index=index) == []
    assert len(await search_passages(session, "диплом олимпиады", 99, index, TUNING)) <= MAX_LIMIT


async def test_without_index_search_is_text_only(
    empty_database_url: str, session: AsyncSession
) -> None:
    load(empty_database_url, FakeEmbedder())
    found = await search_passages(session, "как проходит олимпиада Альфа")
    assert found[0].title == "Олимпиада Альфа"
    assert found == await search_passages(
        session, "как проходит олимпиада Альфа", tuning=TEXT_TUNING
    )


async def test_abbreviation_finds_full_wording(
    empty_database_url: str, session: AsyncSession
) -> None:
    load(empty_database_url, None)
    # в справочнике «без вступительных испытаний», в вопросе сокращение
    found = await search_passages(session, "Что даёт БВИ победителям?")
    assert found
    assert "без вступительных испытаний" in found[0].text
    # и наоборот: сокращения нет ни в вопросе, ни в тексте
    assert await search_passages(session, "Приём без вступительных испытаний?")


async def test_unavailable_vectors_fall_back_to_text(
    empty_database_url: str, session: AsyncSession
) -> None:
    question = "как проходит олимпиада Альфа"
    load(empty_database_url, FakeEmbedder())
    expected = await search_passages(session, question)
    assert expected
    # модель не загрузилась
    broken = VectorIndex(Broken(), refresh=0)
    assert await search_passages(session, question, index=broken) == expected
    # у одного фрагмента нет вектора: гибрид по неполному индексу не используем
    load(empty_database_url, FakeEmbedder(), skip=2)
    partial = FakeEmbedder()
    index = VectorIndex(partial, refresh=0)
    assert await search_passages(session, question, index=index) == expected
    assert partial.queries == 0
    # вектора другой модели не подходят
    load(empty_database_url, FakeEmbedder())
    other = FakeEmbedder()
    other.model = "other"  # type: ignore[misc]
    assert await search_passages(session, question, index=VectorIndex(other, refresh=0)) == expected


async def test_matrix_follows_rebuild(empty_database_url: str, session: AsyncSession) -> None:
    load(empty_database_url, FakeEmbedder())
    index = VectorIndex(FakeEmbedder(), refresh=0)
    assert (await search_passages(session, "сколько грамота", index=index, tuning=TUNING))[
        0
    ].title == "Закон о приёме"
    with psycopg.connect(psycopg_dsn(empty_database_url)) as conn:
        conn.execute("DELETE FROM passages WHERE title = 'Закон о приёме'")
        conn.commit()
    found = await search_passages(session, "сколько грамота", index=index, tuning=TUNING)
    assert all(
        r.title != "Закон о приёме" for r in found
    )  # матрица перечитана или строка пропущена


def test_unknown_model_and_missing_files_are_unavailable(tmp_path: Any) -> None:
    with pytest.raises(EmbeddingsUnavailable):
        FastEmbedder("нет-такой")
    pytest.importorskip("fastembed")
    offline = FastEmbedder("e5-small", str(tmp_path), local_only=True)
    with pytest.raises(EmbeddingsUnavailable):
        offline.embed_query("привет")
