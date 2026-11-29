"""Справочные фрагменты для поиска помощника (таблица passages).

Источники: правила приёма (data/admission_rules.json), карточки олимпиад
(data/olympiad_cards.json), тексты документов вузов из кэша страниц и материалы олимпиад
(data/olympiad_materials.json, если файл есть). При сборке сеть не используется: документ,
которого нет в кэше, пропускается. Текст режется на куски ~1200 символов с перекрытием.

Вызывается из olymp-ingest в той же транзакции; отдельно — командой olymp-passages, она
пересобирает только эту таблицу. Эмбеддинги для гибридного поиска (OLYMP_RAG_EMBEDDINGS или
--embeddings) считаются здесь же: у неизменившихся фрагментов вектор берётся из прежней таблицы,
считаются только новые и изменённые. olymp-ingest векторы сохраняет, но сам не считает.

Кэш заполняет olymp-passages --fetch: скачивает документы из data/university_documents.json,
data/extracted/*.json и таблицы sources (списки людей пропускает); в фрагменты идут те же документы.
"""

import argparse
import json
import os
import re
import sys
import time
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, Protocol

import psycopg
from olymp_db.embeddings import (
    Embedder,
    EmbeddingConfig,
    EmbeddingsUnavailable,
    FastEmbedder,
    passage_text,
    text_hash,
    to_bytes,
)
from olymp_db.session import database_url, psycopg_dsn
from olymp_domain.admission_rules import RULES_FILE, load_rules
from olymp_domain.olympiad_cards import load_cards
from olymp_domain.urls import is_personal_list

from .ai.documents import DEFAULT_CACHE, Document, DocumentError, DocumentStore
from .tables import clear_tables
from .tls import web_context

CARDS_FILE = "olympiad_cards.json"
MATERIALS_FILE = "olympiad_materials.json"
DOCUMENTS_FILE = "university_documents.json"
EXTRACTED_DIR = "extracted"
FETCH_WORKERS = 6

CHUNK_SIZE = 1200
OVERLAP = 200
MIN_CHUNK = 60  # короче — шум страницы (номер, колонтитул)
MAX_TITLE = 300

UNIVERSITY_DOCUMENT = "university_document"
OLYMPIAD_CARD = "olympiad_card"
ADMISSION_RULE = "admission_rule"
OLYMPIAD_MATERIAL = "olympiad_material"

RE_SPACES = re.compile(r"[ \t\r\f\v]+")
RE_BREAKS = re.compile(r"\n\s*\n+")
RE_LINK_WORD = re.compile(r"\s*\b(открыть|скачать)\s*$", re.IGNORECASE)


@dataclass(frozen=True)
class Passage:
    source_type: str
    title: str
    url: str
    page: int | None
    chunk: int
    body: str


def clean(text: str) -> str:
    return RE_BREAKS.sub("\n", RE_SPACES.sub(" ", text)).strip()


def split_text(text: str, size: int = CHUNK_SIZE, overlap: int = OVERLAP) -> list[str]:
    """Куски не длиннее size с перекрытием overlap; границу ищем по концу предложения,
    строки или пробелу в последней трети куска, чтобы не рвать слова."""
    text = clean(text)
    if len(text) <= size:
        return [text] if text else []
    chunks: list[str] = []
    start = 0
    while start < len(text):
        end = min(start + size, len(text))
        if end < len(text):
            floor = start + size * 2 // 3
            cut = max(text.rfind(mark, floor, end) for mark in (". ", "\n", "; "))
            if cut < 0:
                cut = text.rfind(" ", floor, end)
            if cut >= 0:
                end = cut + 1
        piece = text[start:end].strip()
        if piece:
            chunks.append(piece)
        if end >= len(text):
            break
        # перекрытие не должно зациклить: следующий кусок начинается строго правее
        start = max(end - overlap, start + 1)
        space = text.find(" ", start, end)
        if 0 <= space < end:
            start = space + 1
    return chunks


def passages_of(
    source_type: str, title: str, url: str, text: str, page: int | None = None
) -> Iterator[Passage]:
    for number, body in enumerate(split_text(text)):
        yield Passage(source_type, title[:MAX_TITLE], url, page, number, body)


def rule_passages(data_dir: Path) -> Iterator[Passage]:
    path = data_dir / RULES_FILE
    if not path.is_file():
        return
    for rule in load_rules(path):
        text = f"{rule.topic}. {rule.text} Цитата: {rule.quote}"
        yield from passages_of(ADMISSION_RULE, rule.source_title, rule.source_url, text)


