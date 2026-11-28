"""passages: эмбеддинги фрагментов для гибридного поиска

embedding — нормированный вектор float32 (little-endian) для фрагмента «название. текст»;
embedding_model — какой моделью посчитан (поиск берёт только вектора текущей модели);
embedding_hash — хэш входного текста: при пересборке справочника считаем только изменившиеся.
Без эмбеддингов поиск работает по тексту, как раньше.

Revision ID: 0019
Revises: 0018
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0019"
down_revision: str | None = "0018"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TEXT = sa.Text(collation="C")


def upgrade() -> None:
    op.add_column("passages", sa.Column("embedding", sa.LargeBinary(), nullable=True))
    op.add_column("passages", sa.Column("embedding_model", TEXT, nullable=True))
    op.add_column("passages", sa.Column("embedding_hash", TEXT, nullable=True))


def downgrade() -> None:
    op.drop_column("passages", "embedding_hash")
    op.drop_column("passages", "embedding_model")
    op.drop_column("passages", "embedding")
