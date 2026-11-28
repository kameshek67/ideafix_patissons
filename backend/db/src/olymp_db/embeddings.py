"""Локальные эмбеддинги справочного поиска: ONNX через fastembed, без внешних API и без torch.

Зависимость необязательная (`olymp-db[embeddings]`): без неё и при выключенном флаге
OLYMP_RAG_EMBEDDINGS справочный поиск работает только по тексту. Модель скачивается один раз
при построении эмбеддингов (`olymp-passages`), API берёт её только из локального кэша и сеть
в ответе на запрос не трогает.

Префиксы e5: «query: » у запроса и «passage: » у фрагмента.
"""

import contextlib
import hashlib
import os
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

import numpy as np
from numpy.typing import NDArray

Vector = NDArray[np.float32]

DEFAULT_MODEL = "e5-small-q"
DEFAULT_CACHE = "~/.cache/olymp/embeddings"
TRUE_VALUES = {"1", "true", "yes", "on"}


@dataclass(frozen=True)
class ModelSpec:
    repo: str  # репозиторий на huggingface
    dim: int
    size_mb: int  # размер файла модели
    file: str = "onnx/model.onnx"


MODELS = {
    "e5-small": ModelSpec("intfloat/multilingual-e5-small", 384, 449),
    "e5-base": ModelSpec("intfloat/multilingual-e5-base", 768, 1060),
    # те же веса, квантованные в int8: в 4 раза меньше, быстрее на CPU без AVX512
    "e5-small-q": ModelSpec("Xenova/multilingual-e5-small", 384, 118, "onnx/model_quantized.onnx"),
}


class EmbeddingsUnavailable(RuntimeError):
    """Нет библиотеки или модели: поиск остаётся текстовым."""


class Embedder(Protocol):
    @property
    def model(self) -> str: ...

    def embed_query(self, text: str) -> Vector: ...

    def embed_passages(self, texts: Sequence[str]) -> list[Vector]: ...


@dataclass(frozen=True)
class EmbeddingConfig:
    enabled: bool = False
    model: str = DEFAULT_MODEL
    cache_dir: str = DEFAULT_CACHE

    @classmethod
    def from_env(cls) -> "EmbeddingConfig":
        return cls(
            os.environ.get("OLYMP_RAG_EMBEDDINGS", "").strip().lower() in TRUE_VALUES,
            os.environ.get("OLYMP_RAG_MODEL", DEFAULT_MODEL),
            os.environ.get("OLYMP_EMBEDDINGS_CACHE", DEFAULT_CACHE),
        )


def passage_text(title: str, body: str) -> str:
    """Что подаётся модели и в хэш: название источника и текст фрагмента."""
    return f"{title}. {body}"


def text_hash(text: str) -> str:
    return hashlib.sha1(text.encode(), usedforsecurity=False).hexdigest()[:20]


def to_bytes(vector: Vector) -> bytes:
    return np.asarray(vector, dtype="<f4").tobytes()


def from_bytes(data: bytes) -> Vector:
    return np.frombuffer(data, dtype="<f4")


class FastEmbedder:
    """e5 через fastembed. Модель грузится при первом вызове (около секунды из кэша).

    local_only: не скачивать — для API; при построении эмбеддингов скачивание разрешено."""

    def __init__(
        self, name: str = DEFAULT_MODEL, cache_dir: str = DEFAULT_CACHE, local_only: bool = False
    ) -> None:
        if name not in MODELS:
            raise EmbeddingsUnavailable(f"неизвестная модель {name}: есть {', '.join(MODELS)}")
        self.name = name
        self.cache_dir = str(Path(cache_dir).expanduser())
        self.local_only = local_only
        self._model: Any = None

    @property
    def model(self) -> str:
        return self.name

    def _load(self) -> Any:
        if self._model is None:
            try:
                from fastembed import TextEmbedding
                from fastembed.common.model_description import ModelSource, PoolingType
            except ImportError as exc:
                raise EmbeddingsUnavailable(
                    "не установлен fastembed: uv sync --extra embeddings"
                ) from exc
            spec = MODELS[self.name]
            with contextlib.suppress(ValueError):  # уже зарегистрирована
                TextEmbedding.add_custom_model(
                    model=spec.repo,
                    pooling=PoolingType.MEAN,
                    normalization=True,
                    sources=ModelSource(hf=spec.repo),
                    dim=spec.dim,
                    model_file=spec.file,
                    size_in_gb=spec.size_mb / 1024,
                )
            try:
                # без арены памяти процесс занимает заметно меньше: запросы короткие и по одному
                self._model = TextEmbedding(
                    spec.repo,
                    cache_dir=self.cache_dir,
                    local_files_only=self.local_only,
                    enable_cpu_mem_arena=False,
                )
            except Exception as exc:  # noqa: BLE001 - нет файлов модели, сеть, битый кэш
                raise EmbeddingsUnavailable(
                    f"модель {self.name} недоступна ({type(exc).__name__}): "
                    "постройте её: olymp-passages --embeddings"
                ) from exc
        return self._model

    def embed_query(self, text: str) -> Vector:
        vectors = list(self._load().embed([f"query: {text}"]))
        return np.asarray(vectors[0], dtype=np.float32)

    def embed_passages(self, texts: Sequence[str]) -> list[Vector]:
        vectors = self._load().embed([f"passage: {t}" for t in texts], batch_size=32)
        return [np.asarray(v, dtype=np.float32) for v in vectors]