def card_passages(data_dir: Path) -> Iterator[Passage]:
    path = data_dir / CARDS_FILE
    if not path.is_file():
        return
    for card in load_cards(path):
        parts = [card.olympiad, card.summary, f"Классы: {card.grades}."]
        if card.formats:
            parts.append("Формат: " + ", ".join(card.formats) + ".")
        if card.stages:
            parts.append("Этапы: " + "; ".join(card.stages) + ".")
        for track in card.tracks:
            topics = f" ({', '.join(track.topics)})" if track.topics else ""
            parts.append(f"Секция «{track.name}», профиль «{track.profile}»{topics}.")
        yield from passages_of(OLYMPIAD_CARD, card.olympiad, card.source_url, " ".join(parts))


MATERIAL_KINDS = {
    "regulations": "положение, регламент олимпиады",
    "tasks": "задания и архив прошлых лет",
    "schedule": "расписание этапов",
}


def material_passages(data_dir: Path) -> Iterator[Passage]:
    """Материалы олимпиад — только ссылки: индексируем олимпиаду, название и тип материала."""
    path = data_dir / MATERIALS_FILE
    if not path.is_file():
        return
    raw = json.loads(path.read_text(encoding="utf-8"))
    items = raw.get("materials") if isinstance(raw, dict) else raw
    for item in items if isinstance(items, list) else []:
        if not isinstance(item, dict):
            continue
        olympiad = str(item.get("olympiad") or "").strip()
        title = str(item.get("title") or "").strip()
        url = str(item.get("url") or "").strip()
        if not (title and url):
            continue
        kind = str(item.get("kind") or item.get("type") or "").strip()
        kind = MATERIAL_KINDS.get(kind, kind)
        shown = f"{olympiad}: {title}" if olympiad else title
        text = ". ".join(p for p in (olympiad, title, kind) if p)
        yield from passages_of(OLYMPIAD_MATERIAL, shown, url, text)


@dataclass(frozen=True)
class DocumentRef:
    university: str
    title: str
    url: str


def document_refs(data_dir: Path, conn: psycopg.Connection[Any] | None = None) -> list[DocumentRef]:
    """Документы вузов из перечня, разобранных файлов и таблицы sources; повтор адреса — первый выигрывает."""
    found: dict[str, DocumentRef] = {}

    def add(university: object, title: object, url: object) -> None:
        link = str(url or "").strip()
        if link:
            found.setdefault(
                link, DocumentRef(str(university or "").strip(), str(title or "").strip(), link)
            )

    path = data_dir / DOCUMENTS_FILE
    if path.is_file():
        entries = json.loads(path.read_text(encoding="utf-8"))
        for university, entry in entries.items():
            for item in entry.get("documents") or []:
                add(university, item.get("title"), item.get("url"))
    for extracted in sorted((data_dir / EXTRACTED_DIR).glob("*.json")):
        document = json.loads(extracted.read_text(encoding="utf-8")).get("document")
        if isinstance(document, dict):
            add(document.get("university"), document.get("title"), document.get("url"))
    if conn is not None:
        with conn.cursor() as cur:
            cur.execute("SELECT university, url FROM sources ORDER BY id")
            for university, url in cur.fetchall():
                add(university, "", url)
    return list(found.values())


def document_passages(
    data_dir: Path, cache_dir: Path, conn: psycopg.Connection[Any] | None = None
) -> Iterator[Passage]:
    """Тексты документов вузов из кэша страниц; нет кэша или документа — пропуск.

    Берутся те же документы, что скачивает --fetch: перечень вузов, разобранные файлы
    data/extracted и таблица sources (если есть соединение); списки людей пропускаются."""
    if not cache_dir.is_dir():
        return
    store = DocumentStore(cache_dir)
    try:
        for ref in document_refs(data_dir, conn):
            if is_personal_list(ref.title or ref.university, ref.url):
                continue
            try:
                document = store.cached(ref.url)
            except DocumentError:
                continue
            if document is None:
                continue
            name = RE_LINK_WORD.sub("", ref.title).strip()
            title = (
                f"{ref.university}: {name}" if ref.university and name else name or ref.university
            )
            for number, page in enumerate(document.pages, 1):
                yield from passages_of(UNIVERSITY_DOCUMENT, title, ref.url, page, number)
    finally:
        store.close()


class Loader(Protocol):
    """Загрузчик документов (DocumentStore): cached — только кэш, get — кэш или сеть."""

    def cached(self, url: str) -> Document | None: ...

    def get(self, url: str) -> Document: ...


@dataclass
class FetchResult:
    downloaded: int = 0
    from_cache: int = 0
    skipped: int = 0  # списки людей
    failed: dict[str, str] = field(default_factory=dict)  # url -> причина


def document_urls(data_dir: Path, conn: psycopg.Connection[Any] | None = None) -> dict[str, str]:
    """Адреса документов (url -> название) из перечня вузов, разобранных файлов и таблицы sources."""
    return {ref.url: ref.title or ref.university for ref in document_refs(data_dir, conn)}


def fetch_documents(
    urls: dict[str, str], store: Loader, workers: int = FETCH_WORKERS
) -> FetchResult:
    """Кладёт документы в кэш store; ошибка одного адреса не мешает остальным."""
    result = FetchResult()
    todo = []
    for url, title in urls.items():
        if is_personal_list(title, url):
            result.skipped += 1
        else:
            todo.append(url)

    def one(url: str) -> tuple[str, str | None]:
        try:
            if store.cached(url) is not None:
                return "cache", None
            store.get(url)
            return "downloaded", None
        except DocumentError as exc:
            return "failed", str(exc)
        except Exception as exc:  # noqa: BLE001 - один адрес не должен ронять весь прогон
            return "failed", type(exc).__name__

    with ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
        for url, (status, reason) in zip(todo, pool.map(one, todo), strict=True):
            if status == "cache":
                result.from_cache += 1
            elif status == "downloaded":
                result.downloaded += 1
            else:
                result.failed[url] = reason or ""
    return result


def collect(
    data_dir: Path, cache_dir: Path, conn: psycopg.Connection[Any] | None = None
) -> list[Passage]:
    found = [
        *rule_passages(data_dir),
        *card_passages(data_dir),
        *document_passages(data_dir, cache_dir, conn),
        *material_passages(data_dir),
    ]
    return [p for p in found if len(p.body) >= MIN_CHUNK or p.source_type != UNIVERSITY_DOCUMENT]


@dataclass
class Embeddings:
    """Эмбеддинги при сборке passages: прежние векторы по хэшу текста и модель для новых.

    embedder=None — только переиспользовать то, что есть (сборка базы без флага)."""

    model: str
    saved: dict[str, bytes] = field(default_factory=dict)  # хэш текста -> вектор прежней сборки
    embedder: Embedder | None = None
    reused: int = 0
    computed: int = 0
    seconds: float = 0.0

    @classmethod
    def from_table(
        cls, conn: psycopg.Connection[Any], config: EmbeddingConfig, embedder: Embedder | None
    ) -> "Embeddings":
        """Читает векторы текущей модели из passages до того, как таблицу очистят."""
        rows = conn.execute(
            """SELECT embedding_hash, embedding FROM passages
               WHERE embedding_model = %s AND embedding IS NOT NULL""",
            (config.model,),
        ).fetchall()
        return cls(config.model, {str(h): bytes(v) for h, v in rows}, embedder)

    def vectors(self, found: list[Passage]) -> list[tuple[bytes | None, str | None, str]]:
        """(вектор, модель, хэш) каждого фрагмента; новые считаются одним проходом."""
        texts = [passage_text(p.title, p.body) for p in found]
        hashes = [text_hash(t) for t in texts]
        missing = [i for i, h in enumerate(hashes) if h not in self.saved]
        self.reused += len(found) - len(missing)
        if self.embedder is not None and missing:
            started = time.perf_counter()
            fresh = self.embedder.embed_passages([texts[i] for i in missing])
            self.seconds += time.perf_counter() - started
            self.computed += len(missing)
            for i, vector in zip(missing, fresh, strict=True):
                self.saved[hashes[i]] = to_bytes(vector)
        return [(self.saved.get(h), self.model if h in self.saved else None, h) for h in hashes]


def load_passages(
    conn: psycopg.Connection[Any],
    data_dir: Path,
    cache_dir: Path | None = None,
    embeddings: Embeddings | None = None,
) -> dict[str, int]:
    """Заполняет passages. Таблица к этому моменту очищена; статистика — по типам источников."""
    cache = cache_dir or Path(os.environ.get("OLYMP_DOCUMENTS_CACHE", DEFAULT_CACHE))
    found = collect(data_dir, cache, conn)
    vectors = embeddings.vectors(found) if embeddings else [(None, None, "")] * len(found)
    with conn.cursor() as cur:
        cur.executemany(
            """INSERT INTO passages (source_type, title, url, page, chunk, body, document,
                                     embedding, embedding_model, embedding_hash)
               VALUES (%s, %s, %s, %s, %s, %s, to_tsvector('russian', %s), %s, %s, %s)""",
            [
                (p.source_type, p.title, p.url, p.page, p.chunk, p.body, f"{p.title}. {p.body}", *v)
                for p, v in zip(found, vectors, strict=True)
            ],
        )
    stats: dict[str, int] = {}
    for p in found:
        stats[p.source_type] = stats.get(p.source_type, 0) + 1
    return stats


def embeddings_for_build(
    conn: psycopg.Connection[Any], config: EmbeddingConfig | None = None
) -> Embeddings:
    """Для сборки базы: векторы прежней таблицы сохраняются, новые не считаются (embedder=None)."""
    return Embeddings.from_table(conn, config or EmbeddingConfig.from_env(), None)


def embeddings_for_command(conn: psycopg.Connection[Any], config: EmbeddingConfig) -> Embeddings:
    """Для olymp-passages: если эмбеддинги включены, недостающие векторы считаются (модель
    при первом запуске скачивается); выключены — прежние сохраняются."""
    embedder = FastEmbedder(config.model, config.cache_dir) if config.enabled else None
    return Embeddings.from_table(conn, config, embedder)


def default_data_dir() -> Path:
    return Path(os.environ.get("OLYMP_DATA_DIR", Path(__file__).resolve().parents[4] / "data"))


def report_fetch(args: argparse.Namespace) -> None:
    try:  # таблицы sources может не быть (база не поднята) — тогда только файлы данных
        with psycopg.connect(psycopg_dsn(args.database_url), connect_timeout=5) as conn:
            urls = document_urls(args.data_dir, conn)
    except psycopg.Error:
        urls = document_urls(args.data_dir)
    store = DocumentStore(args.cache_dir, context=web_context(args.insecure))
    try:
        result = fetch_documents(urls, store, args.workers)
    finally:
        store.close()
    for url, reason in result.failed.items():
        print(f"ошибка: {url}: {reason}", file=sys.stderr)
    print(
        f"документов: скачано {result.downloaded}, из кэша {result.from_cache}, "
        f"ошибок {len(result.failed)}, списков людей пропущено {result.skipped}"
    )


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Пересобрать справочные фрагменты для помощника (только таблицу passages)"
    )
    parser.add_argument("--database-url", default=database_url())
    parser.add_argument("--data-dir", type=Path, default=default_data_dir())
    parser.add_argument(
        "--cache-dir",
        type=Path,
        default=Path(os.environ.get("OLYMP_DOCUMENTS_CACHE", DEFAULT_CACHE)),
        help="кэш страниц документов вузов; сеть не используется",
    )
    parser.add_argument(
        "--fetch",
        action="store_true",
        help="сначала скачать документы вузов в кэш (до --workers параллельно), затем пересобрать",
    )
    parser.add_argument("--workers", type=int, default=FETCH_WORKERS)
    parser.add_argument(
        "--insecure",
        action="store_true",
        help="не проверять TLS при скачивании (по умолчанию проверка с сертификатом Минцифры из infra/certs)",
    )
    parser.add_argument(
        "--embeddings",
        action=argparse.BooleanOptionalAction,
        default=None,
        help="посчитать эмбеддинги фрагментов (по умолчанию — флаг OLYMP_RAG_EMBEDDINGS); "
        "модель скачивается при первом запуске, у неизменившихся фрагментов вектор сохраняется",
    )
    args = parser.parse_args()
    config = EmbeddingConfig.from_env()
    if args.embeddings is not None:
        config = replace(config, enabled=args.embeddings)
    if args.fetch:
        report_fetch(args)
    with psycopg.connect(psycopg_dsn(args.database_url)) as conn:
        embeddings = embeddings_for_command(conn, config)
        clear_tables(conn, ["passages"])
        try:
            stats = load_passages(conn, args.data_dir, args.cache_dir, embeddings)
        except EmbeddingsUnavailable as exc:
            print(f"эмбеддинги не построены: {exc}", file=sys.stderr)
            return 1
        conn.commit()
    print(f"фрагментов: {sum(stats.values())} ({', '.join(f'{k} {v}' for k, v in stats.items())})")
    if config.enabled:
        print(
            f"эмбеддинги {embeddings.model}: из прежней сборки {embeddings.reused}, "
            f"посчитано {embeddings.computed} за {embeddings.seconds:.0f} с"
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
